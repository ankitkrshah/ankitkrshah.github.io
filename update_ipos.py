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

# A published rating needs at least this many of the 5 criteria to be real data
# (and always at least one live market signal: GMP or subscription).
MIN_CRITERIA = 3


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


def compute_score_and_verdict(item: dict):
    """Unified 1-10 Quality Score. Missing inputs are excluded, never scored as bad."""
    if item.get("status") == "Closed":
        # Same honest rules for past IPOs: a 1.7/10 produced from missing data is
        # not a result, so it is not shown either.
        score, _v, _q, _m = compute_score_and_verdict({**item, "status": "Live"})
        return score or "—", "CLOSED", "closed", []

    gmp = num(item.get("gmp_pct"))
    sub = num(item.get("subscription"))
    pe = num(item.get("pe"))
    roe = num(item.get("roe"))
    de = num(item.get("de"))

    score = 0.0
    known = 0
    missing = []

    # 1. GMP Cushion (max 3.0 pts)
    if gmp is None:
        missing.append("GMP")
    else:
        known += 1
        if gmp >= 40:
            score += 3.0
        elif gmp >= 25:
            score += 2.5
        elif gmp >= 10:
            score += 2.0
        elif gmp > 0:
            score += 0.8

    # 2. Subscription Demand (max 2.5 pts)
    if sub is None:
        missing.append("Subscription")
    else:
        known += 1
        if sub >= 50:
            score += 2.5
        elif sub >= 15:
            score += 2.2
        elif sub >= 5:
            score += 1.7
        elif sub >= 2:
            score += 1.0
        elif sub >= 1:
            score += 0.5

    # 3. Valuation / P/E (max 2.0 pts)
    if pe is None:
        missing.append("P/E")
    else:
        known += 1
        if pe <= 20:
            score += 2.0
        elif pe <= 35:
            score += 1.6
        elif pe <= 50:
            score += 1.2
        elif pe <= 70:
            score += 0.6
        else:
            score += 0.2

    # 4. Financial Quality / RoE (max 1.5 pts)
    if roe is None:
        missing.append("RoE")
    else:
        known += 1
        if roe >= 25:
            score += 1.5
        elif roe >= 15:
            score += 1.1
        elif roe >= 8:
            score += 0.6
        else:
            score += 0.2

    # 5. Leverage & Structure (max 1.0 pt)
    if de is None:
        missing.append("D/E")
    else:
        known += 1
        if de <= 0.5:
            score += 1.0
        elif de <= 1.0:
            score += 0.6
        else:
            score += 0.3

    # Honesty gate: a score needs at least 3 of 5 criteria, and at least one
    # live market signal. Otherwise publish no rating at all.
    if known < MIN_CRITERIA or (gmp is None and sub is None):
        return None, "AWAITING DATA", "insufficient", missing

    score = round(min(10.0, max(1.0, score)), 1)
    verdict = "YES (APPLY)" if score >= 6.5 else "NO (AVOID)"
    quality = "full" if known == 5 else "partial"
    return f"{score}/10", verdict, quality, missing


def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Missing {DATA_PATH}")

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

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

        item["score"], item["verdict"], item["data_quality"], item["missing"] = compute_score_and_verdict(item)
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
    if kept == data.get("ipos"):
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
