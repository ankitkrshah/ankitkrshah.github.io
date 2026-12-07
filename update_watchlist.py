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
    """Safe GET wrapper for TMDB v3 API."""
    query = {"api_key": TMDB_API_KEY, **params}
    try:
        res = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=query, timeout=12)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"TMDB error ({endpoint}): {e}")
    return {}


def get_india_ott_provider(media_type: str, tmdb_id: int) -> str:
    """Check Indian OTT streaming provider on TMDB."""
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
    """Fetch Indian Theatre movies, OTT movies, and Web Series for a date window."""
    s_str = start_date.isoformat()
    e_str = end_date.isoformat()
    collected = {}

    # 1) Theatrical Movies in India (type 2|3)
    theatrical = tmdb_get("discover/movie", {
        "region": "IN",
        "release_date.gte": s_str,
        "release_date.lte": e_str,
        "with_release_type": "2|3",
        "sort_by": "popularity.desc",
        "include_adult": "false",
    }).get("results", [])

    for m in theatrical[:10]:
        title = (m.get("title") or "").strip()
        if not title:
            continue
        key = f"movie:{title.lower()}"
        collected[key] = {
            "tmdb_id": m.get("id"),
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

    # 2) Digital / OTT Movies in India (type 4)
    digital = tmdb_get("discover/movie", {
        "region": "IN",
        "release_date.gte": s_str,
        "release_date.lte": e_str,
        "with_release_type": "4",
        "sort_by": "popularity.desc",
        "include_adult": "false",
    }).get("results", [])

    for m in digital[:8]:
        title = (m.get("title") or "").strip()
        if not title:
            continue
        key = f"movie:{title.lower()}"
        if key in collected:
            continue
        provider = get_india_ott_provider("movie", m.get("id")) or "OTT Release"
        collected[key] = {
            "tmdb_id": m.get("id"),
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

    # 3) Indian & Major Global Web Series airing in India
    tv_shows = tmdb_get("discover/tv", {
        "first_air_date.gte": s_str,
        "first_air_date.lte": e_str,
        "watch_region": "IN",
        "sort_by": "popularity.desc",
        "include_adult": "false",
    }).get("results", [])

    for t in tv_shows[:8]:
        title = (t.get("name") or "").strip()
        if not title:
            continue
        key = f"tv:{title.lower()}"
        provider = get_india_ott_provider("tv", t.get("id")) or "OTT Release"
        collected[key] = {
            "tmdb_id": t.get("id"),
            "title": title,
            "format": "Web Series",
            "release_type": "OTT",
            "platform": provider,
            "release_date": t.get("first_air_date") or s_str,
            "language": LANG_MAP.get(t.get("original_language", ""), "Hindi"),
            "genre": GENRE_MAP.get((t.get("genre_ids") or [18])[0], "Drama"),
            "synopsis": (t.get("overview") or "")[:140].strip(),
            "poster_url": f"https://image.tmdb.org/t/p/w500{t['poster_path']}" if t.get("poster_path") else "",
        }

    return list(collected.values())


def fetch_rss_headlines() -> list[str]:
    """Fetch live Indian OTT & Theatre release headlines from Google News RSS (free)."""
    queries = [
        "OTT releases this week India Netflix Prime JioHotstar ZEE5",
        "new movies releasing this week in India theatres OTT 91mobiles OR OTTplay",
        "upcoming Indian web series movies next week OTT",
    ]
    headlines = []
    for q in queries:
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            res = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if res.status_code == 200:
                root = ET.fromstring(res.text)
                for item in root.findall(".//item")[:8]:
                    title_el = item.find("title")
                    if title_el is not None and title_el.text:
                        headlines.append(title_el.text.strip())
        except Exception as e:
            print(f"RSS fetch warning: {e}")
    return headlines[:20]


def extract_json(text: str) -> dict:
    """Safely extract JSON object from Gemini output."""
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
    """Use Gemini 3.5 Flash-Lite (Free Tier) to curate, polish synopses, and refine platforms."""
    if not GEMINI_API_KEY:
        return tmdb_windows

    client = genai.Client(api_key=GEMINI_API_KEY)

    # Keep input compact for fast, reliable JSON output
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
            for x in items[:16]
        ]
        for w, items in tmdb_windows.items()
    }

    prompt = f"""
You are curating an Indian Movies & Web Series Watchlist Radar for today ({today.isoformat()} IST).

Below is live release data fetched from TMDB India across 3 windows:
- previous_week ({start_of_prev_week.isoformat()} to {end_of_prev_week.isoformat()})
- current_week ({start_of_this_week.isoformat()} to {end_of_this_week.isoformat()})
- next_two_weeks ({start_of_next_two.isoformat()} to {end_of_next_two.isoformat()})

TMDB DATA:
{json.dumps(compact_input, ensure_ascii=False)}

RECENT INDIAN ENTERTAINMENT HEADLINES (for OTT platform context):
{json.dumps(headlines, ensure_ascii=False)}

Instructions:
1. For each window, select the best 8 to 12 most notable titles for an Indian audience (mix of Hindi, regional Indian, and major English OTT/Theatre releases; skip obscure or adult titles).
2. Keep exact official titles and release_date (YYYY-MM-DD).
3. If platform says "OTT Release" and you know the exact Indian OTT platform from the headlines or standard knowledge (Netflix, Prime Video, JioHotstar, ZEE5, SonyLIV, Apple TV+), update it.
4. Rewrite "synopsis" into a crisp, engaging 1-sentence hook (max 115 characters).

Return ONLY a valid JSON object with keys "previous_week", "current_week", "next_two_weeks", where each item has:
"title", "format", "release_type", "platform", "release_date", "language", "genre", "synopsis".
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


def lookup_tmdb_poster(title: str, fmt: str, year: str) -> str:
    """Fallback poster lookup if a title wasn't matched from the initial TMDB cache."""
    media_type = "tv" if "series" in fmt.lower() else "movie"
    params = {"query": title, "region": "IN"}
    if year and year.isdigit():
        params["year" if media_type == "movie" else "first_air_date_year"] = year

    results = tmdb_get(f"search/{media_type}", params).get("results", [])
    if not results:
        results = tmdb_get("search/multi", {"query": title}).get("results", [])

    for item in results:
        if item.get("poster_path"):
            return f"https://image.tmdb.org/t/p/w500{item['poster_path']}"
    return ""


