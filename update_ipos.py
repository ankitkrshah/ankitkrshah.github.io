import difflib
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

DATA_PATH = "data/ipos.json"
IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}

# Free public GMP + subscription pages. The slug is derived from the IPO name,
# so new IPOs are picked up automatically. Add an entry here only when a page
# lives at a different URL, or set "source_url" on that IPO in data/ipos.json.
SOURCE_URL = "https://ipomaster.net/ipo/{slug}-ipo/gmp"
SOURCE_OVERRIDES = {}

# Verdict tiers. Scores are a 0-10 quality score rescaled over the criteria that
# actually have data, so a missing input is never scored as a bad one.
YES_AT = 6.5      # 6.5 and above  -> YES (APPLY)
WATCH_AT = 4.5    # 4.5 to 6.49    -> WATCH
# below 4.5 -> NO (AVOID)

# A verdict needs this much evidence behind it, otherwise the card says
# AWAITING DATA instead of guessing.
MIN_CRITERIA = 2
MIN_WEIGHT = 3.0
# ...and at least one company-level fact. A subscription book or a GMP on its
# own is not a rating: day-1/2 books are thin by nature and GMP is unofficial.
# Without a listing-day input the card shows the live numbers and no verdict.
MIN_LISTING_CRITERIA = 1

# (key, label, weight, when the input becomes available)
CRITERIA = [
    ("gmp", "GMP cushion", 2.5, "live"),
    ("subscription", "Subscription demand", 2.5, "live"),
    ("pe", "Valuation (P/E)", 1.5, "listing"),
    ("structure", "Issue structure (fresh vs OFS)", 1.0, "listing"),
    ("roe", "Return ratios (RoE)", 0.75, "listing"),
    ("promoter", "Promoter holding after issue", 0.75, "listing"),
    ("de", "Balance sheet (D/E)", 0.5, "listing"),
    ("size", "Issue size", 0.5, "listing"),
]


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def url_slug(name: str) -> str:
    """'Sagar Defence Engineering' -> 'sagar-defence-engineering' (keeps hyphens)."""
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")


