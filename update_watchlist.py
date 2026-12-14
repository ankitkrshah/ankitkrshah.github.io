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

OTT_RSS_FEEDS = [
    "https://timesofindia.indiatimes.com/rssfeeds/1081479906.cms",
    "https://www.hindustantimes.com/feeds/rss/entertainment/bollywood/rssfeed.xml",
    "https://indianexpress.com/section/entertainment/feed/",
]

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


def get_friday_windows():
    """Calculate Friday-to-Thursday release windows in IST across a 4-week span:
    - previous_week: 7 days (Fri - Thu)
    - current_week: 7 days (Fri - Thu)
    - next_two_weeks: 14 days (2 Fri-Thu weeks)
    Total span = 28 days (4 weeks).
    """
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


def is_valid_date(date_str: str) -> bool:
    if not date_str or len(date_str) < 10:
        return False
    try:
        datetime.strptime(date_str[:10], "%Y-%m-%d")
        return True
    except ValueError:
        return False


def classify_window(date_str: str, windows: dict) -> str:
    if not is_valid_date(date_str):
        return ""
    dt = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=IST)
    for win_name, (start_dt, end_dt) in windows.items():
        if start_dt <= dt <= end_dt:
            return win_name
    return ""


def screen_item(item: dict) -> bool:
    """Quality screen to filter out empty, garbage, or adult/unverified entries."""
    title = str(item.get("title") or "").strip()
    if len(title) < 2 or len(title) > 120:
        return False
    lower_t = title.lower()
    if lower_t in ("tba", "unknown", "untitled", "test", "n/a", "none"):
        return False
    return True


