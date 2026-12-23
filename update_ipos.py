import json
import os
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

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

    if known < MIN_CRITERIA or available < MIN_WEIGHT or listing_known < MIN_LISTING_CRITERIA:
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

    kept = []
    dropped = 0
    for item in data.get("ipos", []):
        # Status classification
        open_d = item.get("open_date") or ""
        close_d = item.get("close_date") or ""
        if item.get("listing_price") is not None and close_d < today_str:
            item["status"] = "Closed"
        elif close_d == today_str:
            item["status"] = "Closing Today"
        elif open_d and close_d:
            if today_str < open_d:
                item["status"] = "Upcoming"
            elif open_d <= today_str <= close_d:
                item["status"] = "Live"
            elif close_d >= cutoff_14d:
                item["status"] = "Closed"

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
