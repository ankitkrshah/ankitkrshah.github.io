import os
import json
import re
import time
import requests
from datetime import datetime, timedelta, timezone

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()

IST = timezone(timedelta(hours=5, minutes=30))

# Current models first, with fallback models in case a model ID isn't enabled on a key
GEMINI_MODELS = [
    "gemini-4-neon",
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
]


def get_friday_windows():
    """Calculate Friday-to-Thursday release windows in IST."""
    now_ist = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    # Python weekday(): Monday=0 ... Friday=4, Saturday=5, Sunday=6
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


def extract_json_object(raw_text: str) -> dict:
    """Safely parse JSON even if surrounded by markdown fences or prose."""
    text = (raw_text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(text[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError("Could not parse valid JSON object from Gemini response.")


def call_gemini_with_search(prompt: str) -> dict:
    """Call Gemini REST API with Google Search grounding and model fallback."""
    if not GEMINI_API_KEY:
        raise RuntimeError("Missing GEMINI_API_KEY environment variable.")

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.1},
    }

    last_error = None
    for model_name in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        for attempt in range(2):
            try:
                resp = requests.post(url, json=payload, timeout=90)
                if resp.status_code in (404, 400, 429, 500, 503):
                    last_error = RuntimeError(
                        f"Model {model_name} returned HTTP {resp.status_code}: {resp.text[:300]}"
                    )
                    if resp.status_code in (429, 500, 503) and attempt == 0:
                        time.sleep(3)
                        continue
                    break

                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates") or []
                parts = (
                    candidates[0]
                    .get("content", {})
                    .get("parts", [])
                    if candidates
                    else []
                )
                text_chunks = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
                full_text = "\n".join(text_chunks)
                print(f"[INFO] Fetched releases using model: {model_name}")
                return extract_json_object(full_text)
            except Exception as exc:
                last_error = exc
                if attempt == 0:
                    time.sleep(2)

    raise last_error or RuntimeError("All Gemini models failed.")


def fetch_grounded_releases(windows: dict) -> dict:
    """Query Indian OTT & Theatre releases across the three Friday-Thursday windows."""
    p_s, p_e = windows["previous_week"]
    c_s, c_e = windows["current_week"]
    n_s, n_e = windows["next_two_weeks"]

    prompt = f"""
Search the web thoroughly for notable Indian Movies and Web Series releasing in India (both OTT digital premieres AND theatrical releases across Hindi, Tamil, Telugu, Malayalam, Kannada, Bengali, Marathi, Punjabi, and major Indian originals) for these exact Friday-to-Thursday windows:
1. previous_week: {p_s:%Y-%m-%d} to {p_e:%Y-%m-%d}
2. current_week: {c_s:%Y-%m-%d} to {c_e:%Y-%m-%d}
3. next_two_weeks: {n_s:%Y-%m-%d} to {n_e:%Y-%m-%d}

Important rules:
- Include films that released in theatres earlier if their OTT streaming premiere falls inside these dates (such as on Netflix, Amazon Prime Video, JioHotstar, ZEE5, SonyLIV, Apple TV+, Lionsgate Play, Hoichoi, Sun NXT, Aha).
- Use the OTT premiere date as `release_date` when `release_type` is "OTT".
- Return ONLY a single valid JSON object (no markdown, no explanation) with keys:
  "previous_week", "current_week", "next_two_weeks"
Each item in each array must be an object with keys:
  "title", "release_date" (YYYY-MM-DD), "release_type" ("OTT" or "Theatre"),
  "platform", "format" ("Movie" or "Web Series"), "language", "genre", "synopsis".
"""
    raw = call_gemini_with_search(prompt)
    return {
        "previous_week": raw.get("previous_week") if isinstance(raw.get("previous_week"), list) else [],
        "current_week": raw.get("current_week") if isinstance(raw.get("current_week"), list) else [],
        "next_two_weeks": raw.get("next_two_weeks") if isinstance(raw.get("next_two_weeks"), list) else [],
    }


def enrich_with_tmdb_and_omdb(item: dict) -> dict:
    """Attach poster_url, imdb_rating, imdb_votes, and imdb_url."""
    title = str(item.get("title") or "").strip()
    fmt = str(item.get("format") or "").strip() or "Movie"
    rel_type = str(item.get("release_type") or "").strip() or "OTT"

    is_series = "series" in fmt.lower() or "show" in fmt.lower()
    endpoint = "tv" if is_series else "movie"

    poster_url = ""
    imdb_id = ""

    if TMDB_API_KEY and title:
        try:
            res = requests.get(
                f"https://api.themoviedb.org/3/search/{endpoint}",
                params={"api_key": TMDB_API_KEY, "query": title, "region": "IN"},
                timeout=15,
            )
            if res.ok:
                results = res.json().get("results") or []
            else:
                results = []

            if not results:
                multi = requests.get(
                    "https://api.themoviedb.org/3/search/multi",
                    params={"api_key": TMDB_API_KEY, "query": title},
                    timeout=15,
                )
                if multi.ok:
                    results = [
                        r
                        for r in (multi.json().get("results") or [])
                        if r.get("media_type") in ("movie", "tv")
                    ]
                    if results:
                        endpoint = results[0].get("media_type", endpoint)

            if results:
                best = results[0]
                if best.get("poster_path"):
                    poster_url = f"https://image.tmdb.org/t/p/w500{best['poster_path']}"

                ext = requests.get(
                    f"https://api.themoviedb.org/3/{endpoint}/{best['id']}/external_ids",
                    params={"api_key": TMDB_API_KEY},
                    timeout=15,
                )
                if ext.ok:
                    imdb_id = (ext.json().get("imdb_id") or "").strip()
        except Exception as exc:
            print(f"[WARN] TMDB lookup failed for '{title}': {exc}")

    imdb_rating = ""
    imdb_votes = ""
    imdb_url = f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""

    if OMDB_API_KEY and (imdb_id or title):
        try:
            params = (
                {"apikey": OMDB_API_KEY, "i": imdb_id}
                if imdb_id
                else {"apikey": OMDB_API_KEY, "t": title}
            )
            omdb_res = requests.get("https://www.omdbapi.com/", params=params, timeout=15)
            if omdb_res.ok:
                omdb = omdb_res.json()
                if omdb.get("Response") == "True":
                    r = (omdb.get("imdbRating") or "").strip()
                    if r and r != "N/A":
                        imdb_rating = r
                    v = (omdb.get("imdbVotes") or "").strip()
                    if v and v != "N/A":
                        imdb_votes = v
                    oid = (omdb.get("imdbID") or "").strip()
                    if not imdb_url and oid:
                        imdb_url = f"https://www.imdb.com/title/{oid}/"
                    oposter = (omdb.get("Poster") or "").strip()
                    if not poster_url and oposter and oposter != "N/A":
                        poster_url = oposter
        except Exception as exc:
            print(f"[WARN] OMDb lookup failed for '{title}': {exc}")

    return {
        "title": title,
        "release_date": str(item.get("release_date") or "").strip(),
        "release_type": "Theatre" if "theat" in rel_type.lower() else "OTT",
        "platform": str(item.get("platform") or "TBA").strip(),
        "format": "Web Series" if is_series else "Movie",
        "language": str(item.get("language") or "Hindi").strip(),
        "genre": str(item.get("genre") or "Drama").strip(),
        "synopsis": str(item.get("synopsis") or "").strip(),
        "poster_url": poster_url,
        "imdb_rating": imdb_rating,
        "imdb_votes": imdb_votes,
        "imdb_url": imdb_url,
    }


def load_existing_releases(path: str = "releases.json") -> dict:
    """Load existing releases.json if present so we have a safe fallback."""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("windows"), dict):
                    return data
        except Exception:
            pass
    return {
        "updated_at_ist": "",
        "date_ranges": {},
        "windows": {
            "previous_week": [],
            "current_week": [],
            "next_two_weeks": [],
        },
    }


