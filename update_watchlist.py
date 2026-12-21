import json
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()

IST = timezone(timedelta(hours=5, minutes=30))

DEFAULT_IN_PROVIDERS = {
    "8": "Netflix",
    "119": "Prime Video",
    "350": "Apple TV+",
    "2336": "JioHotstar",
    "232": "ZEE5",
    "122": "SonyLIV",
}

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

PLATFORM_ALIASES = {
    "amazon prime video": "Prime Video",
    "prime video": "Prime Video",
    "netflix": "Netflix",
    "jiohotstar": "JioHotstar",
    "hotstar": "JioHotstar",
    "disney+ hotstar": "JioHotstar",
    "zee5": "ZEE5",
    "sonyliv": "SonyLIV",
    "sonyliv amazon channel": "SonyLIV",
    "apple tv+": "Apple TV+",
    "apple tv": "Apple TV+",
    "hoichoi": "Hoichoi",
    "sun nxt": "Sun NXT",
    "aha": "Aha",
}


def get_friday_windows():
    now_ist = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    cur_fri = now_ist - timedelta(days=(now_ist.weekday() - 4) % 7)
    return {
        "previous_week": (cur_fri - timedelta(days=7), cur_fri - timedelta(days=1)),
        "current_week": (cur_fri, cur_fri + timedelta(days=6)),
        "next_two_weeks": (cur_fri + timedelta(days=7), cur_fri + timedelta(days=20)),
    }


def norm_key(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def valid_date(d: str) -> bool:
    try:
        datetime.strptime((d or "")[:10], "%Y-%m-%d")
        return True
    except ValueError:
        return False


def classify_window(d: str, windows: dict) -> str:
    if not valid_date(d):
        return ""
    dt = datetime.strptime(d[:10], "%Y-%m-%d").replace(tzinfo=IST)
    for key, (start, end) in windows.items():
        if start <= dt <= end:
            return key
    return ""


def normalize_platform(raw_platform: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw_platform or "").strip())
    if not cleaned:
        return "Theatres"
    lower = cleaned.lower()
    for alias, canonical in PLATFORM_ALIASES.items():
        if alias in lower:
            return canonical
    return cleaned


def is_legacy_rerun(item: dict, imdb_id: str) -> bool:
    if (item.get("format") or "").lower() != "web series":
        return False
    if re.search(r"\b(19\d{2}|20[01]\d)\b", item.get("release_date") or ""):
        return True
    if imdb_id and not item.get("from_ott_feed"):
        digits = re.sub(r"\D", "", imdb_id)
        if digits.isdigit() and int(digits) < 3000000:
            return True
    return False


def resolve_india_provider_ids() -> dict:
    providers = dict(DEFAULT_IN_PROVIDERS)
    if not TMDB_API_KEY:
        return providers
    try:
        res = requests.get(
            "https://api.themoviedb.org/3/watch/providers/movie",
            params={"api_key": TMDB_API_KEY, "watch_region": "IN"},
            timeout=12,
        )
        if res.ok:
            for row in res.json().get("results") or []:
                pid = str(row.get("provider_id") or "")
                name = normalize_platform(row.get("provider_name") or "")
                if name in ("Netflix", "Prime Video", "Apple TV+", "JioHotstar", "ZEE5", "SonyLIV"):
                    providers[pid] = name
    except Exception as exc:
        print(f"[DIAG] provider lookup fallback: {exc}")
    return providers


