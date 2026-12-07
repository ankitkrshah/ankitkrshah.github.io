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

# 2. Calculate Exact IST Date Windows (Monday to Sunday)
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


def tmdb_get(endpoint: str, params: dict) -> dict:
    query = {"api_key": TMDB_API_KEY, **params}
    try:
        res = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=query, timeout=12)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"TMDB error ({endpoint}): {e}")
    return {}


def get_india_ott_provider(media_type: str, tmdb_id: int) -> str:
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


def fetch_tmdb_window(start_date, end_date) -> list:
    """Fetch Indian Theatre movies, OTT movies, and Web Series (including returning seasons)."""
    s_str = start_date.isoformat()
    e_str = end_date.isoformat()
    collected = {}

    # 1) Theatrical Movies in India
    theatrical = tmdb_get("discover/movie", {
        "region": "IN",
        "release_date.gte": s_str,
        "release_date.lte": e_str,
        "with_release_type": "2|3",
        "sort_by": "popularity.desc",
        "include_adult": "false",
    }).get("results", [])

    for m in theatrical[:12]:
        title = (m.get("title") or "").strip()
        if not title:
            continue
        key = f"movie:{title.lower()}"
        collected[key] = {
            "title": title,
            "format": "Movie",
            "release_type": "Theatre",
            "platform": "In Theatres",
            "release_date": m.get("release_date") or s_str,
            "language": LANG_MAP.get(m.get("original_language", ""), "Hindi"),
            "genre": GENRE_MAP.get((m.get("genre_ids") or [18])[0], "Drama"),
            "synopsis": (m.get("overview") or "")[:140].strip(),
            "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
        }

    # 2) Digital / OTT Movies in India
    digital = tmdb_get("discover/movie", {
        "region": "IN",
        "release_date.gte": s_str,
        "release_date.lte": e_str,
        "with_release_type": "4",
        "sort_by": "popularity.desc",
        "include_adult": "false",
    }).get("results", [])

    for m in digital[:10]:
        title = (m.get("title") or "").strip()
        if not title:
            continue
        key = f"movie:{title.lower()}"
        if key in collected:
            continue
        provider = get_india_ott_provider("movie", m.get("id")) or "OTT Release"
        collected[key] = {
            "title": title,
            "format": "Movie",
            "release_type": "OTT",
            "platform": provider,
            "release_date": m.get("release_date") or s_str,
            "language": LANG_MAP.get(m.get("original_language", ""), "Hindi"),
            "genre": GENRE_MAP.get((m.get("genre_ids") or [18])[0], "Drama"),
            "synopsis": (m.get("overview") or "")[:140].strip(),
            "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
        }

    # 3) Web Series airing in India (uses air_date to catch RETURNING SEASONS like Panchayat S5)
    tv_queries = [
        {"air_date.gte": s_str, "air_date.lte": e_str, "watch_region": "IN", "with_original_language": "hi|ta|te|ml|kn|bn", "sort_by": "popularity.desc"},
        {"air_date.gte": s_str, "air_date.lte": e_str, "watch_region": "IN", "sort_by": "popularity.desc"},
    ]
    for q in tv_queries:
        tv_shows = tmdb_get("discover/tv", {**q, "include_adult": "false"}).get("results", [])
        for t in tv_shows[:10]:
            title = (t.get("name") or "").strip()
            if not title:
                continue
            key = f"tv:{title.lower()}"
            if key in collected:
                continue
            provider = get_india_ott_provider("tv", t.get("id")) or "OTT Release"
            collected[key] = {
                "title": title,
                "format": "Web Series",
                "release_type": "OTT",
                "platform": provider,
                "release_date": s_str,
                "language": LANG_MAP.get(t.get("original_language", ""), "Hindi"),
                "genre": GENRE_MAP.get((t.get("genre_ids") or [18])[0], "Drama"),
                "synopsis": (t.get("overview") or "")[:140].strip(),
                "poster_url": f"https://image.tmdb.org/t/p/w500{t['poster_path']}" if t.get("poster_path") else "",
            }

    return list(collected.values())


def fetch_rss_news() -> list[str]:
    """Fetch detailed Indian OTT & Theatre release headlines from Google News RSS."""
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