def fetch_omdb_imdb(title: str, year: str) -> tuple[str, str]:
    """Fetch verified IMDb rating and URL from OMDb."""
    if not OMDB_API_KEY:
        return "", ""
    try:
        params = {"apikey": OMDB_API_KEY, "t": title}
        if year and year.isdigit():
            params["y"] = year
        res = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
        data = res.json()
        if data.get("Response") != "True" and "y" in params:
            params.pop("y")
            res = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
            data = res.json()
        if data.get("Response") == "True":
            rating = data.get("imdbRating", "")
            imdb_id = data.get("imdbID", "")
            clean_rating = rating if rating and rating != "N/A" else ""
            imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""
            return clean_rating, imdb_url
    except Exception as e:
        print(f"OMDb lookup warning for {title}: {e}")
    return "", ""


def enrich_window(items: list, poster_cache: dict) -> list:
    """Attach posters and verified IMDb ratings to each item."""
    enriched = []
    seen = set()

    for item in items[:12]:
        title = str(item.get("title", "")).strip()
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())

        release_date = str(item.get("release_date", "")).strip()
        year = release_date[:4] if len(release_date) >= 4 else str(today.year)
        fmt = str(item.get("format", "Movie")).strip()

        poster_url = poster_cache.get(title.lower()) or item.get("poster_url") or lookup_tmdb_poster(title, fmt, year)
        imdb_rating, imdb_url = fetch_omdb_imdb(title, year)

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
            "imdb_url": imdb_url,
        })
        time.sleep(0.15)

    return enriched


def main():
    print(f"Starting India Watchlist Radar sync for {today.isoformat()} IST...")

    tmdb_windows = {
        "previous_week": fetch_tmdb_window(start_of_prev_week, end_of_prev_week),
        "current_week": fetch_tmdb_window(start_of_this_week, end_of_this_week),
        "next_two_weeks": fetch_tmdb_window(start_of_next_two, end_of_next_two),
    }

    # Cache TMDB posters by lowercase title so we don't re-query them
    poster_cache = {}
    for items in tmdb_windows.values():
        for x in items:
            if x.get("poster_url"):
                poster_cache[x["title"].lower()] = x["poster_url"]

    headlines = fetch_rss_headlines()
    curated_windows = curate_with_gemini(tmdb_windows, headlines)

    output = {
        "updated_at_ist": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {
            "previous_week": f"{start_of_prev_week.strftime('%d %b')} – {end_of_prev_week.strftime('%d %b')}",
            "current_week": f"{start_of_this_week.strftime('%d %b')} – {end_of_this_week.strftime('%d %b')}",
            "next_two_weeks": f"{start_of_next_two.strftime('%d %b')} – {end_of_next_two.strftime('%d %b')}",
        },
        "windows": {
            "previous_week": enrich_window(curated_windows.get("previous_week", []), poster_cache),
            "current_week": enrich_window(curated_windows.get("current_week", []), poster_cache),
            "next_two_weeks": enrich_window(curated_windows.get("next_two_weeks", []), poster_cache),
        },
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print("Successfully generated releases.json!")


if __name__ == "__main__":
    main()