def fetch_tmdb_windowed_releases(windows: dict, providers: dict, stats: dict) -> dict:
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY:
        return buckets

    start_all = (windows["previous_week"][0] - timedelta(days=3)).strftime("%Y-%m-%d")
    end_all = windows["next_two_weeks"][1].strftime("%Y-%m-%d")
    provider_pipe = "|".join(providers.keys())

    queries = [
        # Indian theatrical & digital
        ("movie", "discover/movie", "release_date", {
            "region": "IN",
            "with_original_language": "hi|ta|te|ml|kn|bn|mr|pa",
        }),
        # Indian OTT / digital premieres
        ("movie", "discover/movie", "release_date", {
            "watch_region": "IN",
            "with_watch_providers": provider_pipe,
            "with_release_type": "4|6",
        }),
        # Popular English OTT movies in India
        ("movie", "discover/movie", "release_date", {
            "watch_region": "IN",
            "with_original_language": "en",
            "with_watch_providers": "8|119|350|2336",
        }),
        # Indian TV / Web Series
        ("tv", "discover/tv", "first_air_date", {
            "with_origin_country": "IN",
        }),
        # English & Indian OTT TV premieres / new episodes in window
        ("tv", "discover/tv", "air_date", {
            "watch_region": "IN",
            "with_watch_providers": provider_pipe,
        }),
    ]

    for media, endpoint, date_field, extra in queries:
        for page in (1, 2, 3):
            try:
                params = {
                    "api_key": TMDB_API_KEY,
                    f"{date_field}.gte": start_all,
                    f"{date_field}.lte": end_all,
                    "sort_by": "popularity.desc",
                    "include_adult": "false",
                    "page": page,
                    **extra,
                }
                res = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=params, timeout=15)
                if not res.ok:
                    break
                rows = res.json().get("results") or []
                if not rows:
                    break
                for m in rows:
                    rd = (m.get("release_date") or m.get("first_air_date") or m.get(date_field) or "")[:10]
                    win = classify_window(rd, windows)
                    if not win:
                        continue
                    title = (m.get("title") or m.get("name") or "").strip()
                    if len(title) < 2:
                        continue
                    lang_code = m.get("original_language", "")
                    is_ott_query = "with_watch_providers" in extra or media == "tv"
                    buckets[win].append({
                        "title": title,
                        "release_date": rd,
                        "release_type": "OTT" if is_ott_query else "Theatre",
                        "platform": "OTT" if is_ott_query else "Theatres",
                        "format": "Web Series" if media == "tv" else "Movie",
                        "language": LANG_MAP.get(lang_code, "English" if lang_code == "en" else "Hindi"),
                        "genre": "Drama",
                        "synopsis": (m.get("overview") or "").strip(),
                        "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
                        "tmdb_id": m.get("id"),
                        "tmdb_media": media,
                        "popularity": float(m.get("popularity") or 0) + (15.0 if is_ott_query else 0.0),
                        "from_ott_feed": is_ott_query,
                        "is_fresh_ott": True,
                    })
                    stats["tmdb"] += 1
            except Exception as exc:
                print(f"[DIAG] TMDB {endpoint} p{page} err: {exc}")
                break
    return buckets


def fetch_tmdb_english_and_india_ott_catalog(windows: dict, providers: dict, stats: dict) -> dict:
    """Pull popular English + Indian OTT catalog items tagged distinctly from fresh window drops."""
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY:
        return buckets

    cur_start = windows["current_week"][0].strftime("%Y-%m-%d")
    for pid, pname in providers.items():
        for media, endpoint, title_field, date_field in [
            ("movie", "discover/movie", "title", "release_date"),
            ("tv", "discover/tv", "name", "first_air_date"),
        ]:
            try:
                res = requests.get(
                    f"https://api.themoviedb.org/3/{endpoint}",
                    params={
                        "api_key": TMDB_API_KEY,
                        "watch_region": "IN",
                        "with_watch_providers": pid,
                        "with_original_language": "en|hi|ta|te|ml|kn|bn",
                        "sort_by": "popularity.desc",
                        "include_adult": "false",
                        "page": 1,
                    },
                    timeout=12,
                )
                if not res.ok:
                    continue
                for m in (res.json().get("results") or [])[:6]:
                    lang_code = m.get("original_language", "")
                    if lang_code not in LANG_MAP:
                        continue
                    title = (m.get(title_field) or "").strip()
                    if len(title) < 2:
                        continue
                    rd = (m.get(date_field) or cur_start)[:10]
                    win = classify_window(rd, windows) or "current_week"
                    buckets[win].append({
                        "title": title,
                        "release_date": rd,
                        "release_type": "OTT",
                        "platform": pname,
                        "format": "Web Series" if media == "tv" else "Movie",
                        "language": LANG_MAP.get(lang_code, "English"),
                        "genre": "Drama",
                        "synopsis": (m.get("overview") or "").strip(),
                        "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
                        "tmdb_id": m.get("id"),
                        "tmdb_media": media,
                        "popularity": float(m.get("popularity") or 0),
                        "from_ott_feed": True,
                        "is_fresh_ott": False,
                    })
                    stats["ott_provider"] += 1
            except Exception:
                continue
    return buckets


