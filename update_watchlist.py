import os
import re
import json
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
import requests
from google import genai
from google.genai import types

# 1. Load API Keys from GitHub Secrets
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY")
OMDB_API_KEY = os.environ.get("OMDB_API_KEY")

if not TMDB_API_KEY:
    raise ValueError("Missing TMDB_API_KEY in GitHub Secrets.")

TARGET_MIN = 20
TARGET_MAX = 24

# 2. Exact IST Date Windows (Monday to Sunday)
IST = timezone(timedelta(hours=5, minutes=30))
now_ist = datetime.now(IST)
today = now_ist.date()

start_of_this_week = today - timedelta(days=today.weekday())
end_of_this_week = start_of_this_week + timedelta(days=6)

start_of_prev_week = start_of_this_week - timedelta(days=7)
end_of_prev_week = start_of_this_week - timedelta(days=1)

start_of_next_two = end_of_this_week + timedelta(days=1)
end_of_next_two = start_of_next_two + timedelta(days=13)

LANG_MAP = {
    "hi": "Hindi", "en": "English", "ta": "Tamil", "te": "Telugu",
    "ml": "Malayalam", "kn": "Kannada", "bn": "Bengali", "mr": "Marathi",
    "pa": "Punjabi", "gu": "Gujarati", "ko": "Korean", "ja": "Japanese",
}

GENRE_MAP = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy",
    80: "Crime", 99: "Documentary", 18: "Drama", 10751: "Family",
    14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music",
    9648: "Mystery", 10749: "Romance", 878: "Sci-Fi", 53: "Thriller",
    10752: "War", 10759: "Action", 10765: "Sci-Fi", 10768: "Drama",
}

NOISY_TV_GENRES = {10763, 10764, 10767}  # News, Reality, Talk

omdb_cache = {}
omdb_exhausted = False


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def valid_iso_date(date_str: str, fallback: str) -> str:
    s = str(date_str or "").strip()
    return s if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else fallback


def tmdb_get(endpoint: str, params: dict) -> dict:
    query = {"api_key": TMDB_API_KEY, **params}
    try:
        res = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=query, timeout=12)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"TMDB error ({endpoint}): {e}")
    return {}


def tmdb_discover_pages(endpoint: str, params: dict, max_pages: int = 2) -> list:
    rows = []
    for page in range(1, max_pages + 1):
        data = tmdb_get(endpoint, {**params, "page": page})
        page_rows = data.get("results", [])
        if not page_rows:
            break
        rows.extend(page_rows)
        if page >= int(data.get("total_pages", 1)):
            break
    return rows


def get_india_ott_provider(media_type: str, tmdb_id: int) -> str:
    if not tmdb_id:
        return ""
    data = tmdb_get(f"{media_type}/{tmdb_id}/watch/providers", {})
    in_data = data.get("results", {}).get("IN", {})
    for bucket in ("flatrate", "free", "ads", "rent"):
        providers = in_data.get(bucket, [])
        if providers:
            name = providers[0].get("provider_name", "")
            if "Hotstar" in name or "Jio" in name:
                return "JioHotstar"
            if "Amazon" in name or "Prime" in name:
                return "Prime Video"
            return name
    return ""


def interleave_buckets(buckets: list[list]) -> list:
    """Round-robin merge so movies don't crowd out web series."""
    merged = []
    seen = set()
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for bucket in buckets:
            if i >= len(bucket):
                continue
            item = bucket[i]
            key = f"{item['format'].lower()}:{norm_key(item['title'])}"
            if not norm_key(item["title"]) or key in seen:
                continue
            seen.add(key)
            merged.append(item)
    return merged


