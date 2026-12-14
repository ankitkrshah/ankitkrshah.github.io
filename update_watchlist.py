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

GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-neon",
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


def extract_json_object(raw_text: str) -> dict:
    """Safely parse JSON even if wrapped in markdown fences or prose."""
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
    quota_hit = False

    for model_name in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        try:
            resp = requests.post(url, json=payload, timeout=75)
            if resp.status_code == 429:
                quota_hit = True
                last_error = RuntimeError(f"Quota 429 on {model_name}: {resp.text[:250]}")
                print(f"[WARN] Quota exceeded (429) on {model_name}, trying next model...")
                time.sleep(2)
                continue

            if resp.status_code in (400, 404, 500, 503):
                last_error = RuntimeError(f"HTTP {resp.status_code} on {model_name}: {resp.text[:250]}")
                print(f"[WARN] {model_name} returned {resp.status_code}, trying next model...")
                continue

            resp.raise_for_status()
            data = resp.json()
            candidates = data.get("candidates") or []
            parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
            full_text = "\n".join(
                p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")
            )
            print(f"[INFO] Fetched releases via {model_name}")
            return extract_json_object(full_text)
        except Exception as exc:
            last_error = exc
            print(f"[WARN] Error on {model_name}: {exc}")

    if quota_hit:
        raise RuntimeError(f"QUOTA_EXCEEDED: {last_error}")
    raise last_error or RuntimeError("All Gemini models failed.")


def fetch_grounded_releases(windows: dict) -> dict:
    """Compact prompt to minimize token usage during search-grounded calls."""
    p_s, p_e = windows["previous_week"]
    c_s, c_e = windows["current_week"]
    n_s, n_e = windows["next_two_weeks"]

    prompt = f"""
Find notable Indian OTT & theatre Movies and Web Series (Hindi, Tamil, Telugu, Malayalam, Bengali, etc., including theatre movies arriving on OTT) for India in these Fri-Thu windows:
- previous_week: {p_s:%Y-%m-%d} to {p_e:%Y-%m-%d}
- current_week: {c_s:%Y-%m-%d} to {c_e:%Y-%m-%d}
- next_two_weeks: {n_s:%Y-%m-%d} to {n_e:%Y-%m-%d}

Use the OTT release date as `release_date` for OTT titles. Return ONLY JSON:
{{"previous_week":[],"current_week":[],"next_two_weeks":[]}}
Each item: {{"title":"","release_date":"YYYY-MM-DD","release_type":"OTT|Theatre","platform":"","format":"Movie|Web Series","language":"","genre":"","synopsis":""}}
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

    poster_url = str(item.get("poster_url") or "").strip()
    imdb_id = ""

    if TMDB_API_KEY and title:
        try:
            res = requests.get(
                f"https://api.themoviedb.org/3/search/{endpoint}",
                params={"api_key": TMDB_API_KEY, "query": title, "region": "IN"},
                timeout=12,
            )
            results = (res.json().get("results") or []) if res.ok else []

            if not results:
                multi = requests.get(
                    "https://api.themoviedb.org/3/search/multi",
                    params={"api_key": TMDB_API_KEY, "query": title},
                    timeout=12,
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
                    timeout=12,
                )
                if ext.ok:
                    imdb_id = (ext.json().get("imdb_id") or "").strip()
        except Exception:
            pass

    imdb_rating = str(item.get("imdb_rating") or "").strip()
    imdb_votes = str(item.get("imdb_votes") or "").strip()
    imdb_url = (
        f"https://www.imdb.com/title/{imdb_id}/"
        if imdb_id
        else str(item.get("imdb_url") or "").strip()
    )

    if OMDB_API_KEY and (imdb_id or title):
        try:
            params = (
                {"apikey": OMDB_API_KEY, "i": imdb_id}
                if imdb_id
                else {"apikey": OMDB_API_KEY, "t": title}
            )
            omdb_res = requests.get("https://www.omdbapi.com/", params=params, timeout=12)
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
        except Exception:
            pass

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
    """Load existing releases.json if present."""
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
    date_ranges = {k: f"{v[0]:%d %b} – {v[1]:%d %b}" for k, v in windows.items()}

    try:
        raw_windows = fetch_grounded_releases(windows)
        status_label = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")
    except Exception as exc:
        print(f"[WARN] Gemini fetch issue: {exc}")
        # Reuse existing releases so TMDB/OMDb ratings stay fresh without failing the job
        raw_windows = existing.get("windows") or {
            "previous_week": [],
            "current_week": [],
            "next_two_weeks": [],
        }
        status_label = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST (quota fallback)")

    enriched_windows = {}
    for win_name in ["previous_week", "current_week", "next_two_weeks"]:
        seen = set()
        items_out = []
        for entry in raw_windows.get(win_name, []):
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
        "updated_at_ist": status_label,
        "date_ranges": date_ranges,
        "windows": enriched_windows,
    }

    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    total = sum(len(v) for v in enriched_windows.values())
    print(f"[DONE] Wrote releases.json ({total} titles). Status: {status_label}")


if __name__ == "__main__":
    main()