def fetch_rss_candidates(windows: dict, stats: dict) -> dict:
    """Extract candidate titles from Indian entertainment RSS and resolve via TMDB search."""
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    headlines = []
    for feed_url in OTT_RSS_FEEDS:
        try:
            r = requests.get(feed_url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if not r.ok:
                continue
            for item in ET.fromstring(r.content).findall(".//item")[:35]:
                title = (item.findtext("title") or "").strip()
                if any(k in title.lower() for k in ("ott", "netflix", "prime", "apple tv", "hotstar", "zee5", "sonyliv", "release", "streaming")):
                    headlines.append(title)
                    stats["rss"] += 1
        except Exception:
            continue

    if not TMDB_API_KEY:
        return {"headlines": headlines[:25], "buckets": buckets}

    # Extract quoted/capitalized candidate phrases for late-indexed titles
    candidates = []
    for h in headlines[:20]:
        cleaned = re.split(r"\s+[-|:]\s+", h)[0]
        cleaned = re.sub(r"\b(OTT|Review|Release Date|Trailer|Explained|Streaming)\b", "", cleaned, flags=re.I).strip()
        if 3 <= len(cleaned) <= 55:
            candidates.append(cleaned)

    default_date = windows["current_week"][0].strftime("%Y-%m-%d")
    for cand in candidates[:12]:
        try:
            sr = requests.get(
                "https://api.themoviedb.org/3/search/multi",
                params={"api_key": TMDB_API_KEY, "query": cand, "include_adult": "false"},
                timeout=8,
            )
            results = (sr.json().get("results") or []) if sr.ok else []
            top = next((x for x in results if x.get("media_type") in ("movie", "tv")), None)
            if not top:
                continue
            media = top.get("media_type")
            title = (top.get("title") or top.get("name") or "").strip()
            rd = (top.get("release_date") or top.get("first_air_date") or default_date)[:10]
            win = classify_window(rd, windows) or "current_week"
            lang_code = top.get("original_language", "hi")
            buckets[win].append({
                "title": title,
                "release_date": rd,
                "release_type": "OTT",
                "platform": "OTT",
                "format": "Web Series" if media == "tv" else "Movie",
                "language": LANG_MAP.get(lang_code, "Hindi"),
                "genre": "Drama",
                "synopsis": (top.get("overview") or "").strip(),
                "poster_url": f"https://image.tmdb.org/t/p/w500{top['poster_path']}" if top.get("poster_path") else "",
                "tmdb_id": top.get("id"),
                "tmdb_media": media,
                "popularity": float(top.get("popularity") or 0) + 40.0,
                "from_ott_feed": True,
                "is_fresh_ott": True,
            })
        except Exception:
            continue

    return {"headlines": headlines[:25], "buckets": buckets}


def fetch_gemini_releases(windows: dict, headlines: list, stats: dict) -> dict:
    empty = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not GEMINI_API_KEY:
        return empty
    p_s, p_e = windows["previous_week"]
    c_s, c_e = windows["current_week"]
    n_s, n_e = windows["next_two_weeks"]
    prompt = (
        f"List notable Indian OTT & theatre Movies/Web Series AND popular English OTT releases streaming in India "
        f"(Netflix, Prime Video, Apple TV+, JioHotstar, ZEE5, SonyLIV) across Friday-to-Thursday windows: "
        f"previous_week ({p_s:%Y-%m-%d} to {p_e:%Y-%m-%d}), current_week ({c_s:%Y-%m-%d} to {c_e:%Y-%m-%d}), "
        f"next_two_weeks ({n_s:%Y-%m-%d} to {n_e:%Y-%m-%d}). "
        f"Headlines: {' | '.join(headlines[:14])}. "
        f'Return ONLY JSON {{"previous_week":[],"current_week":[],"next_two_weeks":[]}} with items '
        f'{{"title":"","release_date":"YYYY-MM-DD","release_type":"OTT|Theatre","platform":"","format":"Movie|Web Series","language":"","genre":"","synopsis":""}}.'
    )

    # Try google-genai SDK first if installed, then REST fallback
    try:
        from google import genai
        client = genai.Client(api_key=GEMINI_API_KEY)
        for model in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config={"temperature": 0.15, "tools": [{"google_search": {}}]},
                )
                txt = (resp.text or "").strip()
                txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I)
                start, end = txt.find("{"), txt.rfind("}")
                if start != -1 and end > start:
                    parsed = json.loads(txt[start : end + 1])
                    out = {k: parsed.get(k) or [] for k in empty}
                    stats["gemini"] = sum(len(v) for v in out.values())
                    return out
            except Exception as exc:
                print(f"[DIAG] genai SDK {model} error: {exc}")
    except Exception:
        pass

    time.sleep(2)
    for model in ("gemini-2.5-flash", "gemini-2.5-flash-lite"):
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}",
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "tools": [{"google_search": {}}],
                    "generationConfig": {"temperature": 0.15},
                },
                timeout=80,
            )
            if resp.status_code == 429:
                time.sleep(6)
                continue
            if not resp.ok:
                continue
            parts = resp.json().get("candidates", [{}])[0].get("content", {}).get("parts", [])
            txt = "\n".join(p.get("text", "") for p in parts if p.get("text"))
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip(), flags=re.I)
            start, end = txt.find("{"), txt.rfind("}")
            if start != -1 and end > start:
                parsed = json.loads(txt[start : end + 1])
                out = {k: parsed.get(k) or [] for k in empty}
                stats["gemini"] = sum(len(v) for v in out.values())
                return out
        except Exception as exc:
            print(f"[DIAG] Gemini REST {model} error: {exc}")
    return empty


