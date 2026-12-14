import os
import json
import re
import requests
from datetime import datetime, timedelta, timezone

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
TMDB_API_KEY = os.environ["TMDB_API_KEY"]
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "")

IST = timezone(timedelta(hours=5, minutes=30))


def get_friday_windows():
    now_ist = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    # Monday=0 .. Friday=4 .. Sunday=6 -> days since most recent Friday:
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


def fetch_grounded_releases(windows):
    p_s, p_e = windows["previous_week"]
    c_s, c_e = windows["current_week"]
    n_s, n_e = windows["next_two_weeks"]

    prompt = f"""
Search the web thoroughly for ALL notable Indian Movies and Web Series releasing in India (both OTT digital premieres AND theatrical releases across Hindi, Tamil, Telugu, Malayalam, Kannada, Bengali, and English dubbed/Indian originals) for these exact Friday-to-Thursday windows:
1. previous_week: {p_s:%Y-%m-%d} to {p_e:%Y-%m-%d}
2. current_week: {c_s:%Y-%m-%d} to {c_e:%Y-%m-%d}
3. next_two_weeks: {n_s:%Y-%m-%d} to {n_e:%Y-%m-%d}

CRITICAL RULES:
- Include movies that released in theatres earlier if their OTT streaming premiere falls inside these dates (e.g., Netflix, Amazon Prime Video, JioHotstar, ZEE5, SonyLIV, Apple TV+, Lionsgate Play, Hoichoi, Sun NXT, Aha).
- Use the exact OTT premiere date as `release_date` when `release_type` is "OTT".
- Return ONLY valid JSON (no markdown fences) matching this exact schema:
{{
  "previous_week": [
    {{
      "title": "Exact Official Title",
      "release_date": "YYYY-MM-DD",
      "release_type": "OTT or Theatre",
      "platform": "Netflix / Prime Video / JioHotstar / ZEE5 / SonyLIV / Theatres",
      "format": "Movie or Web Series",
      "language": "Hindi / Tamil / Telugu / Malayalam / Bengali / Multi",
      "genre": "Primary Genre",
      "synopsis": "Concise 1-2 sentence plot summary."
    }}
  ],
  "current_week": [...],
  "next_two_weeks": [...]
}}
"""

    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.1}
    }
    resp = requests.post(url, json=payload, timeout=90)
    resp.raise_for_status()
    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip())
    return json.loads(cleaned)


def enrich_with_tmdb_and_omdb(item):
    title = item.get("title", "").strip()
    is_series = "series" in (item.get("format") or "").lower()
    endpoint = "tv" if is_series else "movie"

    # 1. Fetch TMDB Poster & IMDb ID
    poster_url = ""
    imdb_id = ""
    try:
        search_res = requests.get(
            f"https://api.themoviedb.org/3/search/{endpoint}",
            params={"api_key": TMDB_API_KEY, "query": title, "region": "IN"},
            timeout=15,
        ).json()
        results = search_res.get("results") or []
        if not results:
            # Retry multi-search if format was misclassified
            multi_res = requests.get(
                "https://api.themoviedb.org/3/search/multi",
                params={"api_key": TMDB_API_KEY, "query": title},
                timeout=15,
            ).json()
            results = [r for r in (multi_res.get("results") or []) if r.get("media_type") in ("movie", "tv")]
            if results:
                endpoint = results[0].get("media_type", endpoint)

        if results:
            best = results[0]
            if best.get("poster_path"):
                poster_url = f"https://image.tmdb.org/t/p/w500{best['poster_path']}"
            ext_ids = requests.get(
                f"https://api.themoviedb.org/3/{endpoint}/{best['id']}/external_ids",
                params={"api_key": TMDB_API_KEY},
                timeout=15,
            ).json()
            imdb_id = ext_ids.get("imdb_id") or ""
    except Exception:
        pass

    # 2. Fetch Latest IMDb Rating & Votes via OMDb
    imdb_rating = ""
    imdb_votes = ""
    imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""
    if OMDB_API_KEY:
        try:
            omdb_params = {"apikey": OMDB_API_KEY, "i": imdb_id} if imdb_id else {"apikey": OMDB_API_KEY, "t": title}
            omdb = requests.get("https://www.omdbapi.com/", params=omdb_params, timeout=15).json()
            if omdb.get("Response") == "True":
                r = omdb.get("imdbRating", "")
                if r and r != "N/A":
                    imdb_rating = r
                v = omdb.get("imdbVotes", "")
                if v and v != "N/A":
                    imdb_votes = v
                if not imdb_url and omdb.get("imdbID"):
                    imdb_url = f"https://www.imdb.com/title/{omdb['imdbID']}/"
                if not poster_url and omdb.get("Poster") and omdb["Poster"] != "N/A":
                    poster_url = omdb["Poster"]
        except Exception:
            pass

    item["poster_url"] = poster_url
    item["imdb_rating"] = imdb_rating
    item["imdb_votes"] = imdb_votes
    item["imdb_url"] = imdb_url
    return item


def main():
    windows = get_friday_windows()
    grounded = fetch_grounded_releases(windows)

    enriched_windows = {}
    for win_name in ["previous_week", "current_week", "next_two_weeks"]:
        seen = set()
        cleaned_list = []
        for entry in grounded.get(win_name, []):
            key = re.sub(r"[^a-z0-9]", "", entry.get("title", "").lower())
            if not key or key in seen:
                continue
            seen.add(key)
            cleaned_list.append(enrich_with_tmdb_and_omdb(entry))
        enriched_windows[win_name] = cleaned_list

    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {
            k: f"{v[0]:%d %b} – {v[1]:%d %b}" for k, v in windows.items()
        },
        "windows": enriched_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