def fetch_tmdb_window(start_date, end_date) -> list:
    """Collect balanced Theatre, OTT movie, and Web Series candidates for India."""
    s_str = start_date.isoformat()
    e_str = end_date.isoformat()

    theatrical_bucket = []
    for m in tmdb_discover_pages(
        "discover/movie",
        {
            "region": "IN",
            "release_date.gte": s_str,
            "release_date.lte": e_str,
            "with_release_type": "2|3",
            "sort_by": "popularity.desc",
            "include_adult": "false",
        },
        max_pages=2,
    ):
        title = (m.get("title") or "").strip()
        if not title:
            continue
        theatrical_bucket.append({
            "tmdb_id": m.get("id"),
            "media_type": "movie",
            "title": title,
            "format": "Movie",
            "release_type": "Theatre",
            "platform": "In Theatres",
            "release_date": valid_iso_date(m.get("release_date"), s_str),
            "language": LANG_MAP.get(m.get("original_language", ""), "Hindi"),
            "genre": GENRE_MAP.get((m.get("genre_ids") or [18])[0], "Drama"),
            "synopsis": (m.get("overview") or "")[:140].strip(),
            "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
        })
        if len(theatrical_bucket) >= 12:
            break

    digital_bucket = []
    seen_movies = {norm_key(x["title"]) for x in theatrical_bucket}
    for m in tmdb_discover_pages(
        "discover/movie",
        {
            "region": "IN",
            "release_date.gte": s_str,
            "release_date.lte": e_str,
            "with_release_type": "4",
            "sort_by": "popularity.desc",
            "include_adult": "false",
        },
        max_pages=2,
    ):
        title = (m.get("title") or "").strip()
        nk = norm_key(title)
        if not title or nk in seen_movies:
            continue
        seen_movies.add(nk)
        digital_bucket.append({
            "tmdb_id": m.get("id"),
            "media_type": "movie",
            "title": title,
            "format": "Movie",
            "release_type": "OTT",
            "platform": "OTT Release",
            "release_date": valid_iso_date(m.get("release_date"), s_str),
            "language": LANG_MAP.get(m.get("original_language", ""), "Hindi"),
            "genre": GENRE_MAP.get((m.get("genre_ids") or [18])[0], "Drama"),
            "synopsis": (m.get("overview") or "")[:140].strip(),
            "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
        })
        if len(digital_bucket) >= 12:
            break

    def collect_tv(extra_params: dict, limit: int, seen_tv: set) -> list:
        out = []
        for t in tmdb_discover_pages(
            "discover/tv",
            {
                "air_date.gte": s_str,
                "air_date.lte": e_str,
                "watch_region": "IN",
                "sort_by": "popularity.desc",
                "include_adult": "false",
                **extra_params,
            },
            max_pages=2,
        ):
            gids = set(t.get("genre_ids") or [])
            if gids & NOISY_TV_GENRES:
                continue
            title = (t.get("name") or "").strip()
            nk = norm_key(title)
            if not title or nk in seen_tv:
                continue
            seen_tv.add(nk)
            clean_genres = [g for g in (t.get("genre_ids") or []) if g in GENRE_MAP]
            out.append({
                "tmdb_id": t.get("id"),
                "media_type": "tv",
                "title": title,
                "format": "Web Series",
                "release_type": "OTT",
                "platform": "OTT Release",
                "release_date": s_str,
                "language": LANG_MAP.get(t.get("original_language", ""), "Hindi"),
                "genre": GENRE_MAP.get(clean_genres[0], "Drama") if clean_genres else "Drama",
                "synopsis": (t.get("overview") or "")[:140].strip(),
                "poster_url": f"https://image.tmdb.org/t/p/w500{t['poster_path']}" if t.get("poster_path") else "",
            })
            if len(out) >= limit:
                break
        return out

    seen_tv = set()
    indian_tv = collect_tv({"with_original_language": "hi|ta|te|ml|kn|bn|mr|pa"}, 10, seen_tv)
    global_tv = collect_tv({}, 8, seen_tv)

    return interleave_buckets([theatrical_bucket, digital_bucket, indian_tv, global_tv])[:30]


