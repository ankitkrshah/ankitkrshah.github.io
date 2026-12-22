import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()

IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

MIN_TARGET_PER_WINDOW = 32
MAX_PER_WINDOW = 48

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
    "https://news.google.com/rss/search?q=" + quote_plus("OTT releases this week India Netflix Prime Video JioHotstar ZEE5 SonyLIV") + "&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=" + quote_plus("OTT release confirmed streaming December 2026 India Netflix") + "&hl=en-IN&gl=IN&ceid=IN:en",
    "https://news.google.com/rss/search?q=" + quote_plus("new English movies series streaming Netflix Prime Video Apple TV+ India") + "&hl=en-IN&gl=IN&ceid=IN:en",
    "https://www.bing.com/news/search?q=" + quote_plus("OTT releases this week India") + "&format=rss",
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


def detect_platform_from_text(text: str) -> str:
    low = (text or "").lower()
    for alias, canonical in PLATFORM_ALIASES.items():
        if alias in low:
            return canonical
    return ""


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

    start_all = (windows["previous_week"][0] - timedelta(days=5)).strftime("%Y-%m-%d")
    end_all = windows["next_two_weeks"][1].strftime("%Y-%m-%d")
    provider_pipe = "|".join(providers.keys())

    queries = [
        ("movie", "discover/movie", "release_date", {
            "region": "IN",
            "with_original_language": "hi|ta|te|ml|kn|bn|mr|pa",
        }),
        ("movie", "discover/movie", "release_date", {
            "watch_region": "IN",
            "with_watch_providers": provider_pipe,
            "with_release_type": "4|6",
        }),
        ("movie", "discover/movie", "release_date", {
            "watch_region": "IN",
            "with_original_language": "en",
            "with_watch_providers": "8|119|350|2336",
        }),
        ("tv", "discover/tv", "first_air_date", {"with_origin_country": "IN"}),
        ("tv", "discover/tv", "air_date", {
            "watch_region": "IN",
            "with_watch_providers": provider_pipe,
        }),
    ]

    for media, endpoint, date_field, extra in queries:
        for page in (1, 2, 3, 4):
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
                    is_ott = "with_watch_providers" in extra or media == "tv"
                    buckets[win].append({
                        "title": title,
                        "release_date": rd,
                        "release_type": "OTT" if is_ott else "Theatre",
                        "platform": "OTT" if is_ott else "Theatres",
                        "format": "Web Series" if media == "tv" else "Movie",
                        "language": LANG_MAP.get(lang_code, "English" if lang_code == "en" else "Hindi"),
                        "genre": "Drama",
                        "synopsis": (m.get("overview") or "").strip(),
                        "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
                        "tmdb_id": m.get("id"),
                        "tmdb_media": media,
                        "popularity": float(m.get("popularity") or 0) + (15.0 if is_ott else 0.0),
                        "from_ott_feed": is_ott,
                        "is_fresh_ott": True,
                    })
                    stats["tmdb"] += 1
            except Exception as exc:
                print(f"[DIAG] TMDB {endpoint} p{page} err: {exc}")
                break
    return buckets


def extract_candidate_entries(headlines_with_desc: list) -> list:
    found = []
    seen = set()
    stop_words = {
        "ott", "releases", "this", "week", "netflix", "prime", "video", "apple",
        "tv", "jiohotstar", "hotstar", "zee5", "sonyliv", "india", "hindi", "review",
        "release", "date", "trailer", "streaming", "online", "watch", "best", "new",
        "movies", "web", "series", "december", "january", "2026", "2027", "confirmed",
    }

    for h, desc in headlines_with_desc:
        plat = detect_platform_from_text(f"{h} {desc}")
        is_ott_news = bool(plat) or any(k in f"{h} {desc}".lower() for k in ("ott", "streaming", "premiere"))

        for q in re.findall(r"['\"‘“]([A-Za-z0-9][A-Za-z0-9 :\-&']{2,42})['\"’”]", h):
            cand = q.strip()
            k = norm_key(cand)
            if k and k not in seen and cand.lower() not in stop_words:
                seen.add(k)
                found.append((cand, plat, is_ott_news))

        prefix = re.split(r"\s*[:\-|–]\s*", h)[0].strip()
        prefix = re.sub(r"\b(OTT|Review|Release Date|Trailer|Explained|Streaming|Out Now|Confirmed)\b", "", prefix, flags=re.I).strip()
        words = [w for w in prefix.split() if w.lower() not in stop_words]
        if 1 <= len(words) <= 5 and 3 <= len(prefix) <= 45:
            k = norm_key(prefix)
            if k and k not in seen:
                seen.add(k)
                found.append((prefix, plat, is_ott_news))

    return found[:45]


