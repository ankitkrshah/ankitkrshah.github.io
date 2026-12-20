import os, json, re, time, xml.etree.ElementTree as ET, requests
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

# Verified major Indian OTT drops that TMDB often indexes by earlier theatrical date
OTT_ANCHOR_SEEDS = [
    {
        "title": "Udta Teer",
        "release_date": "2026-12-18",
        "release_type": "OTT",
        "platform": "Netflix",
        "format": "Movie",
        "language": "Hindi",
        "genre": "Spy Comedy",
        "synopsis": "A sleeper agent loses his memory after an accident and begins living as an Indian Army officer.",
    },
]

LANG_MAP = {"hi":"Hindi","ta":"Tamil","te":"Telugu","ml":"Malayalam","kn":"Kannada","bn":"Bengali","mr":"Marathi","pa":"Punjabi","en":"English"}

def get_friday_windows():
    now_ist = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    cur_fri = now_ist - timedelta(days=(now_ist.weekday() - 4) % 7)
    return {
        "previous_week": (cur_fri - timedelta(days=7), cur_fri - timedelta(days=1)),
        "current_week": (cur_fri, cur_fri + timedelta(days=6)),
        "next_two_weeks": (cur_fri + timedelta(days=7), cur_fri + timedelta(days=20)),
    }

def norm_key(t): return re.sub(r"[^a-z0-9]", "", (t or "").lower())
def valid_date(d):
    try: datetime.strptime((d or "")[:10], "%Y-%m-%d"); return True
    except ValueError: return False

def classify_window(d, windows):
    if not valid_date(d): return ""
    dt = datetime.strptime(d[:10], "%Y-%m-%d").replace(tzinfo=IST)
    for k, (s, e) in windows.items():
        if s <= dt <= e: return k
    return ""

def fetch_tmdb(windows):
    buckets = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not TMDB_API_KEY: return buckets
    start_all, end_all = windows["previous_week"][0].strftime("%Y-%m-%d"), windows["next_two_weeks"][1].strftime("%Y-%m-%d")

    for media, endpoint, date_field, extra in [
        ("movie", "discover/movie", "release_date", {"region": "IN", "with_original_language": "hi|ta|te|ml|kn|bn|mr|pa"}),
        ("movie", "discover/movie", "release_date", {"region": "IN", "with_origin_country": "IN"}),
        ("tv", "discover/tv", "first_air_date", {"with_origin_country": "IN"}),
    ]:
        for page in (1, 2, 3):
            try:
                params = {"api_key": TMDB_API_KEY, f"{date_field}.gte": start_all, f"{date_field}.lte": end_all, "sort_by": "popularity.desc", "include_adult": "false", "page": page, **extra}
                res = requests.get(f"https://api.themoviedb.org/3/{endpoint}", params=params, timeout=15)
                if not res.ok: break
                rows = res.json().get("results") or []
                if not rows: break
                for m in rows:
                    rd = (m.get(date_field) or "")[:10]
                    win = classify_window(rd, windows)
                    if not win: continue
                    title = (m.get("title") or m.get("name") or "").strip()
                    if len(title) < 2: continue
                    buckets[win].append({
                        "title": title, "release_date": rd, "release_type": "OTT" if media=="tv" else "Theatre",
                        "platform": "OTT" if media=="tv" else "Theatres", "format": "Web Series" if media=="tv" else "Movie",
                        "language": LANG_MAP.get(m.get("original_language",""), "Hindi"), "genre": "Drama",
                        "synopsis": (m.get("overview") or "").strip(),
                        "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}" if m.get("poster_path") else "",
                        "tmdb_id": m.get("id"), "tmdb_media": media, "popularity": m.get("popularity", 0),
                    })
            except Exception: break
    return buckets

def fetch_rss_headlines():
    out = []
    for u in OTT_RSS_FEEDS:
        try:
            r = requests.get(u, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            if not r.ok: continue
            for it in ET.fromstring(r.content).findall(".//item")[:25]:
                t = (it.findtext("title") or "").strip()
                if any(k in t.lower() for k in ("ott","netflix","prime","hotstar","zee5","sonyliv","release")):
                    out.append(t)
        except Exception: pass
    return out[:20]

def fetch_gemini(windows, headlines):
    empty = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    if not GEMINI_API_KEY: return empty
    p_s, p_e = windows["previous_week"]; c_s, c_e = windows["current_week"]; n_s, n_e = windows["next_two_weeks"]
    prompt = f'List notable Indian OTT & theatre Movies and Web Series for: previous_week {p_s:%Y-%m-%d}..{p_e:%Y-%m-%d}, current_week {c_s:%Y-%m-%d}..{c_e:%Y-%m-%d}, next_two_weeks {n_s:%Y-%m-%d}..{n_e:%Y-%m-%d}. Include theatrical films arriving on OTT using OTT date. Headlines: {" | ".join(headlines[:12])}. Return ONLY JSON {{"previous_week":[],"current_week":[],"next_two_weeks":[]}} with {{"title":"","release_date":"YYYY-MM-DD","release_type":"OTT|Theatre","platform":"","format":"Movie|Web Series","language":"","genre":"","synopsis":""}}.'
    time.sleep(3)
    for model in ("gemini-3.5-flash-lite", "gemini-3.8-flash"):
        try:
            resp = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={GEMINI_API_KEY}", json={"contents":[{"parts":[{"text":prompt}]}],"tools":[{"google_search":{}}],"generationConfig":{"temperature":0.15}}, timeout=75)
            if resp.status_code == 429: time.sleep(8); continue
            if not resp.ok: continue
            txt = "\n".join(p.get("text","") for p in resp.json().get("candidates",[{}])[0].get("content",{}).get("parts",[]))
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip(), flags=re.I)
            s, e = txt.find("{"), txt.rfind("}")
            if s != -1 and e > s:
                parsed = json.loads(txt[s:e+1])
                return {k: parsed.get(k) or [] for k in empty}
        except Exception: pass
    return empty