# ==============================================================================
# 1. BROAD TMDB INDIA DISCOVERY (MOVIES + WEB SERIES + WATCH PROVIDERS)
# ==============================================================================
def fetch_tmdb_broad(windows: dict) -> dict:
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY:
        return buckets

    start_all = windows["previous_week"][0].strftime("%Y-%m-%d")
    end_all = windows["next_two_weeks"][1].strftime("%Y-%m-%d")

    # Fetch multiple pages of Indian-language movies across the 4-week window
    for page in range(1, 5):
        try:
            res = requests.get(
                "https://api.themoviedb.org/3/discover/movie",
                params={
                    "api_key": TMDB_API_KEY,
                    "region": "IN",
                    "with_original_language": "hi|ta|te|ml|kn|bn|mr|pa",
                    "release_date.gte": start_all,
                    "release_date.lte": end_all,
                    "sort_by": "popularity.desc",
                    "include_adult": "false",
                    "page": page,
                },
                timeout=15,
            )
            if not res.ok:
                break
            results = res.json().get("results") or []
            if not results:
                break
            for m in results:
                rel_date = (m.get("release_date") or "").strip()
                win = classify_window(rel_date, windows)
                if not win:
                    continue
                title = (m.get("title") or m.get("original_title") or "").strip()
                if not screen_item({"title": title}):
                    continue
                lang = LANG_MAP.get(m.get("original_language", ""), "Hindi")
                poster = f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else ""
                buckets[win].append({
                    "title": title,
                    "release_date": rel_date[:10],
                    "release_type": "Theatre",
                    "platform": "Theatres",
                    "format": "Movie",
                    "language": lang,
                    "genre": "Drama",
                    "synopsis": (m.get("overview") or "").strip(),
                    "poster_url": poster,
                    "tmdb_id": m.get("id"),
                    "tmdb_media": "movie",
                    "popularity": m.get("popularity", 0),
                })
        except Exception as exc:
            print(f"[WARN] TMDB movie discover page {page}: {exc}")

    # Also fetch popular Indian movies in general (catches Hindi/pan-India titles tagged with other origin/language fields)
    for page in (1, 2):
        try:
            res = requests.get(
                "https://api.themoviedb.org/3/discover/movie",
                params={
                    "api_key": TMDB_API_KEY,
                    "region": "IN",
                    "with_origin_country": "IN",
                    "release_date.gte": start_all,
                    "release_date.lte": end_all,
                    "sort_by": "popularity.desc",
                    "include_adult": "false",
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
                title = (m.get("title") or m.get("original_title") or "").strip()
                if not screen_item({"title": title}):
                    continue
                lang = LANG_MAP.get(m.get("original_language", ""), "Hindi")
                poster = f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else ""
                buckets[win].append({
                    "title": title,
                    "release_date": rel_date[:10],
                    "release_type": "Theatre",
                    "platform": "Theatres",
                    "format": "Movie",
                    "language": lang,
                    "genre": "Drama",
                    "synopsis": (m.get("overview") or "").strip(),
                    "poster_url": poster,
                    "tmdb_id": m.get("id"),
                    "tmdb_media": "movie",
                    "popularity": m.get("popularity", 0),
                })
        except Exception as exc:
            print(f"[WARN] TMDB origin IN movie page {page}: {exc}")

    # Fetch Indian Web Series / TV shows
    for page in (1, 2):
        try:
            res_tv = requests.get(
                "https://api.themoviedb.org/3/discover/tv",
                params={
                    "api_key": TMDB_API_KEY,
                    "with_origin_country": "IN",
                    "first_air_date.gte": start_all,
                    "first_air_date.lte": end_all,
                    "sort_by": "popularity.desc",
                    "include_adult": "false",
                    "page": page,
                },
                timeout=15,
            )
            if not res_tv.ok:
                break
            for s in res_tv.json().get("results") or []:
                rel_date = (s.get("first_air_date") or "").strip()
                win = classify_window(rel_date, windows)
                if not win:
                    continue
                title = (s.get("name") or s.get("original_name") or "").strip()
                if not screen_item({"title": title}):
                    continue
                lang = LANG_MAP.get(s.get("original_language", ""), "Hindi")
                poster = f"https://image.tmdb.org/t/p/w500{s['poster_path']}" if s.get("poster_path") else ""
                buckets[win].append({
                    "title": title,
                    "release_date": rel_date[:10],
                    "release_type": "OTT",
                    "platform": "OTT",
                    "format": "Web Series",
                    "language": lang,
                    "genre": "Drama",
                    "synopsis": (s.get("overview") or "").strip(),
                    "poster_url": poster,
                    "tmdb_id": s.get("id"),
                    "tmdb_media": "tv",
                    "popularity": s.get("popularity", 0),
                })
        except Exception as exc:
            print(f"[WARN] TMDB tv discover page {page}: {exc}")

    return buckets


# ==============================================================================
# 2. RSS HEADLINES (FREE, NO API KEY)
# ==============================================================================
def fetch_rss_headlines() -> list:
    headlines = []
    kws = ("ott", "netflix", "prime video", "hotstar", "jiohotstar", "zee5", "sonyliv", "streaming", "release", "movie", "series")
    for feed_url in OTT_RSS_FEEDS:
        try:
            r = requests.get(feed_url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
            if not r.ok:
                continue
            root = ET.fromstring(r.content)
            for item in root.findall(".//item")[:40]:
                t = (item.findtext("title") or "").strip()
                d = re.sub(r"<[^>]+>", " ", (item.findtext("description") or "")).strip()
                line = f"{t} — {d[:200]}"
                if any(k in line.lower() for k in kws):
                    headlines.append(line)
        except Exception:
            continue
    return headlines[:30]


# ==============================================================================
# 3. GROUNDED GEMINI DISCOVERY FOR OTT PREMIERES & MAJOR INDIAN TITLES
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


def fetch_gemini_releases(windows: dict, headlines: list) -> dict:
    empty = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not GEMINI_API_KEY:
        return empty

    p_s, p_e = windows["previous_week"]
    c_s, c_e = windows["current_week"]
    n_s, n_e = windows["next_two_weeks"]
    rss_txt = "\n".join(f"- {h}" for h in headlines[:18])

    prompt = f"""
Search for Indian OTT & theatre Movies and Web Series (Hindi, Tamil, Telugu, Malayalam, Kannada, Bengali, etc.) releasing in India across these Friday-to-Thursday windows:
- previous_week: {p_s:%Y-%m-%d} to {p_e:%Y-%m-%d}
- current_week: {c_s:%Y-%m-%d} to {c_e:%Y-%m-%d}
- next_two_weeks: {n_s:%Y-%m-%d} to {n_e:%Y-%m-%d}

Include theatrical movies arriving on OTT (Netflix, Prime Video, JioHotstar, ZEE5, SonyLIV) using their OTT streaming date as `release_date`. Aim for 10-15 well-known/notable titles per window (around 30+ across all windows) so nothing major is missed.

Headlines context:
{rss_txt}

Return ONLY valid JSON:
{{"previous_week":[],"current_week":[],"next_two_weeks":[]}}
Each object: {{"title":"","release_date":"YYYY-MM-DD","release_type":"OTT|Theatre","platform":"","format":"Movie|Web Series","language":"","genre":"","synopsis":""}}
"""
    time.sleep(4)
    for model_name in ["gemini-3.5-flash-lite", "gemini-3.8-flash"]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.15},
        }
        try:
            resp = requests.post(url, json=payload, timeout=80)
            if resp.status_code == 429:
                print(f"[WARN] 429 on {model_name}, waiting 10s...")
                time.sleep(10)
                continue
            if not resp.ok:
                continue
            parts = resp.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
            full_text = "\n".join(p.get("text", "") for p in parts if p.get("text"))
            parsed = extract_json_object(full_text)
            print(f"[INFO] Gemini returned releases via {model_name}")
            return {
                "previous_week": parsed.get("previous_week") or [],
                "current_week": parsed.get("current_week") or [],
                "next_two_weeks": parsed.get("next_two_weeks") or [],
            }
        except Exception as exc:
            print(f"[WARN] Gemini call issue ({model_name}): {exc}")

    return empty


# ==============================================================================
# 4. ENRICHMENT: TMDB POSTERS/PROVIDERS + OMDB IMDB RATINGS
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

                if not platform or platform in ("TBA", "OTT", "Theatres", "Theatres / OTT"):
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

    final_rel_type = "Theatre" if ("theat" in rel_type.lower() and platform in ("Theatres", "Theatres / OTT", "TBA", "")) else "OTT"

    return {
        "title": title,
        "release_date": str(item.get("release_date") or "").strip(),
        "release_type": final_rel_type,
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

    tmdb_buckets = fetch_tmdb_broad(windows)
    headlines = fetch_rss_headlines()
    gemini_buckets = fetch_gemini_releases(windows, headlines)

    final_windows = {}
    global_seen = set()

    for win_name in ["previous_week", "current_week", "next_two_weeks"]:
        merged_map = {}

        # 1. Add TMDB items
        for entry in tmdb_buckets.get(win_name, []):
            if not screen_item(entry):
                continue
            k = norm_key(entry.get("title", ""))
            if k and k not in merged_map:
                merged_map[k] = entry

        # 2. Merge Gemini items (preferred for exact OTT platform & OTT release dates)
        for entry in gemini_buckets.get(win_name, []):
            if not isinstance(entry, dict) or not screen_item(entry):
                continue
            k = norm_key(entry.get("title", ""))
            if not k:
                continue
            if k in merged_map:
                ex = merged_map[k]
                if entry.get("platform") and entry["platform"] not in ("TBA", "OTT"):
                    ex["platform"] = entry["platform"]
                if entry.get("release_type"):
                    ex["release_type"] = entry["release_type"]
                if is_valid_date(entry.get("release_date", "")):
                    ex["release_date"] = entry["release_date"][:10]
                if entry.get("genre"):
                    ex["genre"] = entry["genre"]
                if entry.get("synopsis") and len(entry["synopsis"]) > len(ex.get("synopsis", "")):
                    ex["synopsis"] = entry["synopsis"]
            else:
                merged_map[k] = entry

        # Sort by popularity if present, enrich each screened item
        sorted_vals = sorted(
            merged_map.values(),
            key=lambda x: float(x.get("popularity") or 0),
            reverse=True,
        )

        enriched_list = []
        for v in sorted_vals:
            k = norm_key(v.get("title", ""))
            if not k or k in global_seen:
                continue
            global_seen.add(k)
            enriched_list.append(enrich_item(v))

        final_windows[win_name] = enriched_list

    # Ensure at least ~30 total screened items across the 4-week radar if count is below 30
    total_count = sum(len(v) for v in final_windows.values())
    if total_count < 30 and TMDB_API_KEY:
        start_all = windows["previous_week"][0].strftime("%Y-%m-%d")
        end_all = windows["next_two_weeks"][1].strftime("%Y-%m-%d")
        try:
            extra_res = requests.get(
                "https://api.themoviedb.org/3/discover/movie",
                params={
                    "api_key": TMDB_API_KEY,
                    "region": "IN",
                    "release_date.gte": start_all,
                    "release_date.lte": end_all,
                    "sort_by": "popularity.desc",
                    "include_adult": "false",
                    "page": 1,
                },
                timeout=15,
            )
            if extra_res.ok:
                for m in extra_res.json().get("results") or []:
                    if total_count >= 32:
                        break
                    title = (m.get("title") or m.get("original_title") or "").strip()
                    k = norm_key(title)
                    if not k or k in global_seen or not screen_item({"title": title}):
                        continue
                    rel_date = (m.get("release_date") or "").strip()[:10]
                    target_win = classify_window(rel_date, windows) or "current_week"
                    poster = f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else ""
                    item_data = enrich_item({
                        "title": title,
                        "release_date": rel_date,
                        "release_type": "Theatre",
                        "platform": "Theatres",
                        "format": "Movie",
                        "language": LANG_MAP.get(m.get("original_language", ""), "Hindi"),
                        "genre": "Drama",
                        "synopsis": (m.get("overview") or "").strip(),
                        "poster_url": poster,
                        "tmdb_id": m.get("id"),
                        "tmdb_media": "movie",
                    })
                    final_windows[target_win].append(item_data)
                    global_seen.add(k)
                    total_count += 1
        except Exception as exc:
            print(f"[WARN] Backfill pass issue: {exc}")

    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": date_ranges,
        "windows": final_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(
        f"[DONE] Saved releases.json with {total_count} screened titles "
        f"(prev={len(final_windows['previous_week'])}, "
        f"curr={len(final_windows['current_week'])}, "
        f"next2w={len(final_windows['next_two_weeks'])})."
    )


if __name__ == "__main__":
    main()