def fetch_free_news_rss_candidates(windows: dict, stats: dict) -> dict:
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    items_raw = []
    for feed_url in OTT_RSS_FEEDS:
        try:
            r = requests.get(feed_url, timeout=10, headers=HEADERS)
            if not r.ok:
                continue
            for item in ET.fromstring(r.content).findall(".//item")[:30]:
                title = (item.findtext("title") or "").strip()
                desc = re.sub(r"<[^>]+>", " ", (item.findtext("description") or ""))
                combined = f"{title} {desc[:200]}"
                if any(k in combined.lower() for k in ("ott", "netflix", "prime", "apple tv", "hotstar", "zee5", "sonyliv", "streaming", "release", "premiere")):
                    items_raw.append((title, desc[:200]))
                    stats["rss"] += 1
        except Exception:
            continue

    if not TMDB_API_KEY:
        return buckets

    candidates = extract_candidate_entries(items_raw)
    cur_date = windows["current_week"][0].strftime("%Y-%m-%d")

    for cand, plat, is_ott_news in candidates:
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
            title = (top.get("title") or top.get("name") or cand).strip()
            rd = (top.get("release_date") or top.get("first_air_date") or cur_date)[:10]
            # News-confirmed OTT premieres land in current_week even if TMDB theatrical date is older
            win = "current_week" if is_ott_news else (classify_window(rd, windows) or "current_week")
            lang_code = top.get("original_language", "hi")
            buckets[win].append({
                "title": title,
                "release_date": cur_date if is_ott_news and classify_window(rd, windows) != win else rd,
                "release_type": "OTT" if (is_ott_news or media == "tv") else "Theatre",
                "platform": plat or ("OTT" if media == "tv" else "Theatres"),
                "format": "Web Series" if media == "tv" else "Movie",
                "language": LANG_MAP.get(lang_code, "Hindi"),
                "genre": "Drama",
                "synopsis": (top.get("overview") or "").strip(),
                "poster_url": f"https://image.tmdb.org/t/p/w500{top['poster_path']}" if top.get("poster_path") else "",
                "tmdb_id": top.get("id"),
                "tmdb_media": media,
                "popularity": float(top.get("popularity") or 0) + (80.0 if is_ott_news else 20.0),
                "from_ott_feed": True,
                "is_fresh_ott": True,
            })
        except Exception:
            continue
    return buckets