def main():
    windows = get_friday_windows()
    existing = load_existing_releases("releases.json")

    try:
        grounded = fetch_grounded_releases(windows)
    except Exception as exc:
        print(f"[ERROR] Failed to fetch fresh releases: {exc}")
        # Keep existing releases.json intact and update timestamp/ranges only if possible
        fallback_windows = existing.get("windows") or {
            "previous_week": [],
            "current_week": [],
            "next_two_weeks": [],
        }
        output = {
            "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST (cached)"),
            "date_ranges": {
                k: f"{v[0]:%d %b} – {v[1]:%d %b}" for k, v in windows.items()
            },
            "windows": fallback_windows,
        }
        with open("releases.json", "w", encoding="utf-8") as f:
            json.dump(output, f, ensure_ascii=False, indent=2)
        raise SystemExit(1)

    enriched_windows = {}
    for win_name in ["previous_week", "current_week", "next_two_weeks"]:
        seen = set()
        items_out = []
        for entry in grounded.get(win_name, []):
            if not isinstance(entry, dict):
                continue
            title = str(entry.get("title") or "").strip()
            norm = re.sub(r"[^a-z0-9]", "", title.lower())
            if not norm or norm in seen:
                continue
            seen.add(norm)
            items_out.append(enrich_with_tmdb_and_omdb(entry))
        enriched_windows[win_name] = items_out

    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {
            k: f"{v[0]:%d %b} – {v[1]:%d %b}" for k, v in windows.items()
        },
        "windows": enriched_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in enriched_windows.values())
    print(f"[SUCCESS] Wrote releases.json with {total} total releases across all windows.")


if __name__ == "__main__":
    main()
