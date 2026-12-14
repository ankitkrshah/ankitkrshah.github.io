import os
import json
import re
import time
import xml.etree.ElementTree as ET
import requests
from datetime import datetime, timedelta, timezone

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()

IST = timezone(timedelta(hours=5, minutes=30))

# Free public entertainment RSS feeds covering Indian OTT & theatrical releases
OTT_RSS_FEEDS = [
    "https://timesofindia.indiatimes.com/rssfeeds/1081479906.cms",
    "https://www.hindustantimes.com/feeds/rss/entertainment/bollywood/rssfeed.xml",
    "https://indianexpress.com/section/entertainment/feed/",
]


def get_friday_windows():
    """Calculate Friday-to-Thursday release windows in IST."""
    now_ist = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    days_since_fri = (now_ist.weekday() - 4) % 7
    cur_fri = now_ist - timedelta(days=days_since_fri)
    cur_thu = cur_fri + timedelta(days=6)

    prev_fri = cur_fri - timedelta(days=7)
    prev_thu = cur_fri - timedelta(days=1)

    next_fri = cur_fri + timedelta(days=7)
    next_two_thu = cur_fri + timedelta(days=20)

    return {
        "previous_week": (prev_fri, prev_thu),
        "current_week": (cur_fri, cur_thu),
        "next_two_weeks": (next_fri, next_two_thu),
    }


def norm_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def classify_window(date_str: str, windows: dict) -> str:
    """Assign YYYY-MM-DD date string to previous_week, current_week, or next_two_weeks."""
    if not date_str:
        return ""
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=IST)
    except ValueError:
        return ""
    for win_name, (start_dt, end_dt) in windows.items():
        if start_dt <= dt <= end_dt:
            return win_name
    return ""


# ==============================================================================
# LAYER 1: DIRECT TMDB INDIA DISCOVERY (FREE, NO GEMINI QUOTA NEEDED)
# ==============================================================================
LANG_MAP = {
    "hi": "Hindi",
    "ta": "Tamil",
    "te": "Telugu",
    "ml": "Malayalam",
    "kn": "Kannada",
    "bn": "Bengali",
    "mr": "Marathi",
    "pa": "Punjabi",
    "en": "English",
}


def fetch_tmdb_india_releases(windows: dict) -> dict:
    """Pull Indian theatrical & digital releases directly from TMDB."""
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY:
        return buckets

    start_all = windows["previous_week"][0].strftime("%Y-%m-%d")
    end_all = windows["next_two_weeks"][1].strftime("%Y-%m-%d")

    # 1. Discover Indian-language Movies (Theatrical + Digital)
    for page in (1, 2):
        try:
            res = requests.get(
                "https://api.themoviedb.org/3/discover/movie",
                params={
                    "api_key": TMDB_API_KEY,
                    "region": "IN",
                    "with_original_language": "hi|ta|te|ml|kn|bn",
                    "release_date.gte": start_all,
                    "release_date.lte": end_all,
                    "with_release_type": "2|3|4",
                    "sort_by": "popularity.desc",
                    "page": page,
                },
                timeout=15,
            )
            if not res.ok:
                break
            for m in res.json().get("results") or []:
                rel_date = (m.get("release_date") or "").strip()
                win = classify_window(rel_date, windows)
                if not win:
                    continue
                lang = LANG_MAP.get(m.get("original_language", ""), "Hindi")
                poster = f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else ""
                buckets[win].append({
                    "title": (m.get("title") or m.get("original_title") or "").strip(),
                    "release_date": rel_date,
                    "release_type": "Theatre",
                    "platform": "Theatres / OTT",
                    "format": "Movie",
                    "language": lang,
                    "genre": "Drama",
                    "synopsis": (m.get("overview") or "").strip(),
                    "poster_url": poster,
                    "tmdb_id": m.get("id"),
                    "tmdb_media": "movie",
                })
        except Exception as exc:
            print(f"[WARN] TMDB discover movie page {page}: {exc}")

    # 2. Discover Indian Web Series / TV Shows airing in this window
    try:
        res_tv = requests.get(
            "https://api.themoviedb.org/3/discover/tv",
            params={
                "api_key": TMDB_API_KEY,
                "with_origin_country": "IN",
                "first_air_date.gte": start_all,
                "first_air_date.lte": end_all,
                "sort_by": "popularity.desc",
                "page": 1,
            },
            timeout=15,
        )
        if res_tv.ok:
            for s in res_tv.json().get("results") or []:
                rel_date = (s.get("first_air_date") or "").strip()
                win = classify_window(rel_date, windows)
                if not win:
                    continue
                lang = LANG_MAP.get(s.get("original_language", ""), "Hindi")
                poster = f"https://image.tmdb.org/t/p/w500{s['poster_path']}" if s.get("poster_path") else ""
                buckets[win].append({
                    "title": (s.get("name") or s.get("original_name") or "").strip(),
                    "release_date": rel_date,
                    "release_type": "OTT",
                    "platform": "OTT",
                    "format": "Web Series",
                    "language": lang,
                    "genre": "Drama",
                    "synopsis": (s.get("overview") or "").strip(),
                    "poster_url": poster,
                    "tmdb_id": s.get("id"),
                    "tmdb_media": "tv",
                })
    except Exception as exc:
        print(f"[WARN] TMDB discover tv: {exc}")

    return buckets