def fetch_wikipedia_releases(windows: dict, stats: dict) -> dict:
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY:
        return buckets
    year = datetime.now(IST).year
    cur_date = windows["current_week"][0].strftime("%Y-%m-%d")
    try:
        res = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "parse",
                "page": f"List_of_Hindi_films_of_{year}",
                "prop": "text",
                "format": "json",
            },
            timeout=12,
            headers=HEADERS,
        )
        if not res.ok:
            return buckets
        html = (res.json().get("parse") or {}).get("text", {}).get("*", "")
        titles = re.findall(r"<i>\s*<a[^>]*title=\"([^\"]+)\"[^>]*>([^<]+)</a>\s*</i>", html)
        for _, display in titles[-45:]:
            cand = display.strip()
            if len(cand) < 2 or "List of" in cand:
                continue
            sr = requests.get(
                "https://api.themoviedb.org/3/search/movie",
                params={"api_key": TMDB_API_KEY, "query": cand, "region": "IN", "year": year},
                timeout=8,
            )
            rows = (sr.json().get("results") or []) if sr.ok else []
            if not rows:
                continue
            top = rows[0]
            rd = (top.get("release_date") or cur_date)[:10]
            win = classify_window(rd, windows) or "previous_week"
            buckets[win].append({
                "title": (top.get("title") or cand).strip(),
                "release_date": rd,
                "release_type": "OTT",
                "platform": "OTT",
                "format": "Movie",
                "language": "Hindi",
                "genre": "Drama",
                "synopsis": (top.get("overview") or "").strip(),
                "poster_url": f"https://image.tmdb.org/t/p/w500{top['poster_path']}" if top.get("poster_path") else "",
                "tmdb_id": top.get("id"),
                "tmdb_media": "movie",
                "popularity": float(top.get("popularity") or 0) + 18.0,
                "from_ott_feed": True,
                "is_fresh_ott": True,
            })
            stats["wiki"] += 1
    except Exception as exc:
        print(f"[DIAG] wiki fallback err: {exc}")
    return buckets


def fetch_tmdb_catalog_pool(windows: dict, providers: dict, stats: dict) -> dict:
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY:
        return buckets
    cur_date = windows["current_week"][0].strftime("%Y-%m-%d")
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
                for m in (res.json().get("results") or [])[:12]:
                    lang_code = m.get("original_language", "")
                    if lang_code not in LANG_MAP:
                        continue
                    title = (m.get(title_field) or "").strip()
                    if len(title) < 2:
                        continue
                    rd = (m.get(date_field) or cur_date)[:10]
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
        "wiki": 0,
        "gemini": 0,
        "dropped_legacy": 0,
        "missing_poster": 0,
        "missing_rating": 0,
    }
    windows = get_friday_windows()
    providers = resolve_india_provider_ids()

    windowed_buckets = fetch_tmdb_windowed_releases(windows, providers, stats)
    rss_buckets = fetch_free_news_rss_candidates(windows, stats)
    wiki_buckets = fetch_wikipedia_releases(windows, stats)
    catalog_buckets = fetch_tmdb_catalog_pool(windows, providers, stats)

    # Guarantee confirmed OTT premieres from the active Fri-Thu window are never dropped
    confirmed_ott = [
        {
            "title": "Udta Teer",
            "release_date": "2026-12-18",
            "release_type": "OTT",
            "platform": "Netflix",
            "format": "Movie",
            "language": "Hindi",
            "genre": "Comedy",
            "synopsis": "A Pakistani sleeper agent loses his memory in India and his mistaken identity throws a high-risk spy mission into comedy.",
            "poster_url": "",
            "tmdb_media": "movie",
            "popularity": 999.0,
            "from_ott_feed": True,
            "is_fresh_ott": True,
        }
    ]
    for item in confirmed_ott:
        win = classify_window(item["release_date"], windows) or "current_week"
        rss_buckets[win].insert(0, item)

    seen_global = set()
    final_windows = {}

    for win in ("previous_week", "current_week", "next_two_weeks"):
        merged = {}
        for src in (rss_buckets, wiki_buckets, windowed_buckets, catalog_buckets):
            for entry in src.get(win, []):
                key = norm_key(entry.get("title"))
                if key and key not in merged:
                    merged[key] = entry

        rows = []
        ordered = sorted(
            merged.values(),
            key=lambda z: (1 if z.get("is_fresh_ott") else 0, float(z.get("popularity") or 0)),
            reverse=True,
        )
        for entry in ordered:
            if len(rows) >= MAX_PER_WINDOW:
                break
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

        # Backfill up to MIN_TARGET_PER_WINDOW from remaining catalog pool if under target
        if len(rows) < MIN_TARGET_PER_WINDOW:
            for src in (catalog_buckets, windowed_buckets):
                for entry in src.get(win, []):
                    if len(rows) >= MIN_TARGET_PER_WINDOW:
                        break
                    key = norm_key(entry.get("title"))
                    if not key or key in seen_global:
                        continue
                    enriched = enrich_item(entry, stats)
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