def fetch_rss_news() -> list[str]:
    queries = [
        f"OTT releases this week India Netflix Prime JioHotstar ZEE5 {today.strftime('%B %Y')}",
        f"new web series released India last week this week {today.strftime('%B %Y')}",
        f"new movies releasing in theatres India this week next week {today.strftime('%B %Y')}",
        "site:sacnilk.com OR site:91mobiles.com OR site:ottplay.com OTT releases this week",
    ]
    snippets = []
    seen = set()
    for q in queries:
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            res = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if res.status_code == 200:
                root = ET.fromstring(res.text)
                for item in root.findall(".//item")[:10]:
                    title_el = item.find("title")
                    pub_el = item.find("pubDate")
                    if title_el is not None and title_el.text:
                        t = title_el.text.strip()
                        if t not in seen:
                            seen.add(t)
                            pub = pub_el.text[:16] if (pub_el is not None and pub_el.text) else ""
                            snippets.append(f"[{pub}] {t}")
        except Exception as e:
            print(f"RSS fetch warning: {e}")
    return snippets[:35]


def extract_json(text: str) -> dict:
    text = text.strip()
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        text = match.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1:
            text = text[start : end + 1]
    return json.loads(text)


def curate_window_with_gemini(
    client,
    window_name: str,
    start_date,
    end_date,
    candidates: list,
    headlines: list[str],
) -> list:
    """Annotate TMDB candidates and add headline misses without shrinking the list."""
    if not client:
        return candidates[:TARGET_MAX]

    indexed = [
        {
            "id": f"c{i}",
            "title": x["title"],
            "format": x["format"],
            "release_type": x["release_type"],
            "platform": x["platform"],
            "release_date": x["release_date"],
            "language": x["language"],
        }
        for i, x in enumerate(candidates)
    ]

    prompt = f"""
Window: "{window_name}" ({start_date.isoformat()} to {end_date.isoformat()}), India (today {today.isoformat()} IST).

CANDIDATES:
{json.dumps(indexed, ensure_ascii=False)}

INDIA ENTERTAINMENT HEADLINES:
{json.dumps(headlines, ensure_ascii=False)}

Return JSON with two keys:
1. "updates": array of objects for candidates you want to refine:
   {{"id": "c0", "platform": "Netflix / Prime Video / JioHotstar / ZEE5 / SonyLIV / Apple TV+ / In Theatres", "synopsis": "1-sentence hook <= 110 chars", "drop": false}}
   Set "drop": true ONLY for obscure, non-India, or junk entries.
2. "additions": up to 8 major Indian movies/web series (including returning seasons like "Panchayat Season 5") from the headlines that belong in "{window_name}" and are missing from CANDIDATES:
   {{"title": "...", "format": "Movie" or "Web Series", "release_type": "OTT" or "Theatre", "platform": "...", "release_date": "YYYY-MM-DD", "language": "...", "genre": "...", "synopsis": "<= 110 chars"}}

Do NOT repeat candidates inside "additions". Return valid JSON only.
"""

    updates_by_id = {}
    additions = []

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        parsed = extract_json(response.text)

        raw_updates = parsed.get("updates", [])
        if isinstance(raw_updates, dict):
            updates_by_id = raw_updates
        elif isinstance(raw_updates, list):
            for u in raw_updates:
                if isinstance(u, dict) and u.get("id"):
                    updates_by_id[str(u["id"])] = u

        raw_additions = parsed.get("additions", [])
        if isinstance(raw_additions, list):
            additions = [a for a in raw_additions if isinstance(a, dict) and a.get("title")]

        print(f"Gemini annotated {window_name}: {len(updates_by_id)} updates, {len(additions)} additions")
    except Exception as e:
        print(f"Gemini fallback on {window_name} ({e}). Keeping TMDB items.")

    kept = []
    dropped_backup = []
    fallback_date = start_date.isoformat()

    for i, orig in enumerate(candidates):
        item = dict(orig)
        upd = updates_by_id.get(f"c{i}")
        is_dropped = False
        if isinstance(upd, dict):
            if upd.get("platform"):
                item["platform"] = str(upd["platform"]).strip()
            if upd.get("synopsis"):
                item["synopsis"] = str(upd["synopsis"]).strip()[:140]
            is_dropped = bool(upd.get("drop"))

        if is_dropped:
            dropped_backup.append(item)
        else:
            kept.append(item)

    clean_additions = []
    for a in additions[:8]:
        title = str(a.get("title", "")).strip()
        if not title:
            continue
        clean_additions.append({
            "tmdb_id": None,
            "media_type": "tv" if "series" in str(a.get("format", "")).lower() else "movie",
            "title": title,
            "format": "Web Series" if "series" in str(a.get("format", "")).lower() else "Movie",
            "release_type": "Theatre" if "theatre" in str(a.get("release_type", "")).lower() else "OTT",
            "platform": str(a.get("platform") or "OTT Release").strip(),
            "release_date": valid_iso_date(a.get("release_date"), fallback_date),
            "language": str(a.get("language") or "Hindi").strip(),
            "genre": str(a.get("genre") or "Drama").strip(),
            "synopsis": str(a.get("synopsis") or "").strip()[:140],
            "poster_url": "",
        })

    # Prioritize headline additions, then kept TMDB items, then backfill to TARGET_MIN
    combined = []
    seen = set()

    for pool in (clean_additions, kept, dropped_backup):
        for item in pool:
            if pool is dropped_backup and len(combined) >= TARGET_MIN:
                break
            nk = norm_key(item["title"])
            if not nk or nk in seen:
                continue
            seen.add(nk)
            combined.append(item)
            if len(combined) >= TARGET_MAX:
                return combined

    return combined