def enrich_item(item: dict, stats: dict) -> dict:
    title = (item.get("title") or "").strip()
    is_tv = "series" in (item.get("format") or "").lower() or item.get("tmdb_media") == "tv"
    endpoint = item.get("tmdb_media") or ("tv" if is_tv else "movie")
    poster = (item.get("poster_url") or "").strip()
    platform = normalize_platform(item.get("platform") or "")
    tmdb_id = item.get("tmdb_id")
    imdb_id = ""

    if TMDB_API_KEY and (tmdb_id or title):
        try:
            if not tmdb_id:
                sr = requests.get(
                    f"https://api.themoviedb.org/3/search/{endpoint}",
                    params={"api_key": TMDB_API_KEY, "query": title, "region": "IN"},
                    timeout=10,
                )
                results = (sr.json().get("results") or []) if sr.ok else []
                if results:
                    tmdb_id = results[0].get("id")
                    if not poster and results[0].get("poster_path"):
                        poster = f"https://image.tmdb.org/t/p/w500{results[0]['poster_path']}"
            if tmdb_id:
                ext = requests.get(
                    f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}/external_ids",
                    params={"api_key": TMDB_API_KEY},
                    timeout=10,
                )
                if ext.ok:
                    imdb_id = (ext.json().get("imdb_id") or "").strip()
                if platform in ("Theatres", "OTT", "TBA"):
                    wp = requests.get(
                        f"https://api.themoviedb.org/3/{endpoint}/{tmdb_id}/watch/providers",
                        params={"api_key": TMDB_API_KEY},
                        timeout=10,
                    )
                    flat = (((wp.json().get("results") or {}).get("IN") or {}).get("flatrate") or []) if wp.ok else []
                    if flat:
                        platform = normalize_platform(flat[0].get("provider_name", platform))
        except Exception:
            pass

    rating, votes = "", ""
    imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""
    if OMDB_API_KEY and (imdb_id or title):
        try:
            params = {"apikey": OMDB_API_KEY, "i": imdb_id} if imdb_id else {"apikey": OMDB_API_KEY, "t": title}
            omdb = requests.get("https://www.omdbapi.com/", params=params, timeout=10).json()
            if omdb.get("Response") == "True":
                if omdb.get("imdbRating") not in (None, "", "N/A"):
                    rating = omdb["imdbRating"].strip()
                if omdb.get("imdbVotes") not in (None, "", "N/A"):
                    votes = omdb["imdbVotes"].strip()
                if not imdb_url and omdb.get("imdbID"):
                    imdb_url = f"https://www.imdb.com/title/{omdb['imdbID'].strip()}/"
                if not poster and omdb.get("Poster") not in (None, "", "N/A"):
                    poster = omdb["Poster"].strip()
        except Exception:
            pass

    if not poster:
        stats["missing_poster"] += 1
    if not rating:
        stats["missing_rating"] += 1

    rel_type = "OTT" if platform != "Theatres" or "ott" in (item.get("release_type") or "").lower() else "Theatre"

    return {
        "title": title,
        "release_date": (item.get("release_date") or "")[:10],
        "release_type": rel_type,
        "platform": platform,
        "format": "Web Series" if is_tv else "Movie",
        "language": item.get("language") or "Hindi",
        "genre": item.get("genre") or "Drama",
        "synopsis": (item.get("synopsis") or "").strip(),
        "poster_url": poster,
        "imdb_rating": rating,
        "imdb_votes": votes,
        "imdb_url": imdb_url,
        "is_fresh_ott": bool(item.get("is_fresh_ott", True)),
    }