# ==============================================================================
# LAYER 2: FREE ENTERTAINMENT RSS HEADLINE HARVESTER (NO API KEY NEEDED)
# ==============================================================================
def fetch_rss_ott_headlines() -> list:
    """Gather recent Indian OTT release headlines to extract titles & platforms."""
    headlines = []
    ott_keywords = ("ott", "netflix", "prime video", "hotstar", "jiohotstar", "zee5", "sonyliv", "streaming", "release")
    for feed_url in OTT_RSS_FEEDS:
        try:
            r = requests.get(feed_url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
            if not r.ok:
                continue
            root = ET.fromstring(r.content)
            for item in root.findall(".//item")[:35]:
                t = (item.findtext("title") or "").strip()
                d = (item.findtext("description") or "").strip()
                clean_d = re.sub(r"<[^>]+>", " ", d)
                combined = f"{t} — {clean_d[:220]}"
                if any(k in combined.lower() for k in ott_keywords):
                    headlines.append(combined)
        except Exception:
            continue
    return headlines[:35]


# ==============================================================================
# LAYER 3: SINGLE LIGHTWEIGHT GEMINI CALL (15 RPM / 500 RPD FREE TIER)
# ==============================================================================
def extract_json_object(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError("Invalid JSON from Gemini")


def fetch_gemini_ott_enrichment(windows: dict, rss_headlines: list) -> dict:
    """Single call to gemini-3.5-flash-lite with Google Search grounding."""
    empty = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not GEMINI_API_KEY:
        return empty

    p_s, p_e = windows["previous_week"]
    c_s, c_e = windows["current_week"]
    n_s, n_e = windows["next_two_weeks"]

    rss_context = "\n".join(f"- {h}" for h in rss_headlines[:20])

    prompt = f"""
List popular Indian OTT & theatrical Movies and Web Series releasing in India for these Fri-Thu windows:
- previous_week: {p_s:%Y-%m-%d} to {p_e:%Y-%m-%d}
- current_week: {c_s:%Y-%m-%d} to {c_e:%Y-%m-%d}
- next_two_weeks: {n_s:%Y-%m-%d} to {n_e:%Y-%m-%d}

Include earlier theatrical movies arriving on OTT (Netflix, Prime Video, JioHotstar, ZEE5, SonyLIV) using their OTT release date.
Recent Indian entertainment headlines for reference:
{rss_context}

Return ONLY valid JSON:
{{"previous_week":[],"current_week":[],"next_two_weeks":[]}}
Item schema: {{"title":"","release_date":"YYYY-MM-DD","release_type":"OTT|Theatre","platform":"","format":"Movie|Web Series","language":"","genre":"","synopsis":""}}
"""
    # Small pause avoids RPM collision if another workflow triggered at the exact same second
    time.sleep(5)

    for model_name in ["gemini-3.5-flash-lite", "gemini-3.8-flash"]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.1},
        }
        try:
            resp = requests.post(url, json=payload, timeout=75)
            if resp.status_code == 429:
                print(f"[WARN] 429 rate limit on {model_name}, waiting 12s before fallback...")
                time.sleep(12)
                continue
            if not resp.ok:
                print(f"[WARN] {model_name} HTTP {resp.status_code}")
                continue

            parts = resp.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
            full_text = "\n".join(p.get("text", "") for p in parts if p.get("text"))
            parsed = extract_json_object(full_text)
            print(f"[INFO] Gemini enrichment succeeded via {model_name}")
            return {
                "previous_week": parsed.get("previous_week") or [],
                "current_week": parsed.get("current_week") or [],
                "next_two_weeks": parsed.get("next_two_weeks") or [],
            }
        except Exception as exc:
            print(f"[WARN] Gemini enrichment skipped ({model_name}): {exc}")

    return empty


