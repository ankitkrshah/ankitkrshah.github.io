import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

DATA_PATH = "data/ipos.json"
IST = timezone(timedelta(hours=5, minutes=30))

SOURCES = [
    "https://www.chittorgarh.com/calendar/ipo-calendar-december-2026/1/",
    "https://ipowatch.in/upcoming-ipo-list/",
]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; IPO-Pulse-Bot/1.0; +https://ankitkrshah.github.io/ipo.html)",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
}


def fetch_text(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def parse_ipo_mentions(html: str) -> list[dict]:
    """Best-effort lightweight parser for live IPO calendar mentions."""
    clean = re.sub(r"<[^>]+>", " ", html)
    clean = re.sub(r"\s+", " ", clean)
    found = []
    pattern = re.compile(
        r"([A-Z][A-Za-z0-9&().\- ]{2,45}?)\s+IPO\s+(Opens|Closes)\s+on\s+([A-Za-z]{3}\s+\d{1,2},\s+\d{4})"
    )
    for name, action, date_str in pattern.findall(clean):
        try:
            dt = datetime.strptime(date_str, "%b %d, %Y").strftime("%Y-%m-%d")
        except ValueError:
            continue
        found.append({
            "name": name.strip(),
            "action": action,
            "date": dt,
        })
    return found


def classify_status(open_d: str, close_d: str, today_str: str, cutoff_past_str: str) -> str:
    if open_d == today_str:
        return "Opening Today"
    if close_d == today_str:
        return "Closing Today"
    if open_d and close_d:
        if today_str < open_d:
            return "Upcoming"
        if open_d <= today_str <= close_d:
            return "Live"
        if close_d >= cutoff_past_str:
            return "Closed"
    return "Archived"


def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Missing {DATA_PATH}. Create initial seed JSON once.")

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    ipos = data.get("ipos", [])
    by_key = {re.sub(r"[^a-z0-9]", "", x.get("name", "").lower()): x for x in ipos}

    live_hits = 0
    for url in SOURCES:
        try:
            html = fetch_text(url)
            mentions = parse_ipo_mentions(html)
            for m in mentions:
                key = re.sub(r"[^a-z0-9]", "", m["name"].lower().replace("ipo", ""))
                if not key:
                    continue
                live_hits += 1
                if key in by_key:
                    item = by_key[key]
                    if m["action"] == "Opens" and not item.get("open_date"):
                        item["open_date"] = m["date"]
                    if m["action"] == "Closes" and not item.get("close_date"):
                        item["close_date"] = m["date"]
                else:
                    open_d = m["date"] if m["action"] == "Opens" else ""
                    close_d = m["date"] if m["action"] == "Closes" else ""
                    by_key[key] = {
                        "name": m["name"].strip(),
                        "type": "Mainboard",
                        "status": "Upcoming",
                        "open_date": open_d,
                        "close_date": close_d,
                        "listing_date": "TBD",
                        "price_min": 0,
                        "price_max": 0,
                        "lot_size": 0,
                        "issue_size_cr": 0,
                        "fresh_cr": 0,
                        "ofs_cr": 0,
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
                        "subscription": 0.0,
                        "gmp_rs": 0,
                        "gmp_pct": 0.0,
                        "verdict": "WATCH",
                        "confidence": "N/A",
                        "notes": "Auto-detected from public IPO calendar feed; verify RHP before bidding.",
                    }
        except Exception as exc:
            print(f"[WARN] Skipped {url}: {exc}")

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    cutoff_past_str = (now_ist - timedelta(days=14)).strftime("%Y-%m-%d")

    merged = list(by_key.values())
    for item in merged:
        item["status"] = classify_status(
            item.get("open_date", ""),
            item.get("close_date", ""),
            today_str,
            cutoff_past_str,
        )

    priority = {
        "Closing Today": 0,
        "Opening Today": 1,
        "Live": 2,
        "Upcoming": 3,
        "Closed": 4,
        "Archived": 5,
    }
    merged.sort(
        key=lambda x: (
            priority.get(x.get("status", "Archived"), 9),
            -float(x.get("subscription", 0) or 0),
            x.get("close_date", "9999-99-99"),
        )
    )

    data["ipos"] = merged
    data["last_updated"] = now_ist.strftime("%d %b %Y, %I:%M %p IST")
    data["auto_fetch_hits"] = live_hits

    tmp_path = DATA_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp_path, DATA_PATH)

    print(f"OK: {len(merged)} IPOs saved ({live_hits} feed hits) at {data['last_updated']}")


if __name__ == "__main__":
    main()