def fetch_html(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def extract_live_metrics(html: str) -> dict:
    """Return only the metrics actually found on the page. Missing keys = unknown."""
    out = {}
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    m_gmp = re.search(r"GMP(?:\s+is)?\s*₹\s*([0-9]+(?:\.[0-9]+)?)\s*\(\+?(-?[0-9]+(?:\.[0-9]+)?)%", text, re.I)
    if m_gmp:
        out["gmp_rs"] = float(m_gmp.group(1))
        out["gmp_pct"] = float(m_gmp.group(2))
    m_sub = re.search(r"Total\s+([0-9]+(?:\.[0-9]+)?)\s*[x×]", text, re.I)
    if m_sub:
        out["subscription"] = float(m_sub.group(1))
    return out


def live_metrics_for(item: dict) -> dict:
    slug = slugify(item.get("name", ""))
    url = (item.get("source_url") or SOURCE_OVERRIDES.get(slug)
           or SOURCE_URL.format(slug=url_slug(item.get("name", ""))))
    try:
        metrics = extract_live_metrics(fetch_html(url))
        print(f"[LIVE] {item.get('name')}: {metrics or 'no metrics on page'}")
        return metrics
    except Exception as exc:
        print(f"[WARN] Live fetch failed for {item.get('name')} ({url}): {exc}")
        return {}


UNKNOWN_TOKENS = {"", "-", "—", "–", "n/a", "na", "tbd", "none", "null"}


def num(value):
    """A real number, or None when the field carries no usable value (TBD / N/A / blank)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.lower() in UNKNOWN_TOKENS:
        return None
    match = re.search(r"(-?[0-9]+(?:\.[0-9]+)?)", text)
    return float(match.group(1)) if match else None


# Each scorer returns the share of that criterion's weight earned (0.0-1.0),
# or None when the input is not available.

def band_gmp(v):
    if v is None:
        return None
    if v >= 40:
        return 1.00
    if v >= 25:
        return 0.83
    if v >= 10:
        return 0.67
    if v > 0:
        return 0.27
    return 0.00


def band_subscription(v):
    if v is None:
        return None
    if v >= 50:
        return 1.00
    if v >= 15:
        return 0.88
    if v >= 5:
        return 0.68
    if v >= 2:
        return 0.40
    if v >= 1:
        return 0.20
    return 0.00


def band_pe(v):
    if v is None:
        return None
    if v <= 20:
        return 1.00
    if v <= 35:
        return 0.80
    if v <= 50:
        return 0.60
    if v <= 70:
        return 0.30
    return 0.10


def band_roe(v):
    if v is None:
        return None
    if v >= 25:
        return 1.00
    if v >= 15:
        return 0.75
    if v >= 8:
        return 0.40
    return 0.15


def band_de(v):
    if v is None:
        return None
    if v <= 0.5:
        return 1.00
    if v <= 1.0:
        return 0.60
    return 0.25


def band_structure(share):
    if share is None:
        return None
    if share >= 0.8:
        return 1.00
    if share >= 0.5:
        return 0.75
    if share >= 0.2:
        return 0.50
    return 0.20


def band_promoter(post_pct):
    if post_pct is None:
        return None
    if post_pct >= 60:
        return 1.00
    if post_pct >= 40:
        return 0.65
    return 0.30


def band_size(cr):
    if cr is None or cr <= 0:
        return None
    if cr >= 1000:
        return 1.00
    if cr >= 300:
        return 0.70
    if cr >= 100:
        return 0.50
    return 0.30


def fresh_share(item):
    fresh = num(item.get("fresh_cr"))
    ofs = num(item.get("ofs_cr"))
    if fresh is None or ofs is None:
        return None
    total = fresh + ofs
    if total <= 0:
        return None
    return fresh / total


def fmt_value(key, value, item):
    if value is None:
        return "—"
    if key == "gmp":
        return f"+{value:g}%"
    if key == "subscription":
        return f"{value:g}×"
    if key == "pe":
        return f"{value:g}×"
    if key == "roe":
        return f"{value:g}%"
    if key == "de":
        return f"{value:g}×"
    if key == "structure":
        return f"{value * 100:.0f}% fresh"
    if key == "promoter":
        return f"{value:g}%"
    if key == "size":
        return f"₹{value:g} Cr"
    return str(value)


def evaluate(item: dict) -> dict:
    """Score an IPO on the criteria that actually have data.

    Returns score / verdict / basis plus the breakdown, so the page can say
    exactly which inputs carried the call.
    """
    values = {
        "gmp": num(item.get("gmp_pct")),
        "subscription": num(item.get("subscription")),
        "pe": num(item.get("pe")),
        "structure": fresh_share(item),
        "roe": num(item.get("roe")),
        "promoter": num(item.get("promoter_post")),
        "de": num(item.get("de")),
        "size": num(item.get("issue_size_cr")),
    }
    scorers = {
        "gmp": band_gmp,
        "subscription": band_subscription,
        "pe": band_pe,
        "structure": band_structure,
        "roe": band_roe,
        "promoter": band_promoter,
        "de": band_de,
        "size": band_size,
    }

    breakdown, missing, basis_fields = [], [], []
    earned = available = 0.0
    listing_known = 0
    for key, label, weight, stage in CRITERIA:
        value = values.get(key)
        share = scorers[key](value)
        if share is None:
            missing.append(label)
            breakdown.append({"key": key, "label": label, "value": "—", "earned": None,
                              "weight": weight, "stage": stage})
            continue
        earned += weight * share
        available += weight
        if stage == "listing":
            listing_known += 1
        basis_fields.append(label)
        breakdown.append({"key": key, "label": label, "value": fmt_value(key, value, item),
                          "earned": round(weight * share, 2), "weight": weight, "stage": stage})

    known = len(basis_fields)
    has_market = values["gmp"] is not None or values["subscription"] is not None
    # "Preliminary" is about whether bidding has actually started, not about
    # whether some live field happens to be populated: an Upcoming IPO can carry
    # an unofficial GMP before its book opens, and that is still a day-one read.
    book_open = item.get("status") in ("Live", "Closing Today")
    if not book_open:
        basis, basis_reason = "preliminary", "Bidding has not opened yet"
    elif not has_market:
        basis, basis_reason = "preliminary", "No GMP or subscription yet"
    else:
        basis, basis_reason = "live", None

    if item.get("status") == "Closed":
        # Past IPOs keep the same rules; the verdict reads CLOSED.
        if known < MIN_CRITERIA or available < MIN_WEIGHT or listing_known < MIN_LISTING_CRITERIA:
            return {"score": "—", "verdict": "CLOSED", "data_quality": "closed", "basis": "closed", "basis_reason": None,
                    "basis_fields": basis_fields, "missing": missing, "breakdown": breakdown}
        score = round(min(10.0, max(1.0, 10.0 * earned / available)), 1)
        return {"score": f"{score}/10", "verdict": "CLOSED", "data_quality": "closed", "basis": "closed", "basis_reason": None,
                "basis_fields": basis_fields, "missing": missing, "breakdown": breakdown}

    # An auto-discovered issue has no researched company facts yet, so it needs
    # two listing-stage inputs, not one: otherwise a GMP plus the issue size
    # alone would produce a confident-looking verdict about a company nobody
    # has read the RHP of.
    min_listing = 2 if item.get("research") == "auto" else MIN_LISTING_CRITERIA
    if item.get("research") == "auto" and basis_reason is None:
        basis_reason = "Auto-discovered; company financials not researched yet"
    if known < MIN_CRITERIA or available < MIN_WEIGHT or listing_known < min_listing:
        return {"score": None, "verdict": "AWAITING DATA", "data_quality": "insufficient", "basis": "none", "basis_reason": basis_reason,
                "basis_fields": basis_fields, "missing": missing, "breakdown": breakdown}

    score = round(min(10.0, max(1.0, 10.0 * earned / available)), 1)
    if score >= YES_AT:
        verdict = "YES (APPLY)"
    elif score >= WATCH_AT:
        verdict = "WATCH"
    else:
        verdict = "NO (AVOID)"

    return {
        "score": f"{score}/10",
        "verdict": verdict,
        "data_quality": "full" if known == len(CRITERIA) else "partial",
        "basis": basis,
        "basis_reason": basis_reason,
        "basis_fields": basis_fields,
        "missing": missing,
        "breakdown": breakdown,
    }


# ---------------------------------------------------------------------------
# Discovery.
#
# This script used to only refresh the entries already sitting in
# data/ipos.json: it classified their status, pulled live GMP/subscription and
# re-scored them. Nothing in it could ever ADD an issue, so an IPO announced
# after the file was last edited by hand could never appear however long it
# ran. That is how the page ended up showing one upcoming issue while the
# exchange had four.
#
# These two feeds are the source of truth for "what exists":
#   * NSE's own upcoming-issues API - authoritative price band, dates, issue
#     type (fresh vs OFS) and SME/mainboard for what is about to open.
#   * investorgain's live IPO table - mainboard and SME, open, closed and
#     listed, which is the only one of the two that carries the closed side.
# Every issue they list that is not already in the file is added, then scored
# like everything else. An auto-added issue carries research="auto" and gets
# no verdict until someone adds the RHP figures, because a GMP alone is not a
# rating.
IG_URL = "https://www.investorgain.com/report/ipo-gmp-live/331/"
NSE_UPCOMING_URL = "https://www.nseindia.com/api/all-upcoming-issues?category=ipo"
NSE_REFERER = "https://www.nseindia.com/market-data/all-upcoming-issues-ipo"
KEEP_CLOSED_DAYS = 14
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun",
          "jul", "aug", "sep", "oct", "nov", "dec"]


def http_get(url, accept="text/html", referer=None, timeout=20):
    headers = dict(HEADERS)
    headers["Accept"] = accept
    headers["Accept-Language"] = "en-IN,en;q=0.9"
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def plain_text(html):
    html = re.sub(r"<(script|style).*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    html = (html.replace("&#8377;", "\u20b9").replace("&amp;", "&")
                .replace("&#160;", " ").replace("&nbsp;", " "))
    return re.sub(r"\s+", " ", html).strip()


def cf_decode(hexstr):
    """investorgain hides the listing price behind Cloudflare email obfuscation."""
    try:
        raw = bytes.fromhex(hexstr)
        return "".join(chr(b ^ raw[0]) for b in raw[1:])
    except Exception:
        return ""


def name_key(name):
    n = (name or "").lower()
    n = re.sub(r"\b(ipo|limited|ltd|invit|trust|the)\b", " ", n)
    return re.sub(r"[^a-z0-9]", "", n)


def same_ipo(a, b):
    """'Eco Fuel Systems' and 'Ecofuel Systems India' are the same issue."""
    ka, kb = name_key(a), name_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    if min(len(ka), len(kb)) >= 8 and (ka.startswith(kb) or kb.startswith(ka)):
        return True
    return difflib.SequenceMatcher(None, ka, kb).ratio() >= 0.9


def loose_num(text):
    return num((text or "").replace(",", ""))


def tidy_num(value):
    """141.0 -> 141, so the file keeps reading like it did when it was hand-edited."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def short_date(text, today):
    """'28-Dec' -> '2026-12-28'.

    The table gives a day and a month, and only sometimes a year, so the year has
    to be inferred. The occurrence nearest to today wins: the table lists issues
    that closed last week alongside issues opening next week, so the nearest
    reading of that day/month is the one the row means. An explicit year in the
    cell is always used as written.

    Reading it as "this year, else next year" - the previous rule - put every
    December row into the following December the moment the calendar turned to
    January, so issues that had already closed were stamped with a future date.
    """
    m = re.match(r"\s*(\d{1,2})[-\s]([A-Za-z]{3})(?:[-\s](\d{4}|\d{2}))?", text or "")
    if not m or m.group(2).lower() not in MONTHS:
        return None
    day, mon = int(m.group(1)), MONTHS.index(m.group(2).lower()) + 1
    if m.group(3):
        year = int(m.group(3))
        if year < 100:
            year += 2000
        try:
            return date(year, mon, day).isoformat()
        except ValueError:
            return None
    best = None
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            d = date(year, mon, day)
        except ValueError:
            continue
        # Nearest to today; on an exact tie the later date wins, since an issue
        # is announced ahead of its dates rather than after them.
        key = (abs((d - today).days), -d.toordinal())
        if best is None or key < best[0]:
            best = (key, d)
    return best[1].isoformat() if best else None


def iso_date(text):
    m = re.match(r"\s*(\d{1,2})-([A-Za-z]{3})-(\d{4})", text or "")
    if not m or m.group(2).lower() not in MONTHS:
        return None
    try:
        return date(int(m.group(3)), MONTHS.index(m.group(2).lower()) + 1,
                    int(m.group(1))).isoformat()
    except ValueError:
        return None


def parse_investorgain(html, today):
    out = []
    for row in re.findall(r"<tr[^>]*>.*?</tr>", html, re.S):
        if "tbody-repeated-header" in row or "<th" in row:
            continue
        cells = re.findall(r'<td[^>]*data-label="[^"]*"[^>]*>(.*?)</td>', row, re.S)
        if len(cells) < 10:
            continue
        name_cell = cells[0]
        title = re.search(r'title="([^"]+)"', name_cell)
        name = (title.group(1) if title else plain_text(name_cell)).strip()
        if not name:
            continue
        badges = [plain_text(b) for b in
                  re.findall(r'<span class="badge[^"]*">(.*?)</span>', name_cell, re.S)]
        cf = re.search(r'data-cfemail="([0-9a-f]+)"', name_cell)
        listing_price = None
        if cf:
            m = re.search(r"L@\s*([0-9]+(?:\.[0-9]+)?)", cf_decode(cf.group(1)))
            if m:
                listing_price = float(m.group(1))
        gain = re.search(r"\((-?[0-9]+(?:\.[0-9]+)?)%\)", plain_text(name_cell))

        def cell(i):
            return plain_text(cells[i]) if i < len(cells) else ""

        out.append({
            "name": name,
            "sme": any("SME" in b for b in badges),
            "upcoming": any(b in ("U", "O", "CT") for b in badges),
            "listing_price": listing_price,
            "listing_gain": float(gain.group(1)) if gain else None,
            "subscription": loose_num(cell(2)),
            "price": loose_num(cell(3)),
            "issue_size_cr": loose_num(cell(4)),
            "lot_size": loose_num(cell(5)),
            "open_date": short_date(cell(6), today),
            "close_date": short_date(cell(7), today),
            "listing_date": short_date(cell(9), today),
            "sources": ["investorgain"],
        })
    return out


def parse_nse(txt, today):
    out = []
    for d in json.loads(txt):
        band = re.search(
            r"([0-9]+(?:\.[0-9]+)?)\s*(?:to|\u2013|-)\s*(?:Rs\.?\s*)?([0-9]+(?:\.[0-9]+)?)",
            d.get("issuePrice") or "")
        # The exchange feed carries the legal name ("Oswal Cables Limited");
        # the page and the GMP-page slug both use the trading name.
        company = re.sub(r"\s+(limited|ltd)\.?$", "", (d.get("companyName") or "").strip(),
                         flags=re.I)
        out.append({
            "name": company,
            "sme": (d.get("segment") or d.get("series") or "").strip().upper() == "SME",
            "upcoming": True,
            "price_min": float(band.group(1)) if band else None,
            "price_max": float(band.group(2)) if band else None,
            "issue_type": (d.get("issueType") or "").strip() or None,
            "open_date": iso_date(d.get("issueStartDate")),
            "close_date": iso_date(d.get("issueEndDate")),
            "lot_size": None,
            "issue_size_cr": None,
            "listing_date": None,
            "listing_price": None,
            "listing_gain": None,
            "subscription": None,
            "sources": ["NSE"],
        })
    return out


def discover(existing, today):
    """Return (new_items, expected_names, problems, feed_records).

    feed_records is everything the sources listed this run, in the file or not,
    so main() can refresh the stored dates from the same place the completeness
    check reads them.
    """
    records, problems = [], []
    try:
        nse = parse_nse(http_get(NSE_UPCOMING_URL, accept="application/json",
                                 referer=NSE_REFERER), today)
        records += nse
        print(f"[DISCOVER] NSE upcoming-issues API: {len(nse)} issues")
    except Exception as exc:
        problems.append(f"NSE upcoming-issues API: {exc}")
        print(f"[WARN] NSE upcoming-issues API unavailable: {exc}")
    try:
        ig = parse_investorgain(http_get(IG_URL), today)
        records += ig
        print(f"[DISCOVER] investorgain live table: {len(ig)} issues")
    except Exception as exc:
        problems.append(f"investorgain live table: {exc}")
        print(f"[WARN] investorgain live table unavailable: {exc}")

    if not records:
        print("[ERROR] Every discovery source failed, so nothing new can be seen. "
              "Refusing to publish a file that is only as complete as the last hand edit.")
        sys.exit(1)

    cutoff = (today - timedelta(days=KEEP_CLOSED_DAYS)).isoformat()

    # Everything the feeds list inside the retention window is what the file has
    # to contain afterwards, whether it was already there or is new. That makes
    # the completeness check at the end a real assertion rather than a check on
    # the items this particular run happened to add.
    expected = []
    for rec in records:
        if not rec.get("name") or not (rec.get("open_date") or rec.get("close_date")):
            continue
        # Judge the window on the latest date the feed gives. A row that carries
        # an open date but no close date would otherwise be demanded long after
        # it finished, while the retention pass below drops it as closed.
        last_d = rec.get("close_date") or rec.get("open_date")
        if last_d and last_d < cutoff:
            continue
        if not any(same_ipo(rec["name"], e) for e in expected):
            expected.append(rec["name"])

    known = [i.get("name", "") for i in existing]
    merged = []
    for rec in records:
        if not rec.get("name"):
            continue
        if any(same_ipo(rec["name"], k) for k in known):
            continue
        twin = next((m for m in merged if same_ipo(rec["name"], m["name"])), None)
        if twin is None:
            merged.append(dict(rec))
            continue
        for key in ("price_min", "price_max", "lot_size", "issue_size_cr", "open_date",
                    "close_date", "listing_date", "listing_price", "listing_gain",
                    "subscription", "issue_type"):
            if twin.get(key) in (None, "") and rec.get(key) not in (None, ""):
                twin[key] = rec[key]
        if rec.get("sme"):
            twin["sme"] = True
        twin["sources"] = sorted(set(twin.get("sources") or []) | set(rec.get("sources") or []))

    new_items = []
    for rec in merged:
        open_d, close_d = rec.get("open_date"), rec.get("close_date")
        if not (open_d or close_d):
            print(f"[WARN] {rec['name']}: no dates on the feed, skipped")
            continue
        if close_d and close_d < cutoff:
            continue
        src = " + ".join(rec.get("sources") or [])
        gain = rec.get("listing_gain")
        new_items.append({
            "name": rec["name"],
            "type": "SME" if rec.get("sme") else "Mainboard",
            "status": None,
            "open_date": open_d,
            "close_date": close_d,
            "listing_date": rec.get("listing_date"),
            "price_min": tidy_num(rec.get("price_min")),
            "price_max": tidy_num(rec.get("price_max") or rec.get("price")),
            "lot_size": tidy_num(rec.get("lot_size")),
            "issue_size_cr": tidy_num(rec.get("issue_size_cr")),
            "fresh_cr": None,
            "ofs_cr": None,
            "rev_fy25": "TBD",
            "rev_fy26": "TBD",
            "pat_fy25": "TBD",
            "pat_fy26": "TBD",
            "pe": "TBD",
            "roe": "TBD",
            "roce": "TBD",
            "de": "TBD",
            "promoter_pre": "TBD",
            "promoter_post": "TBD",
            "subscription": rec.get("subscription"),
            "gmp_rs": None,
            "gmp_pct": None,
            "verdict": None,
            "confidence": "N/A",
            "notes": (f"Added automatically from {src} on {today.isoformat()}. "
                      f"Price band, lot, dates and issue size are the published figures; "
                      f"the company financials behind a score have not been researched "
                      f"yet, so this card carries no verdict until they are."),
            "score": None,
            "metrics_source": None,
            "data_quality": None,
            "missing": [],
            "basis": None,
            "basis_fields": [],
            "breakdown": [],
            "listing_price": tidy_num(rec.get("listing_price")),
            "listing_gain": f"{gain:+.1f}%" if gain is not None else None,
            "data_source": f"{src} ({today.isoformat()})",
            "research": "auto",
        })
    return new_items, expected, problems, records


def apply_feed_dates(items, feed):
    """Take open/close dates from the feeds for issues already in the file.

    The retention pass below decides what to drop from the stored dates, while
    the completeness gate decides what must be present from the feed's dates.
    When the two disagree - a source revises a date by a day, say - the file
    drops an issue at the window edge that the gate still expects, and the run
    fails on a disagreement between two copies of the same fact rather than on
    anything missing. Keeping the stored copy in step with the source removes
    that whole class of failure, and keeps the dates the page shows right.
    """
    moved = []
    for item in items:
        rec = next((r for r in feed
                    if r.get("name") and same_ipo(r["name"], item.get("name", ""))), None)
        if rec is None:
            continue
        for key in ("open_date", "close_date"):
            fresh = rec.get(key)
            if fresh and fresh != item.get(key):
                moved.append((item.get("name", ""), key, item.get(key), fresh))
                item[key] = fresh
    for name, key, old, new in moved:
        print(f"[DATE] {name}: {key} {old} -> {new} (per the source)")
    return moved


def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Missing {DATA_PATH}")

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Snapshot before anything mutates the loaded items (they are updated in
    # place), so the "did anything change?" test below compares real values.
    previous_items = json.loads(json.dumps(data.get("ipos", [])))

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    cutoff_14d = (now_ist - timedelta(days=14)).strftime("%Y-%m-%d")

    # Anything the feeds list that the file has never seen is added before
    # the status/enrichment pass, so a newly announced issue appears the same
    # hour rather than whenever someone next edits the file by hand.
    discovered, expected, problems, feed = discover(data.get("ipos", []), now_ist.date())
    # Before anything reads the dates: the sources own them, and the gate below
    # has to be judging the same dates the retention pass judges.
    apply_feed_dates(data.get("ipos", []), feed)
    if problems:
        print(f"[WARN] {len(problems)} discovery source(s) unavailable this run: "
              + "; ".join(problems))
    if discovered:
        data.setdefault("ipos", []).extend(discovered)
        print(f"[DISCOVER] added {len(discovered)}: "
              + ", ".join(i["name"] for i in discovered))

    kept = []
    dropped = 0
    for item in data.get("ipos", []):
        # Status classification. The dates decide, and nothing else does: a row
        # whose close date has passed is Closed whether or not a listing price
        # has been scraped yet, so a gap in the feed cannot leave a finished
        # issue sitting in Upcoming. Every branch that has dates sets a status,
        # so a row can never keep a stage its dates no longer support.
        open_d = item.get("open_date") or ""
        close_d = item.get("close_date") or ""
        if close_d and close_d < today_str:
            item["status"] = "Closed"
        elif close_d == today_str:
            item["status"] = "Closing Today"
        elif open_d and today_str < open_d:
            item["status"] = "Upcoming"
        elif open_d and open_d <= today_str:
            item["status"] = "Live"
        elif close_d and close_d > today_str:
            item["status"] = "Upcoming"          # announced, opening date not out yet
        else:
            # No usable dates at all: keep what the file says rather than
            # inventing a stage. The completeness gate below still applies.
            item["status"] = item.get("status") or "Upcoming"

        if item["status"] == "Closed" and close_d < cutoff_14d:
            continue
        # Leftovers from the retired calendar scraper: duplicated, dataless cards.
        if item.get("status") == "Archived":
            dropped += 1
            continue

        # Live subscription / GMP for everything still open. Fields we could not
        # verify are cleared to null so a stale 0 never looks like real data.
        if item["status"] != "Closed":
            metrics = live_metrics_for(item)
            for key in ("subscription", "gmp_rs", "gmp_pct"):
                item[key] = metrics.get(key)
            item["metrics_source"] = "ipomaster.net" if metrics else None
            time.sleep(0.6)

        item.update(evaluate(item))
        kept.append(item)

    rank = {"Closing Today": 0, "Live": 1, "Upcoming": 2}
    open_items = [i for i in kept if i.get("status") != "Closed"]
    closed_items = [i for i in kept if i.get("status") == "Closed"]
    open_items.sort(key=lambda x: (rank.get(x.get("status"), 9), -float(x.get("subscription") or 0)))
    # Closed IPOs read newest-first, so the list opens on what just finished.
    closed_items.sort(key=lambda x: (x.get("close_date") or ""), reverse=True)
    kept = open_items + closed_items

    # Prove the file is complete before publishing it: every issue the feeds
    # listed inside the retention window must be in the output. A gap means
    # discovery dropped something, and publishing a subset is the exact bug
    # this gate exists to prevent.
    kept_names = [i.get("name", "") for i in kept]
    gaps = [n for n in expected if not any(same_ipo(n, k) for k in kept_names)]
    print(f"[CHECK] {len(expected) - len(gaps)}/{len(expected)} source issues present in the file")
    for name in gaps:
        print(f"[GAP] {name} was listed by a source but is missing from the output")
    if gaps:
        print("[ERROR] Refusing to publish an incomplete file.")
        sys.exit(1)

    # Only rewrite the file when the data actually moved: the "Updated" stamp
    # stays honest and a frequent workflow run commits nothing when nothing changed.
    if kept == previous_items:
        print(f"No change in IPO data; last_updated stays {data.get('last_updated')} "
              f"({dropped} archived duplicates dropped)")
        return

    data["ipos"] = kept
    data["last_updated"] = now_ist.strftime("%d-%b-%y · %I:%M %p IST")

    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, DATA_PATH)
    print(f"OK: {len(kept)} IPOs updated at {data['last_updated']} ({dropped} archived duplicates dropped)")


if __name__ == "__main__":
    main()