# ==============================================================================
# ENRICHMENT: TMDB POSTERS/PROVIDERS + OMDB IMDB RATINGS
# ==============================================================================
def enrich_item(item: dict) -> dict:
    title = str(item.get("title") or "").strip()
    fmt = str(item.get("format") or "Movie").strip()
    is_series = "series" in fmt.lower() or "show" in fmt.lower()
    endpoint = item.get("tmdb_media") or ("tv" if is_series else "movie")

    poster_url = str(item.get("poster_url") or "").strip()
    platform = str(item.get("platform") or "").strip()
    rel_type = str(item.get("release_type") or "OTT").strip()
    genre = str(item.get("genre") or "Drama").strip()
    synopsis = str(item.get("synopsis") or "").strip()
    tmdb_id = item.get("tmdb_id")
    imdb_id = ""

    if TMDB_API_KEY and (tmdb_id or title):
        try:
            if not tmdb_id:
                s_res = requests.get(
                    f"https://api.themoviedb.org/3/search/{endpoint}",
                    params={"api_key": TMDB_API_KEY, "query": title, "region": "IN"},
                    timeout=12,
                )
                results = (s_res.json().get("results") or []) if s_res.ok else []
                if not results:
                    m_res = requests.get(
                        "https://api.themoviedb.org/3/search/multi",
                        params={"api_key": TMDB_API_KEY, "query": title},
                        timeout=12,
                    )
                    if m_res.ok:
                        results = [
                            r for r in (m_res.json().get("results") or [])
                            if r.get("media_type") in ("movie", "tv")
                        ]
                        if results:
                            endpoint = results[0].get("media_type", endpoint)
                if results:
                    best = results[0]
                    tmdb_id = best.get("id")
                    if not poster_url and best.get("poster_path"):
                        poster_url = f"https://image.tmdb.org/t/p/w500{best['poster_path']}"
                    if not synopsis and best.get("overview"):
                        synopsis = best["overview"].strip()

            if tmdb_id:
                ext = requests.get(
                    f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}/external_ids",
                    params={"api_key": TMDB_API_KEY},
                    timeout=12,
                )
                if ext.ok:
                    imdb_id = (ext.json().get("imdb_id") or "").strip()

                # Check India Watch Providers if platform is generic
                if not platform or platform in ("TBA", "OTT", "Theatres / OTT"):
                    wp = requests.get(
                        f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}/watch/providers",
                        params={"api_key": TMDB_API_KEY},
                        timeout=12,
                    )
                    if wp.ok:
                        in_data = (wp.json().get("results") or {}).get("IN") or {}
                        flatrate = in_data.get("flatrate") or []
                        if flatrate:
                            platform = flatrate[0].get("provider_name", platform)
                            rel_type = "OTT"
        except Exception:
            pass

    imdb_rating = str(item.get("imdb_rating") or "").strip()
    imdb_votes = str(item.get("imdb_votes") or "").strip()
    imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else str(item.get("imdb_url") or "").strip()

    if OMDB_API_KEY and (imdb_id or title):
        try:
            params = {"apikey": OMDB_API_KEY, "i": imdb_id} if imdb_id else {"apikey": OMDB_API_KEY, "t": title}
            omdb_res = requests.get("https://www.omdbapi.com/", params=params, timeout=12)
            if omdb_res.ok:
                omdb = omdb_res.json()
                if omdb.get("Response") == "True":
                    if omdb.get("imdbRating") not in (None, "", "N/A"):
                        imdb_rating = omdb["imdbRating"].strip()
                    if omdb.get("imdbVotes") not in (None, "", "N/A"):
                        imdb_votes = omdb["imdbVotes"].strip()
                    if not imdb_url and omdb.get("imdbID"):
                        imdb_url = f"https://www.imdb.com/title/{omdb['imdbID'].strip()}/"
                    if not poster_url and omdb.get("Poster") not in (None, "", "N/A"):
                        poster_url = omdb["Poster"].strip()
                    if genre == "Drama" and omdb.get("Genre") not in (None, "", "N/A"):
                        genre = omdb["Genre"].split(",")[0].strip()
        except Exception:
            pass

    return {
        "title": title,
        "release_date": str(item.get("release_date") or "").strip(),
        "release_type": "Theatre" if "theat" in rel_type.lower() and platform in ("Theatres", "Theatres / OTT", "TBA", "") else "OTT",
        "platform": platform or "Theatres",
        "format": "Web Series" if is_series else "Movie",
        "language": str(item.get("language") or "Hindi").strip(),
        "genre": genre,
        "synopsis": synopsis,
        "poster_url": poster_url,
        "imdb_rating": imdb_rating,
        "imdb_votes": imdb_votes,
        "imdb_url": imdb_url,
    }