def enrich(item):
    title = (item.get("title") or "").strip()
    is_tv = "series" in (item.get("format") or "").lower() or item.get("tmdb_media") == "tv"
    ep = item.get("tmdb_media") or ("tv" if is_tv else "movie")
    poster, imdb_id, platform = item.get("poster_url",""), "", (item.get("platform") or "").strip()
    tmdb_id = item.get("tmdb_id")

    if TMDB_API_KEY and (tmdb_id or title):
        try:
            if not tmdb_id:
                r = requests.get(f"https://api.themoviedb.org/3/search/{ep}", params={"api_key":TMDB_API_KEY,"query":title,"region":"IN"}, timeout=10)
                res = (r.json().get("results") or []) if r.ok else []
                if res:
                    tmdb_id = res[0].get("id")
                    if not poster and res[0].get("poster_path"): poster = f"https://image.tmdb.org/t/p/w500{res[0]['poster_path']}"
            if tmdb_id:
                ext = requests.get(f"https://api.themoviedb.org/3/{ep}/{tmdb_id}/external_ids", params={"api_key":TMDB_API_KEY}, timeout=10)
                if ext.ok: imdb_id = (ext.json().get("imdb_id") or "").strip()
                if not platform or platform in ("TBA","OTT","Theatres"):
                    wp = requests.get(f"https://api.themoviedb.org/3/{ep}/{tmdb_id}/watch/providers", params={"api_key":TMDB_API_KEY}, timeout=10)
                    flat = ((wp.json().get("results") or {}).get("IN") or {}).get("flatrate") or [] if wp.ok else []
                    if flat: platform = flat[0].get("provider_name", platform)
        except Exception: pass

    rating, votes, imdb_url = "", "", (f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else "")
    if OMDB_API_KEY and (imdb_id or title):
        try:
            o = requests.get("https://www.omdbapi.com/", params={"apikey":OMDB_API_KEY,"i":imdb_id} if imdb_id else {"apikey":OMDB_API_KEY,"t":title}, timeout=10).json()
            if o.get("Response") == "True":
                if o.get("imdbRating") not in (None,"","N/A"): rating = o["imdbRating"].strip()
                if o.get("imdbVotes") not in (None,"","N/A"): votes = o["imdbVotes"].strip()
                if not imdb_url and o.get("imdbID"): imdb_url = f"https://www.imdb.com/title/{o['imdbID'].strip()}/"
                if not poster and o.get("Poster") not in (None,"","N/A"): poster = o["Poster"].strip()
        except Exception: pass

    return {
        "title": title, "release_date": (item.get("release_date") or "")[:10],
        "release_type": "OTT" if (platform and platform not in ("Theatres","TBA","")) or "ott" in (item.get("release_type") or "").lower() else "Theatre",
        "platform": platform or "Theatres", "format": "Web Series" if is_tv else "Movie",
        "language": item.get("language") or "Hindi", "genre": item.get("genre") or "Drama",
        "synopsis": (item.get("synopsis") or "").strip(), "poster_url": poster,
        "imdb_rating": rating, "imdb_votes": votes, "imdb_url": imdb_url,
    }

def main():
    windows = get_friday_windows()
    buckets = fetch_tmdb(windows)
    gem = fetch_gemini(windows, fetch_rss_headlines())

    for seed in OTT_ANCHOR_SEEDS:
        win = classify_window(seed["release_date"], windows) or "current_week"
        buckets[win].insert(0, seed)

    seen_global, final_windows = set(), {}
    for win in ("previous_week", "current_week", "next_two_weeks"):
        merged = {}
        for x in buckets.get(win, []):
            k = norm_key(x.get("title")); 
            if k and k not in merged: merged[k] = x
        for x in gem.get(win, []):
            if not isinstance(x, dict): continue
            k = norm_key(x.get("title")); 
            if not k: continue
            if k in merged:
                if x.get("platform") and x["platform"] not in ("TBA","OTT"): merged[k]["platform"] = x["platform"]
                if x.get("release_type"): merged[k]["release_type"] = x["release_type"]
                if valid_date(x.get("release_date")): merged[k]["release_date"] = x["release_date"][:10]
            else:
                merged[k] = x
        rows = []
        for x in sorted(merged.values(), key=lambda z: float(z.get("popularity") or 0), reverse=True):
            k = norm_key(x.get("title"))
            if not k or k in seen_global: continue
            seen_global.add(k)
            rows.append(enrich(x))
        final_windows[win] = rows

    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {k: f"{v[0]:%d %b}–{v[1]:%d %b}" for k, v in windows.items()},
        "windows": final_windows,
    }
    with open("releases.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"[DONE] {sum(len(v) for v in final_windows.values())} titles.")

if __name__ == "__main__":
    main()