def curate_with_gemini(tmdb_windows: dict, headlines: list[str]) -> dict:
    """Use Gemini 3.5 Flash-Lite to merge TMDB + Indian entertainment news so major releases are never missed."""
    if not GEMINI_API_KEY:
        return tmdb_windows

    client = genai.Client(api_key=GEMINI_API_KEY)

    compact_input = {
        w: [
            {
                "title": x["title"],
                "format": x["format"],
                "release_type": x["release_type"],
                "platform": x["platform"],
                "release_date": x["release_date"],
                "language": x["language"],
                "genre": x["genre"],
                "synopsis": x["synopsis"],
            }
            for x in items[:20]
        ]
        for w, items in tmdb_windows.items()
    }

    prompt = f"""
You are curating a COMPLETE Indian Movies & Web Series Watchlist Radar for today ({today.isoformat()} IST).

Date Windows:
- "previous_week": {start_of_prev_week.isoformat()} to {end_of_prev_week.isoformat()}
- "current_week": {start_of_this_week.isoformat()} to {end_of_this_week.isoformat()}
- "next_two_weeks": {start_of_next_two.isoformat()} to {end_of_next_two.isoformat()}

TMDB INDIA DATA:
{json.dumps(compact_input, ensure_ascii=False)}

LIVE INDIAN ENTERTAINMENT NEWS HEADLINES (Sacnilk, 91mobiles, OTTplay, Mashable, etc.):
{json.dumps(headlines, ensure_ascii=False)}

CRITICAL INSTRUCTIONS:
1. DO NOT rely only on TMDB! Carefully read the LIVE NEWS HEADLINES above and ADD every prominent Indian movie and web series (including returning seasons like "Panchayat Season 5", major Bollywood/South Indian OTT premieres, and big theatrical releases) into the correct date window even if it was missing from TMDB.
2. Aim for 12 to 18 prominent titles per window (a balanced mix of Hindi, Tamil, Telugu, Malayalam, Bengali, and major English OTT/Theatre releases in India). Skip obscure/adult titles.
3. For returning seasons, include the season in the title (e.g., "Panchayat Season 5").
4. Use exact Indian OTT platform names: Netflix, Prime Video, JioHotstar, ZEE5, SonyLIV, Apple TV+, hoichoi, Lionsgate Play, or "In Theatres".
5. Write a crisp 1-sentence "synopsis" (max 115 characters) for every title.

Return ONLY valid JSON with keys "previous_week", "current_week", "next_two_weeks", where each item has:
"title", "format" ("Movie" or "Web Series"), "release_type" ("OTT" or "Theatre"), "platform", "release_date" ("YYYY-MM-DD"), "language", "genre", "synopsis".
"""

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
            ),
        )
        curated = extract_json(response.text)
        if all(k in curated for k in ("previous_week", "current_week", "next_two_weeks")):
            print("Gemini 3.5 Flash-Lite curation succeeded!")
            return curated
    except Exception as e:
        print(f"Gemini curation fallback triggered ({e}). Using TMDB data directly.")

    return tmdb_windows


