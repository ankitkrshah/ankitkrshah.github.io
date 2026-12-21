import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

DATA_PATH = "data/ipos.json"
IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}

# Verified public endpoints parsed lightly for subscription (x) & GMP (%)
LIVE_SOURCES = {
    "carlsbergindia": "https://ipomaster.net/ipo/carlsberg-india-ipo/gmp",
    "anjalilabtech": "https://ipomaster.net/ipo/anjali-labtech-ipo/gmp",
}


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def fetch_html(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def extract_live_metrics(html: str) -> dict:
    out = {}
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    m_gmp = re.search(r"GMP(?:\s+is)?\s*₹\s*([0-9]+(?:\.[0-9]+)?)\s*\(\+?([0-9]+(?:\.[0-9]+)?)%", text, re.I)
    if m_gmp:
        out["gmp_rs"] = float(m_gmp.group(1))
        out["gmp_pct"] = float(m_gmp.group(2))
    m_sub = re.search(r"Total\s+([0-9]+(?:\.[0-9]+)?)\s*[x×]", text, re.I)
    if m_sub:
        out["subscription"] = float(m_sub.group(1))
    return out


def compute_score_and_verdict(item: dict) -> tuple[str, str]:
    """Unified 1-10 Investment Quality Score (higher = stronger)."""
    if item.get("status") == "Closed":
        return item.get("score", "—"), "CLOSED"
    if item.get("status") == "Upcoming" and not (item.get("subscription") or 0):
        return "TBD", "WATCH"

    score = 0.0
    # 1. GMP Cushion (max 3.0 pts)
    gmp = float(item.get("gmp_pct") or 0)
    if gmp >= 40:
        score += 3.0
    elif gmp >= 25:
        score += 2.5
    elif gmp >= 10:
        score += 2.0
    elif gmp > 0:
        score += 0.8

    # 2. Subscription Demand (max 2.5 pts)
    sub = float(item.get("subscription") or 0)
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
    pe_str = str(item.get("pe") or "")
    m_pe = re.search(r"([0-9]+(?:\.[0-9]+)?)", pe_str)
    if m_pe:
        pe_val = float(m_pe.group(1))
        if pe_val <= 20:
            score += 2.0
        elif pe_val <= 35:
            score += 1.6
        elif pe_val <= 50:
            score += 1.2
        elif pe_val <= 70:
            score += 0.6
        else:
            score += 0.2
    else:
        score += 0.8

    # 4. Financial Quality / RoE (max 1.5 pts)
    roe_str = str(item.get("roe") or "")
    m_roe = re.search(r"([0-9]+(?:\.[0-9]+)?)", roe_str)
    if m_roe:
        roe_val = float(m_roe.group(1))
        if roe_val >= 25:
            score += 1.5
        elif roe_val >= 15:
            score += 1.1
        elif roe_val >= 8:
            score += 0.6
        else:
            score += 0.2
    else:
        score += 0.6

    # 5. Leverage & Structure (max 1.0 pt)
    de_str = str(item.get("de") or "")
    m_de = re.search(r"([0-9]+(?:\.[0-9]+)?)", de_str)
    if m_de and float(m_de.group(1)) <= 0.5:
        score += 1.0
    elif m_de and float(m_de.group(1)) <= 1.0:
        score += 0.6
    else:
        score += 0.3

    score = round(min(10.0, max(1.0, score)), 1)
    verdict = "YES (APPLY)" if score >= 6.5 else "NO (AVOID)"
    return f"{score}/10", verdict


def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Missing {DATA_PATH}")

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    cutoff_14d = (now_ist - timedelta(days=14)).strftime("%Y-%m-%d")

    kept = []
    for item in data.get("ipos", []):
        slug = slugify(item.get("name", ""))
        if slug in LIVE_SOURCES:
            try:
                html = fetch_html(LIVE_SOURCES[slug])
                metrics = extract_live_metrics(html)
                for k, v in metrics.items():
                    if v > 0:
                        item[k] = v
                print(f"[LIVE] {item['name']}: {metrics}")
            except Exception as exc:
                print(f"[WARN] Live fetch skipped for {item['name']}: {exc}")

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

        item["score"], item["verdict"] = compute_score_and_verdict(item)
        kept.append(item)

    rank = {"Closing Today": 0, "Live": 1, "Upcoming": 2, "Closed": 3}
    kept.sort(key=lambda x: (rank.get(x.get("status"), 9), -float(x.get("subscription") or 0)))

    data["ipos"] = kept
    data["last_updated"] = now_ist.strftime("%d-%b-%y · %I:%M %p IST")

    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, DATA_PATH)
    print(f"OK: {len(kept)} IPOs updated at {data['last_updated']}")


if __name__ == "__main__":
    main()
