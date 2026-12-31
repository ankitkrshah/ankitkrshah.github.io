"""Build releases.json for the OTT watchlist radar on ankitkrshah.github.io.

Every title is placed in the Friday-to-Thursday week it actually lands in India:
OTT rows use the India digital release date, theatre rows use the India
theatrical release date. Nothing is forced into a week to pad the list.

Sources, all free: TMDB (API key already in repo secrets) for dates, posters,
providers and IMDb ids; IMDb's own daily title.ratings export for ratings
(OMDB only as a fallback); Google News / Bing News headlines for premieres TMDB
has not dated yet.
"""
import gzip
import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus, unquote

import requests

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()

IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
TMDB = "https://api.themoviedb.org/3"

MAX_PER_WINDOW = 900      # safety valve only; the window query is the real bound
MAX_ENRICH = 900          # per-run cap on TMDB detail calls
MAX_PAGES_PER_DAY = 10   # page ceiling for one release day (20 rows a page)
MIN_TOTAL_ITEMS = 8       # refuse to publish a near-empty file
IMDB_RATINGS_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"

LANG_MAP = {
    "hi": "Hindi", "ta": "Tamil", "te": "Telugu", "ml": "Malayalam",
    "kn": "Kannada", "bn": "Bengali", "mr": "Marathi", "pa": "Punjabi",
    "gu": "Gujarati", "or": "Odia", "as": "Assamese", "ur": "Urdu",
    "sa": "Sanskrit", "en": "English", "fr": "French", "es": "Spanish",
    "ko": "Korean", "ja": "Japanese", "de": "German", "tr": "Turkish",
}
INDIAN_LANGS = "hi|ta|te|ml|kn|bn|mr|pa|gu|or|as|ur|sa"

# Fallback ids only; resolve_india_providers() replaces these with live ones.
FALLBACK_PROVIDERS = {
    "8": "Netflix", "119": "Prime Video", "350": "Apple TV+",
    "2336": "JioHotstar", "232": "ZEE5", "122": "SonyLIV",
}
WANTED_PROVIDER_NAMES = (
    "netflix", "prime video", "apple tv", "jiohotstar", "zee5", "sonyliv",
    "aha", "hoichoi", "sun nxt", "mx player", "lionsgate play",
    "manoramamax", "etv win", "chaupal", "shemaroo me", "discovery+",
)
PLATFORM_ALIASES = {
    "amazon prime video": "Prime Video", "prime video": "Prime Video",
    "netflix": "Netflix", "jiohotstar": "JioHotstar", "hotstar": "JioHotstar",
    "disney+ hotstar": "JioHotstar", "zee5": "ZEE5", "sonyliv": "SonyLIV",
    "sony liv": "SonyLIV", "apple tv+": "Apple TV+", "apple tv": "Apple TV+",
    "hoichoi": "Hoichoi", "sun nxt": "Sun NXT", "aha": "Aha",
    "mx player": "MX Player", "amazon mx player": "MX Player",
    "lionsgate play": "Lionsgate Play", "manoramamax": "ManoramaMAX",
    "etv win": "ETV Win", "chaupal": "Chaupal", "shemaroo me": "ShemarooMe",
}