def clean_title_for_lookup(title: str) -> str:
    """Strip 'Season X', 'S5', etc. so TMDB and OMDb find the base show's poster & IMDb rating."""
    cleaned = re.sub(r"\b(season|series)\s*\d+\b", "", title, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bS\d+\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[:\-–]\s*$", "", cleaned).strip()
    return cleaned or title


def format_votes(votes_str: str) -> str:
    """Format '98,421' -> '98.4K' or '1,240,000' -> '1.2M'."""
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
    if year and year.isdigit() and base_title == title:
        params["year" if media_type == "movie" else "first_air_date_year"] = year

    results = tmdb_get(f"search/{media_type}", params).get("results", [])
    if not results:
        results = tmdb_get("search/multi", {"query": base_title}).get("results", [])

    for item in results:
        if item.get("poster_path"):
            return f"https://image.tmdb.org/t/p/w500{item['poster_path']}"
    return ""


def fetch_omdb_imdb(title: str, fmt: str, year: str) -> tuple[str, str, str]:
    """Fetch verified IMDb rating, formatted user vote count, and IMDb URL from OMDb."""
    if not OMDB_API_KEY:
        return "", "", ""
    base_title = clean_title_for_lookup(title)
    is_returning = base_title.lower() != title.lower()
    omdb_type = "series" if "series" in fmt.lower() else "movie"

    try:
        params = {"apikey": OMDB_API_KEY, "t": base_title, "type": omdb_type}
        if year and year.isdigit() and not is_returning:
            params["y"] = year

        res = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
        data = res.json()

        # Retry without year/type if missed
        if data.get("Response") != "True":
            res = requests.get("https://www.omdbapi.com/", params={"apikey": OMDB_API_KEY, "t": base_title}, timeout=10)
            data = res.json()

        if data.get("Response") == "True":
            rating = data.get("imdbRating", "")
            votes = format_votes(data.get("imdbVotes", ""))
            imdb_id = data.get("imdbID", "")
            clean_rating = rating if rating and rating != "N/A" else ""
            imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""
            return clean_rating, votes, imdb_url
    except Exception as e:
        print(f"OMDb lookup warning for {title}: {e}")
    return "", "", ""


def enrich_window(items: list, poster_cache: dict, sort_by_imdb: bool = False) -> list:
    """Attach posters, IMDb ratings + user counts, and apply sorting."""
    enriched = []
    seen = set()

    for item in items[:18]:
        title = str(item.get("title", "")).strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())

        release_date = str(item.get("release_date", "")).strip()
        year = release_date[:4] if len(release_date) >= 4 else str(today.year)
        fmt = str(item.get("format", "Movie")).strip()

        base_key = clean_title_for_lookup(title).lower()
        poster_url = (
            poster_cache.get(title.lower())
            or poster_cache.get(base_key)
            or item.get("poster_url")
            or lookup_tmdb_poster(title, fmt, year)
        )
        imdb_rating, imdb_votes, imdb_url = fetch_omdb_imdb(title, fmt, year)

        enriched.append({
            "title": title,
            "format": fmt,
            "release_type": str(item.get("release_type", "OTT")).strip(),
            "platform": str(item.get("platform", "TBA")).strip(),
            "release_date": release_date,
            "language": str(item.get("language", "Hindi")).strip(),
            "genre": str(item.get("genre", "Drama")).strip(),
            "synopsis": str(item.get("synopsis", "")).strip(),
            "poster_url": poster_url,
            "imdb_rating": imdb_rating,
            "imdb_votes": imdb_votes,
            "imdb_url": imdb_url,
        })
        time.sleep(0.15)

    # Sort previous_week & current_week by IMDb rating (highest first), unrated at bottom
    if sort_by_imdb:
        enriched.sort(
            key=lambda x: (
                float(x["imdb_rating"]) if x["imdb_rating"] else -1.0,
                x["release_date"] or "",
            ),
            reverse=True,
        )
    else:
        # Next 2 weeks: chronological (soonest first)
        enriched.sort(key=lambda x: x["release_date"] or "9999-99-99")

    return enriched


def main():
    print(f"Starting complete India Watchlist Radar sync for {today.isoformat()} IST...")

    tmdb_windows = {
        "previous_week": fetch_tmdb_window(start_of_prev_week, end_of_prev_week),
        "current_week": fetch_tmdb_window(start_of_this_week, end_of_this_week),
        "next_two_weeks": fetch_tmdb_window(start_of_next_two, end_of_next_two),
    }

    poster_cache = {}
    for items in tmdb_windows.values():
        for x in items:
            if x.get("poster_url"):
                poster_cache[x["title"].lower()] = x["poster_url"]

    headlines = fetch_rss_news()
    curated_windows = curate_with_gemini(tmdb_windows, headlines)

    output = {
        "updated_at_ist": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {
            "previous_week": f"{start_of_prev_week.strftime('%d %b')} – {end_of_prev_week.strftime('%d %b')}",
            "current_week": f"{start_of_this_week.strftime('%d %b')} – {end_of_this_week.strftime('%d %b')}",
            "next_two_weeks": f"{start_of_next_two.strftime('%d %b')} – {end_of_next_two.strftime('%d %b')}",
        },
        "windows": {
            "previous_week": enrich_window(curated_windows.get("previous_week", []), poster_cache, sort_by_imdb=True),
            "current_week": enrich_window(curated_windows.get("current_week", []), poster_cache, sort_by_imdb=True),
            "next_two_weeks": enrich_window(curated_windows.get("next_two_weeks", []), poster_cache, sort_by_imdb=False),
        },
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print("Successfully generated complete releases.json!")


if __name__ == "__main__":
    main()