def main():
    windows = get_friday_windows()
    date_ranges = {k: f"{v[0]:%d %b} – {v[1]:%d %b}" for k, v in windows.items()}

    # 1. Direct TMDB India Discovery (never hits Gemini quota)
    tmdb_buckets = fetch_tmdb_india_releases(windows)

    # 2. Free RSS Headlines + Single Gemini Call (prioritize Gemini data when available since it has OTT platforms)
    rss_headlines = fetch_rss_ott_headlines()
    gemini_buckets = fetch_gemini_ott_enrichment(windows, rss_headlines)

    final_windows = {}
    for win_name in ["previous_week", "current_week", "next_two_weeks"]:
        merged_map = {}

        # Add TMDB items first
        for entry in tmdb_buckets.get(win_name, []):
            key = norm_key(entry.get("title", ""))
            if key:
                merged_map[key] = entry

        # Overlay Gemini items (which carry exact OTT platform names like Netflix / Prime Video / JioHotstar)
        for entry in gemini_buckets.get(win_name, []):
            if not isinstance(entry, dict):
                continue
            key = norm_key(entry.get("title", ""))
            if not key:
                continue
            if key in merged_map:
                existing = merged_map[key]
                if entry.get("platform") and entry["platform"] not in ("TBA", "OTT"):
                    existing["platform"] = entry["platform"]
                if entry.get("release_type"):
                    existing["release_type"] = entry["release_type"]
                if entry.get("release_date"):
                    existing["release_date"] = entry["release_date"]
                if entry.get("genre"):
                    existing["genre"] = entry["genre"]
                if entry.get("synopsis") and len(entry["synopsis"]) > len(existing.get("synopsis", "")):
                    existing["synopsis"] = entry["synopsis"]
            else:
                merged_map[key] = entry

        enriched_list = [enrich_item(v) for v in merged_map.values() if v.get("title")]
        final_windows[win_name] = enriched_list

    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": date_ranges,
        "windows": final_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in final_windows.values())
    print(f"[DONE] Saved releases.json with {total} titles across Friday–Thursday windows.")


if __name__ == "__main__":
    main()