NEWS_QUERIES = [
    "new OTT releases this week India",
    "OTT releases this week December 2026 India Netflix JioHotstar",
    "OTT release date confirmed streaming India",
    "new movies series streaming this week India Netflix Prime Video",
]
MONTHS = {m: i + 1 for i, m in enumerate([
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december"])}
NEWS_STOPWORDS = {
    "ott", "releases", "release", "this", "week", "weekend", "new", "movies",
    "movie", "shows", "show", "series", "netflix", "prime", "video", "apple",
    "tv", "jiohotstar", "hotstar", "zee5", "sonyliv", "aha", "hoichoi", "india",
    "hindi", "south", "english", "more", "watch", "stream", "streaming", "online",
    "confirmed", "guide", "list", "latest", "top", "friday", "today", "out",
    "now", "december", "january", "2026", "2027", "and", "the",
    "when", "where", "what", "how", "why", "who", "which", "here", "comedy",
    "drama", "thriller", "film", "movie", "starrer", "starring", "cast",
    "plot", "review", "reviews", "story", "spy", "actor", "actress",
}


# ---------------------------------------------------------------- helpers ---
def get_friday_windows():
    """Three consecutive, non-overlapping Friday-to-Thursday blocks.

    The first block looks back four weeks, not one: a single week is too thin a
    pool to browse, and the page opens on this block. The key stays
    `previous_week` because the page and the daily watcher both read it by
    name; only its start date moved, so the three blocks stay disjoint.
    """
    now_ist = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    cur_fri = now_ist - timedelta(days=(now_ist.weekday() - 4) % 7)
    return {
        "previous_week": (cur_fri - timedelta(days=28), cur_fri - timedelta(days=1)),
        "current_week": (cur_fri, cur_fri + timedelta(days=6)),
        "next_two_weeks": (cur_fri + timedelta(days=7), cur_fri + timedelta(days=20)),
    }


def norm_key(title):
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def parse_iso(d):
    try:
        return datetime.strptime((d or "")[:10], "%Y-%m-%d").replace(tzinfo=IST)
    except ValueError:
        return None


def classify_window(d, windows):
    dt = parse_iso(d)
    if not dt:
        return ""
    for key, (start, end) in windows.items():
        if start <= dt <= end:
            return key
    return ""


def normalize_platform(raw):
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return ""
    low = cleaned.lower()
    for alias, canonical in PLATFORM_ALIASES.items():
        if alias in low:
            return canonical
    return cleaned


def _rated(row):
    return str(row.get("imdb_rating") or "").replace(".", "").isdigit()


def _votes(row):
    try:
        return float(str(row.get("imdb_votes") or 0).replace(",", ""))
    except ValueError:
        return 0.0


def load_imdb_ratings(stats):
    """IMDb's own daily ratings export, as {tt_id: (rating, votes)}.

    OMDB lags badly on new Indian releases - it returned nothing for most of
    the list and a stale number for the rest - so IMDb's dataset is the source
    of truth here and OMDB is only a fallback for ids it does not carry yet.
    """
    try:
        res = requests.get(IMDB_RATINGS_URL, timeout=120)
        if not res.ok:
            return {}
        text = gzip.decompress(res.content).decode("utf-8", "replace")
    except Exception:
        return {}
    ratings = {}
    for i, line in enumerate(text.splitlines()):
        if i == 0:
            continue
        parts = line.split("\t")
        if len(parts) >= 3 and parts[0].startswith("tt"):
            ratings[parts[0]] = (parts[1], parts[2])
    stats["ratings_rows"] = len(ratings)
    return ratings


def tmdb_get(path, params, timeout=15):
    if not TMDB_API_KEY:
        return {}
    params = dict(params)
    params["api_key"] = TMDB_API_KEY
    for attempt in range(3):
        try:
            res = requests.get(TMDB + path, params=params, timeout=timeout)
            if res.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            if not res.ok:
                return {}
            return res.json() or {}
        except Exception:
            time.sleep(0.5)
    return {}


# ------------------------------------------------------------------- TMDB ---
def resolve_india_providers(stats):
    providers = dict(FALLBACK_PROVIDERS)
    if not TMDB_API_KEY:
        return providers
    live = {}
    for kind in ("movie", "tv"):
        data = tmdb_get(f"/watch/providers/{kind}", {"watch_region": "IN"})
        for row in data.get("results") or []:
            pid = str(row.get("provider_id") or "")
            name = normalize_platform(row.get("provider_name") or "")
            if pid and name and any(w in name.lower() for w in WANTED_PROVIDER_NAMES):
                live[pid] = name
    if live:
        providers = live
    stats["providers"] = len(providers)
    return providers


def _candidate(row, media, date_field, release_type, platform_hint, basis):
    title = (row.get("title") or row.get("name") or "").strip()
    if len(title) < 2:
        return None
    date = (row.get(date_field) or "")[:10]
    if not date:
        return None
    return {
        "title": title,
        "tmdb_id": row.get("id"),
        "media": media,
        "release_date": date,
        "release_type": release_type,
        "platform_hint": platform_hint,
        "language": LANG_MAP.get(row.get("original_language") or "", ""),
        "synopsis": (row.get("overview") or "").strip(),
        "poster_url": ("https://image.tmdb.org/t/p/w500" + row["poster_path"]) if row.get("poster_path") else "",
        "popularity": float(row.get("popularity") or 0),
        "date_basis": basis,
        "from_news": False,
    }


def _day_slices(windows):
    """Every calendar day the three windows cover, oldest first."""
    day = windows["previous_week"][0]
    last = windows["next_two_weeks"][1]
    while day <= last:
        yield day.strftime("%Y-%m-%d")
        day += timedelta(days=1)


def _collect(path, params, media, date_field, release_type, platform_hint, basis,
             windows, stats, counter):
    """Every row the window matches, swept one release day at a time.

    Membership is decided by the query alone - a single release date plus the
    region - so each day is asked on its own and a day of twenty rows or fewer
    comes back complete in one request, with no ordering to walk past. The walk
    used to page through the whole five-week window sorted by popularity, which
    made a title's presence depend on its popularity rank and on where the page
    boundaries happened to fall between requests.
    """
    sort = "first_air_date.asc" if date_field == "first_air_date" else "primary_release_date.asc"
    out = []
    day_count = 0
    requests_made = 0
    capped = 0
    for day in _day_slices(windows):
        day_count += 1
        page = 1
        while page <= MAX_PAGES_PER_DAY:
            data = tmdb_get(path, dict(params, page=page, include_adult="false",
                                       sort_by=sort,
                                       **{date_field + ".gte": day,
                                          date_field + ".lte": day}))
            requests_made += 1
            stats["discover_requests"] += 1
            rows = data.get("results") or []
            if not rows:
                break
            for row in rows:
                cand = _candidate(row, media, date_field, release_type, platform_hint, basis)
                if not cand:
                    continue
                if not classify_window(cand["release_date"], windows):
                    continue
                out.append(cand)
                stats[counter] += 1
            if page >= int(data.get("total_pages") or 1):
                break
            page += 1
        if page > MAX_PAGES_PER_DAY:
            capped += 1
    if capped:
        stats["day_pages_capped"] += capped
    print(f"[PAGES] {basis}: {day_count} day(s), {requests_made} request(s), "
          f"{len(out)} in window" + (f", {capped} day(s) hit the ceiling" if capped else ""))
    return out


def discover_tmdb(windows, providers, stats):
    """One list per release channel; each day's own date is the window proof."""
    found = []
    provider_ids = "|".join(providers.keys()) if providers else ""

    # Movies arriving on an Indian streaming platform in the window.
    if provider_ids:
        found += _collect("/discover/movie", dict(
            region="IN", with_release_type="4", watch_region="IN",
            with_watch_providers=provider_ids, with_watch_monetization_types="flatrate"),
            "movie", "release_date", "OTT", "", "ott_provider", windows, stats, "tmdb_ott")
    # Same channel, without the provider filter, so a title whose platform
    # listing lags behind its premiere is still found.
    found += _collect("/discover/movie", dict(region="IN", with_release_type="4"),
                      "movie", "release_date", "OTT", "", "ott_india", windows, stats, "tmdb_ott")
    # Theatrical releases in India.
    found += _collect("/discover/movie", dict(region="IN", with_release_type="3|2"),
                      "movie", "release_date", "Theatre", "Theatres", "theatre_india",
                      windows, stats, "tmdb_theatre")
    # The same, asked by country of origin instead of by India release date.
    # TMDB has no India date registered for a good number of Indian films, and
    # the region filter cannot see those at all: 18 titles inside this window
    # were missing for that reason alone.
    found += _collect("/discover/movie", dict(with_origin_country="IN",
                                              with_release_type="3|2"),
                      "movie", "release_date", "Theatre", "Theatres", "theatre_india_origin",
                      windows, stats, "tmdb_theatre")
    # Indian series premiering this week.
    found += _collect("/discover/tv", dict(with_origin_country="IN"),
                      "tv", "first_air_date", "OTT", "", "series_india",
                      windows, stats, "tmdb_tv")
    # Series premiering worldwide on an Indian platform this week.
    if provider_ids:
        found += _collect("/discover/tv", dict(watch_region="IN",
                                               with_watch_providers=provider_ids),
                          "tv", "first_air_date", "OTT", "", "series_provider",
                          windows, stats, "tmdb_tv")
    return found


def enrich(item, stats, ratings):
    """Poster, synopsis, IMDb id and the India platform for one title."""
    if not TMDB_API_KEY or not item.get("tmdb_id") or stats["enriched"] >= MAX_ENRICH:
        return item
    stats["enriched"] += 1
    media = item.get("media") or "movie"
    data = tmdb_get(f"/{media}/{item['tmdb_id']}",
                    {"language": "en-US", "append_to_response": "external_ids,watch/providers,release_dates"})
    if data:
        item["title"] = (data.get("title") or data.get("name") or item["title"]).strip()
        item["synopsis"] = item.get("synopsis") or (data.get("overview") or "").strip()
        if not item.get("poster_url") and data.get("poster_path"):
            item["poster_url"] = "https://image.tmdb.org/t/p/w500" + data["poster_path"]
        item["language"] = item.get("language") or LANG_MAP.get(data.get("original_language") or "", "")
        imdb_id = ((data.get("external_ids") or {}).get("imdb_id") or "").strip()
        if imdb_id:
            item["imdb_url"] = f"https://www.imdb.com/title/{imdb_id}/"
        genres = [g.get("name") for g in (data.get("genres") or []) if g.get("name")]
        if genres:
            item["genre"] = ", ".join(genres[:2])
        in_block = ((data.get("watch/providers") or {}).get("results") or {}).get("IN") or {}
        flat = in_block.get("flatrate") or []
        if flat and item.get("release_type") == "OTT":
            item["platform"] = normalize_platform(flat[0].get("provider_name") or "")
        # The India cinema date, and any platform TMDB names on the digital entry.
        if media == "movie":
            for entry in ((data.get("release_dates") or {}).get("results") or []):
                if entry.get("iso_3166_1") != "IN":
                    continue
                for rel in entry.get("release_dates") or []:
                    day = (rel.get("release_date") or "")[:10]
                    if not day:
                        continue
                    if rel.get("type") in (2, 3) and item.get("release_type") == "OTT":
                        item["theatrical_date"] = day
                    note = normalize_platform(rel.get("note") or "")
                    if rel.get("type") in (4, 6) and note and item.get("platform") in ("", "OTT"):
                        for alias, canonical in PLATFORM_ALIASES.items():
                            if alias in note.lower():
                                item["platform"] = canonical
                                break

    if not item.get("platform"):
        item["platform"] = item.get("platform_hint") or ("Theatres" if item["release_type"] == "Theatre" else "")

    rating, votes = "", ""
    imdb_match = re.search(r"tt\d+", item.get("imdb_url") or "")
    if imdb_match and ratings.get(imdb_match.group(0)):
        rating, votes = ratings[imdb_match.group(0)]
    elif OMDB_API_KEY and imdb_match:
        # Look up by id only. OMDB's title search happily returns a different
        # film with the same name, which is how a 1991 film's rating ended up
        # on a 2026 premiere.
        try:
            omdb = requests.get("https://www.omdbapi.com/",
                                params={"apikey": OMDB_API_KEY, "i": imdb_match.group(0)},
                                timeout=10).json()
            if omdb.get("Response") == "True":
                if omdb.get("imdbRating") not in (None, "", "N/A"):
                    rating = omdb["imdbRating"].strip()
                if omdb.get("imdbVotes") not in (None, "", "N/A"):
                    votes = omdb["imdbVotes"].strip().replace(",", "")
                if not item.get("poster_url") and omdb.get("Poster") not in (None, "", "N/A"):
                    item["poster_url"] = omdb["Poster"].strip()
        except Exception:
            pass
    item["imdb_rating"] = rating
    item["imdb_votes"] = votes
    if not rating:
        stats["missing_rating"] += 1
    if not item.get("poster_url"):
        stats["missing_poster"] += 1
    return item


# ------------------------------------------------------------------- news ---
def _feed(url):
    try:
        res = requests.get(url, timeout=12, headers=HEADERS)
        if not res.ok:
            return []
        root = ET.fromstring(res.content)
    except Exception:
        return []
    out = []
    for item in root.findall(".//item")[:40]:
        title = html.unescape((item.findtext("title") or "").strip())
        desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
        source = (item.findtext("source") or "").strip()
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].strip()
        elif " - " in title and len(title.rsplit(" - ", 1)[1]) <= 24:
            title = title.rsplit(" - ", 1)[0].strip()
        out.append({"title": title, "desc": html.unescape(re.sub(r"\s+", " ", desc)).strip(),
                    "pub": item.findtext("pubDate") or ""})
    return out


def _pub_date(raw):
    try:
        from email.utils import parsedate_to_datetime
        return parsedate_to_datetime(raw).astimezone(IST).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _week_from_headline(text):
    m = re.search(r"\(\s*([A-Za-z]{3,9})\.?\s*(\d{1,2})\s*(?:-|–|—|to)\s*"
                  r"(?:([A-Za-z]{3,9})\.?\s*)?(\d{1,2})\s*,?\s*(\d{4})?\s*\)", text)
    if not m:
        return None
    month = None
    token = m.group(1).lower().rstrip(".")
    for name, num in MONTHS.items():
        if name.startswith(token) or token.startswith(name[:3]):
            month = num
            break
    if not month:
        return None
    year = int(m.group(5)) if m.group(5) else datetime.now(IST).year
    try:
        return datetime(year, month, int(m.group(2)), tzinfo=IST).strftime("%Y-%m-%d")
    except ValueError:
        return None


def _clean_title(chunk):
    c = chunk.strip(" .'\"“”‘’*")
    c = re.sub(r"^(watch|streaming|stream|now)\s+", "", c, flags=re.I)
    c = re.sub(r"\s+(on|via)\s+\S+.*$", "", c, flags=re.I)
    c = re.sub(r"\s+(OTT|release date|release|review|trailer|teaser).*$", "", c, flags=re.I)
    if not (3 <= len(c) <= 55) or len(c.split()) > 6:
        return ""
    if re.search(r"\d", c) or re.search(r"[()\[\]]", c) or "'s " in c + " ":
        return ""
    words = re.findall(r"[A-Za-z']+", c.lower())
    if not words or any(w in NEWS_STOPWORDS for w in words):
        return ""
    return c


def headline_titles(headline):
    """Titles named in a roundup headline, plus the single title of a
    'X OTT release date confirmed' story."""
    found = []
    single = re.match(r"^(.{3,60}?)\s+(?:OTT|digital|streaming)\s+release", headline, re.I)
    if single:
        cand = _clean_title(single.group(1))
        if cand:
            found.append(cand)
    if found:
        return found
    if ":" in headline:
        tail = headline.split(":")[-1]
        tail = re.sub(r"\s+and\s+more\s*$", "", tail, flags=re.I)
        for chunk in re.split(r",|\band\b|&", tail):
            cand = _clean_title(chunk)
            if cand and cand not in found:
                found.append(cand)
    return found


def fetch_news_candidates(windows, stats, known_keys):
    """News roundups name the premieres TMDB has not dated yet."""
    if not TMDB_API_KEY:
        return []
    feeds = ["https://news.google.com/rss/search?q=" + quote_plus(q) + "&hl=en-IN&gl=IN&ceid=IN:en"
             for q in NEWS_QUERIES]
    feeds.append("https://www.bing.com/news/search?q=" + quote_plus("new OTT releases this week India") + "&format=rss")
    seen, pairs = set(), []
    for url in feeds:
        for row in _feed(url):
            stats["news_headlines"] += 1
            headline = row["title"]
            if not re.search(r"\b(ott|streaming|premiere|netflix|prime video|jiohotstar|zee5|sonyliv|apple tv)\b",
                             headline, re.I):
                continue
            week_date = _week_from_headline(headline)
            win = classify_window(week_date, windows) if week_date else ""
            if not win:
                win = classify_window(_pub_date(row.get("pub")), windows)
            if not win:
                # A roundup from an older week is not evidence of a premiere
                # this week. The old fallback to current_week is what kept
                # already-released titles on the list for weeks.
                continue
            for cand in headline_titles(headline):
                key = norm_key(cand)
                if key and key not in seen:
                    seen.add(key)
                    pairs.append((cand, win))

    out = []
    for cand, win in pairs[:40]:
        if norm_key(cand) in known_keys:
            continue
        res = tmdb_get("/search/multi", {"query": cand, "include_adult": "false", "region": "IN"})
        rows = [r for r in (res.get("results") or []) if r.get("media_type") in ("movie", "tv")]
        best = next((r for r in rows if norm_key(r.get("title") or r.get("name")) == norm_key(cand)), None)
        if not best:
            continue
        lang = best.get("original_language") or ""
        countries = best.get("origin_country") or []
        if lang not in LANG_MAP:
            continue
        if lang not in INDIAN_LANGS.split("|") and lang != "en" and "IN" not in countries:
            continue
        media = best["media_type"]
        date = (best.get("release_date") or best.get("first_air_date") or "")[:10]
        date_win = classify_window(date, windows)
        if date and not date_win:
            # TMDB knows a real date and it is outside these windows, so the
            # title is already out or not out yet; a news mention does not move
            # it into this week.
            continue
        item_win = date_win or win
        out.append({
            "title": (best.get("title") or best.get("name") or cand).strip(),
            "tmdb_id": best.get("id"),
            "media": media,
            "release_date": date if date_win else "",
            "release_type": "OTT",
            "platform_hint": "",
            "language": LANG_MAP.get(lang, ""),
            "synopsis": (best.get("overview") or "").strip(),
            "poster_url": ("https://image.tmdb.org/t/p/w500" + best["poster_path"]) if best.get("poster_path") else "",
            "popularity": float(best.get("popularity") or 0),
            "date_basis": "ott_confirmed" if date_win else "week",
            "from_news": True,
            "window": item_win,
        })
        stats["news_titles"] += 1
    return out


# ------------------------------------------------------------------ build ---
def merge_sources(tmdb_items, news_items, windows):
    merged = {}
    for item in tmdb_items + news_items:
        key = norm_key(item.get("title"))
        if not key:
            continue
        item["window"] = item.get("window") or classify_window(item.get("release_date"), windows)
        if key not in merged:
            merged[key] = dict(item)
            continue
        kept = merged[key]
        if not kept.get("release_date") and item.get("release_date"):
            kept["release_date"] = item["release_date"]
            kept["date_basis"] = item["date_basis"]
            kept["window"] = item["window"] or kept["window"]
        if kept.get("date_basis") == "week" and item.get("date_basis") != "week":
            kept["release_date"] = item["release_date"]
            kept["date_basis"] = item["date_basis"]
            kept["window"] = item["window"] or kept["window"]
        for field in ("poster_url", "synopsis", "language", "platform_hint", "imdb_url"):
            if not kept.get(field) and item.get(field):
                kept[field] = item[field]
        kept["popularity"] = max(float(kept.get("popularity") or 0), float(item.get("popularity") or 0))
        kept["from_news"] = bool(kept.get("from_news") or item.get("from_news"))
    return list(merged.values())


def final_row(item):
    is_ott = item.get("release_type") == "OTT"
    date = item.get("release_date") or ""
    return {
        "title": item.get("title") or "",
        "release_date": date,
        "release_type": "OTT" if is_ott else "Theatre",
        "platform": item.get("platform") or ("" if is_ott else "Theatres"),
        "format": "Web Series" if item.get("media") == "tv" else "Movie",
        "language": item.get("language") or "",
        "genre": item.get("genre") or "",
        "synopsis": (item.get("synopsis") or "").strip(),
        "poster_url": item.get("poster_url") or "",
        "imdb_rating": item.get("imdb_rating") or "",
        "imdb_votes": item.get("imdb_votes") or "",
        "imdb_url": item.get("imdb_url") or "",
        "ott_date": date if is_ott else "",
        "theatrical_date": (item.get("theatrical_date") or "") if is_ott else date,
        "date_basis": item.get("date_basis") or "",
        "is_fresh_ott": is_ott,
        "source": "news" if item.get("date_basis") == "week" else "tmdb",
    }


def main():
    stats = {
        "tmdb_ott": 0, "tmdb_theatre": 0, "tmdb_tv": 0,
        "news_headlines": 0, "news_titles": 0,
        "enriched": 0, "missing_poster": 0, "missing_rating": 0, "providers": 0,
        "discover_requests": 0, "day_pages_capped": 0,
    }
    if not TMDB_API_KEY:
        print("[FATAL] TMDB_API_KEY is not set; refusing to publish an empty radar.")
        return 1

    windows = get_friday_windows()
    providers = resolve_india_providers(stats)
    tmdb_items = discover_tmdb(windows, providers, stats)
    known = {norm_key(i.get("title")) for i in tmdb_items}
    news_items = fetch_news_candidates(windows, stats, known)
    items = merge_sources(tmdb_items, news_items, windows)
    items.sort(key=lambda z: float(z.get("popularity") or 0), reverse=True)

    ratings = load_imdb_ratings(stats)
    for item in items:
        enrich(item, stats, ratings)
        if not item.get("genre"):
            item["genre"] = "Drama"

    rows = {"previous_week": [], "current_week": [], "next_two_weeks": []}
    for item in items:
        win = item.get("window") or classify_window(item.get("release_date"), windows)
        if win not in rows:
            continue
        rows[win].append(final_row(item))

    oldest = windows["previous_week"][0]
    for win in rows:
        # Anything released before the first window is not part of a radar of
        # what is out now and next.
        rows[win] = [r for r in rows[win]
                     if not r["release_date"]
                     or (parse_iso(r["release_date"]) or oldest) >= oldest]
        rows[win].sort(key=lambda z: (0 if _rated(z) else 1,
                                      -float(z["imdb_rating"] or 0),
                                      -_votes(z),
                                      z["release_date"] or "9999-12-31"))
        rows[win] = rows[win][:MAX_PER_WINDOW]

    total = sum(len(v) for v in rows.values())
    if total < MIN_TOTAL_ITEMS:
        print(f"[FATAL] only {total} titles found (stats={stats}); keeping the previous releases.json.")
        return 1

    stats["counts"] = {k: len(v) for k, v in rows.items()}
    output = {
        "updated_at_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "date_ranges": {k: f"{v[0]:%d %b}–{v[1]:%d %b}" for k, v in windows.items()},
        "diagnostics": stats,
        "windows": rows,
    }
    with open("releases.json", "w", encoding="utf-8") as fh:
        json.dump(output, fh, ensure_ascii=False, indent=2)
    print(f"[DIAG] stats={stats} total={total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