def main():
    stats = {
        "tmdb": 0,
        "ott_provider": 0,
        "rss": 0,
        "gemini": 0,
        "dropped_legacy": 0,
        "missing_poster": 0,
        "missing_rating": 0,
    }
    windows = get_friday_windows()
    providers = resolve_india_provider_ids()

    windowed_buckets = fetch_tmdb_windowed_releases(windows, providers, stats)
    rss_pack = fetch_rss_candidates(windows, stats)
    rss_buckets = rss_pack["buckets"]
    catalog_buckets = fetch_tmdb_english_and_india_ott_catalog(windows, providers, stats)
    gemini_buckets = fetch_gemini_releases(windows, rss_pack["headlines"], stats)

    seen_global = set()
    final_windows = {}

    for win in ("previous_week", "current_week", "next_two_weeks"):
        merged = {}
        # Prioritize fresh windowed items & RSS matches before catalog fallback
        for src in (rss_buckets, windowed_buckets, catalog_buckets):
            for entry in src.get(win, []):
                key = norm_key(entry.get("title"))
                if key and key not in merged:
                    merged[key] = entry

        for entry in gemini_buckets.get(win, []):
            if not isinstance(entry, dict):
                continue
            key = norm_key(entry.get("title"))
            if not key:
                continue
            entry["from_ott_feed"] = True
            entry["is_fresh_ott"] = True
            if key in merged:
                if entry.get("platform"):
                    merged[key]["platform"] = normalize_platform(entry["platform"])
                if entry.get("release_type"):
                    merged[key]["release_type"] = entry["release_type"]
                if valid_date(entry.get("release_date")):
                    merged[key]["release_date"] = entry["release_date"][:10]
                merged[key]["is_fresh_ott"] = True
                if entry.get("synopsis") and len(entry["synopsis"]) > len(merged[key].get("synopsis", "")):
                    merged[key]["synopsis"] = entry["synopsis"]
            else:
                merged[key] = entry

        rows = []
        ordered = sorted(
            merged.values(),
            key=lambda z: (1 if z.get("is_fresh_ott") else 0, float(z.get("popularity") or 0)),
            reverse=True,
        )
        for entry in ordered:
            key = norm_key(entry.get("title"))
            if not key or key in seen_global:
                continue
            if is_legacy_rerun(entry, ""):
                stats["dropped_legacy"] += 1
                continue
            enriched = enrich_item(entry, stats)
            imdb_id = re.search(r"tt\d+", enriched.get("imdb_url") or "")
            if is_legacy_rerun(entry, imdb_id.group(0) if imdb_id else ""):
                stats["dropped_legacy"] += 1
                continue
            seen_global.add(key)
            rows.append(enriched)

        final_windows[win] = rows

    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {k: f"{v[0]:%d %b}–{v[1]:%d %b}" for k, v in windows.items()},
        "diagnostics": stats,
        "windows": final_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in final_windows.values())
    print(f"[DIAG] stats={stats} total={total}")


if __name__ == "__main__":
    main()