def clean_title_for_lookup(title: str) -> str:
    cleaned = re.sub(r"\b(season|series)\s*\d+\b", "", title, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bS\d+\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[:\-–]\s*$", "", cleaned).strip()
    return cleaned or title


def format_votes(votes_str: str) -> str:
    if not votes_str or votes_str == "N/A":
        return ""
    try:
        n = int(votes_str.replace(",", "").strip())
        if n >= 1_000_000:
            return f"{n / 1_000_000:.1f}M"
        if n >= 1_000:
            return f"{n / 1_000:.1f}K" if n < 100_000 else f"{n // 1_000}K"
        return str(n)
    except Exception:
        return ""


def lookup_tmdb_poster(title: str, fmt: str, year: str) -> str:
    base_title = clean_title_for_lookup(title)
    media_type = "tv" if "series" in fmt.lower() else "movie"
    params = {"query": base_title, "region": "IN"}
    if year and year.isdigit() and base_title.lower() == title.lower():
        params["year" if media_type == "movie" else "first_air_date_year"] = year

    results = tmdb_get(f"search/{media_type}", params).get("results", [])
    if not results:
        results = tmdb_get("search/multi", {"query": base_title}).get("results", [])

    for item in results:
        if item.get("poster_path"):
            return f"https://image.tmdb.org/t/p/w500{item['poster_path']}"
    return ""


def fetch_omdb_imdb(title: str, fmt: str, year: str) -> tuple[str, str, str]:
    global omdb_exhausted
    if not OMDB_API_KEY or omdb_exhausted:
        return "", "", ""

    base_title = clean_title_for_lookup(title)
    is_returning = base_title.lower() != title.lower()
    omdb_type = "series" if "series" in fmt.lower() else "movie"
    year_key = year if (year and year.isdigit() and not is_returning) else ""
    cache_key = (base_title.lower(), omdb_type, year_key)

    if cache_key in omdb_cache:
        return omdb_cache[cache_key]

    def query_omdb(params: dict) -> dict:
        global omdb_exhausted
        res = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
        if res.status_code != 200:
            return {}
        data = res.json()
        if "limit" in str(data.get("Error", "")).lower():
            omdb_exhausted = True
            print("OMDb daily limit reached; skipping remaining IMDb lookups.")
            return {}
        return data

    result = ("", "", "")
    try:
        params = {"apikey": OMDB_API_KEY, "t": base_title, "type": omdb_type}
        if year_key:
            params["y"] = year_key
        data = query_omdb(params)

        if not omdb_exhausted and data.get("Response") != "True":
            data = query_omdb({"apikey": OMDB_API_KEY, "t": base_title})

        if data.get("Response") == "True":
            rating = data.get("imdbRating", "")
            votes = format_votes(data.get("imdbVotes", ""))
            imdb_id = data.get("imdbID", "")
            clean_rating = rating if rating and rating != "N/A" else ""
            imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""
            result = (clean_rating, votes, imdb_url)
    except Exception as e:
        print(f"OMDb lookup warning for {title}: {e}")

    omdb_cache[cache_key] = result
    return result


def enrich_window(items: list, poster_cache: dict, sort_by_imdb: bool = False) -> list:
    enriched = []
    seen = set()

    for item in items[:TARGET_MAX]:
        title = str(item.get("title", "")).strip()
        nk = norm_key(title)
        if not title or nk in seen:
            continue
        seen.add(nk)

        release_date = str(item.get("release_date", "")).strip()
        year = release_date[:4] if len(release_date) >= 4 else str(today.year)
        fmt = str(item.get("format", "Movie")).strip()
        rel_type = str(item.get("release_type", "OTT")).strip()
        platform = str(item.get("platform", "TBA")).strip()

        if rel_type.lower() == "ott" and platform in ("", "OTT Release", "TBA"):
            mtype = item.get("media_type") or ("tv" if "series" in fmt.lower() else "movie")
            detected = get_india_ott_provider(mtype, item.get("tmdb_id"))
            if detected:
                platform = detected

        base_key = norm_key(clean_title_for_lookup(title))
        poster_url = (
            poster_cache.get(nk)
            or poster_cache.get(base_key)
            or item.get("poster_url")
            or lookup_tmdb_poster(title, fmt, year)
        )
        imdb_rating, imdb_votes, imdb_url = fetch_omdb_imdb(title, fmt, year)

        enriched.append({
            "title": title,
            "format": fmt,
            "release_type": rel_type,
            "platform": platform,
            "release_date": release_date,
            "language": str(item.get("language", "Hindi")).strip(),
            "genre": str(item.get("genre", "Drama")).strip(),
            "synopsis": str(item.get("synopsis", "")).strip(),
            "poster_url": poster_url,
            "imdb_rating": imdb_rating,
            "imdb_votes": imdb_votes,
            "imdb_url": imdb_url,
        })
        time.sleep(0.1)

    if sort_by_imdb:
        enriched.sort(
            key=lambda x: (
                float(x["imdb_rating"]) if x["imdb_rating"] else -1.0,
                x["release_date"] or "",
            ),
            reverse=True,
        )
    else:
        enriched.sort(key=lambda x: x["release_date"] or "9999-99-99")

    return enriched


def main():
    print(f"Starting widened India Watchlist Radar sync for {today.isoformat()} IST...")

    windows_meta = [
        ("previous_week", start_of_prev_week, end_of_prev_week, True),
        ("current_week", start_of_this_week, end_of_this_week, True),
        ("next_two_weeks", start_of_next_two, end_of_next_two, False),
    ]

    tmdb_windows = {
        name: fetch_tmdb_window(s, e) for name, s, e, _ in windows_meta
    }

    poster_cache = {}
    for items in tmdb_windows.values():
        for x in items:
            if x.get("poster_url"):
                poster_cache[norm_key(x["title"])] = x["poster_url"]

    headlines = fetch_rss_news()
    client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

    final_windows = {}
    for name, s, e, sort_imdb in windows_meta:
        merged = curate_window_with_gemini(
            client, name, s, e, tmdb_windows[name], headlines
        )
        final_windows[name] = enrich_window(merged, poster_cache, sort_by_imdb=sort_imdb)
        print(f"{name}: {len(final_windows[name])} items")

    output = {
        "updated_at_ist": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {
            "previous_week": f"{start_of_prev_week.strftime('%d %b')} – {end_of_prev_week.strftime('%d %b')}",
            "current_week": f"{start_of_this_week.strftime('%d %b')} – {end_of_this_week.strftime('%d %b')}",
            "next_two_weeks": f"{start_of_next_two.strftime('%d %b')} – {end_of_next_two.strftime('%d %b')}",
        },
        "windows": final_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print("Successfully generated widened releases.json!")


if __name__ == "__main__":
    main()
