import os
import re
import json
import time
import requests
from datetime import datetime, timedelta, timezone
from google import genai
from google.genai import types

# 1. Load API Keys from GitHub Secrets
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY")
OMDB_API_KEY = os.environ.get("OMDB_API_KEY")

if not GEMINI_API_KEY:
    raise ValueError("Missing GEMINI_API_KEY in environment variables.")

# 2. Calculate Exact IST Date Windows
IST = timezone(timedelta(hours=5, minutes=30))
now_ist = datetime.now(IST)
today = now_ist.date()

# Define Monday-to-Sunday weeks (standard Indian OTT/Theatre release cycle)
start_of_this_week = today - timedelta(days=today.weekday())
end_of_this_week = start_of_this_week + timedelta(days=6)

start_of_prev_week = start_of_this_week - timedelta(days=7)
end_of_prev_week = start_of_this_week - timedelta(days=1)

start_of_next_two = end_of_this_week + timedelta(days=1)
end_of_next_two = start_of_next_two + timedelta(days=13)


def extract_json(text: str) -> dict:
    """Safely extract JSON object from Gemini response."""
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


def fetch_releases_from_gemini() -> dict:
    """Use Gemini with Google Search Grounding to find Indian OTT & Theatre releases."""
    client = genai.Client(api_key=GEMINI_API_KEY)

    prompt = f"""
You are an Indian entertainment research assistant. Today's date in India (IST) is {today.isoformat()}.

Search reliable Indian entertainment sources (such as Wikipedia, 91mobiles, Gadgets360, Binged, OTTplay, BookMyShow) for notable Movies and Web Series releasing in India (both OTT platforms and Theatres — Hindi, Tamil, Telugu, Malayalam, Kannada, Bengali, and major English releases in India).

Group them strictly into these 3 date windows:
1. "previous_week": Released between {start_of_prev_week.isoformat()} and {end_of_prev_week.isoformat()} (aim for 8 to 12 top titles).
2. "current_week": Releasing between {start_of_this_week.isoformat()} and {end_of_this_week.isoformat()} (aim for 8 to 12 top titles).
3. "next_two_weeks": Releasing between {start_of_next_two.isoformat()} and {end_of_next_two.isoformat()} (aim for 10 to 14 top titles).

Return ONLY a valid JSON object matching this exact schema (no extra commentary, no markdown outside the JSON):
{{
  "previous_week": [
    {{
      "title": "Exact Official Title",
      "format": "Movie" or "Web Series",
      "release_type": "OTT" or "Theatre",
      "platform": "Netflix / Prime Video / JioHotstar / ZEE5 / SonyLIV / Apple TV+ / In Theatres",
      "release_date": "YYYY-MM-DD",
      "language": "Hindi / Telugu / Tamil / English / etc.",
      "genre": "Thriller / Action / Drama / Comedy / etc.",
      "synopsis": "Crisp 1-sentence hook (max 120 characters)."
    }}
  ],
  "current_week": [],
  "next_two_weeks": []
}}
"""

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[{"google_search": {}}],
            temperature=0.2,
        ),
    )

    return extract_json(response.text)


def fetch_tmdb_poster(title: str, fmt: str, year: str) -> str:
    """Fetch official high-res poster URL from TMDB."""
    if not TMDB_API_KEY:
        return ""
    try:
        media_type = "tv" if "series" in fmt.lower() else "movie"
        url = f"https://api.themoviedb.org/3/search/{media_type}"
        params = {
            "api_key": TMDB_API_KEY,
            "query": title,
            "region": "IN",
        }
        if year and year.isdigit():
            params["year" if media_type == "movie" else "first_air_date_year"] = year

        res = requests.get(url, params=params, timeout=10)
        data = res.json()
        results = data.get("results", [])

        # Fallback to multi-search without year if exact search misses
        if not results:
            res = requests.get(
                "https://api.themoviedb.org/3/search/multi",
                params={"api_key": TMDB_API_KEY, "query": title},
                timeout=10,
            )
            results = res.json().get("results", [])

        for item in results:
            poster_path = item.get("poster_path")
            if poster_path:
                return f"https://image.tmdb.org/t/p/w500{poster_path}"
    except Exception as e:
        print(f"TMDB lookup failed for {title}: {e}")
    return ""


def fetch_omdb_imdb(title: str, year: str) -> tuple[str, str]:
    """Fetch verified IMDb rating and IMDb URL from OMDb."""
    if not OMDB_API_KEY:
        return "", ""
    try:
        params = {"apikey": OMDB_API_KEY, "t": title}
        if year and year.isdigit():
            params["y"] = year

        res = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
        data = res.json()

        # Retry without year if not found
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
        print(f"OMDb lookup failed for {title}: {e}")
    return "", ""


def enrich_items(items: list) -> list:
    """Enrich each release with TMDB poster and OMDb IMDb rating."""
    enriched = []
    seen = set()

    for item in items:
        title = str(item.get("title", "")).strip()
        if not title:
            continue
        key = title.lower()
        if key in seen:
            continue
        seen.add(key)

        release_date = str(item.get("release_date", "")).strip()
        year = release_date[:4] if len(release_date) >= 4 else str(today.year)
        fmt = str(item.get("format", "Movie")).strip()

        poster_url = fetch_tmdb_poster(title, fmt, year)
        imdb_rating, imdb_url = fetch_omdb_imdb(title, year)

        enriched.append(
            {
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
            }
        )
        time.sleep(0.2)  # Gentle rate limiting

    return enriched


def main():
    print(f"Fetching Indian OTT & Theatre releases for {today.isoformat()}...")
    raw_data = fetch_releases_from_gemini()

    output = {
        "updated_at_ist": now_ist.strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {
            "previous_week": f"{start_of_prev_week.strftime('%d %b')} – {end_of_prev_week.strftime('%d %b')}",
            "current_week": f"{start_of_this_week.strftime('%d %b')} – {end_of_this_week.strftime('%d %b')}",
            "next_two_weeks": f"{start_of_next_two.strftime('%d %b')} – {end_of_next_two.strftime('%d %b')}",
        },
        "windows": {
            "previous_week": enrich_items(raw_data.get("previous_week", [])),
            "current_week": enrich_items(raw_data.get("current_week", [])),
            "next_two_weeks": enrich_items(raw_data.get("next_two_weeks", [])),
        },
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print("Successfully generated releases.json!")


if __name__ == "__main__":
    main()
