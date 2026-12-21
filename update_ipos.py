import json
import os
import re
import urllib.request
from datetime import datetime, timedelta, timezone

DATA_PATH = "data/ipos.json"
IST = timezone(timedelta(hours=5, minutes=30))

# Optional: add any clean public JSON endpoint that returns {"ipos": [...]}
JSON_FEEDS = []

JUNK_PATTERNS = re.compile(
    r"(allotment|status|registrar|anchor|review|gmp\s+today|how\s+to\s+apply|mon\s+ujin|oyo\))",
    re.IGNORECASE,
)


def is_valid_ipo(item: dict) -> bool:
    name = (item.get("name") or "").strip()
    if len(name) < 3 or len(name) > 45:
        return False
    if JUNK_PATTERNS.search(name):
        return False
    return True


def classify_status(item: dict, today_str: str, cutoff_14d: str) -> str:
    if item.get("listing_price") is not None and (item.get("close_date") or "") < today_str:
        return "Closed"
    open_d = item.get("open_date") or ""
    close_d = item.get("close_date") or ""
    if close_d == today_str:
        return "Closing Today"
    if open_d and close_d:
        if today_str < open_d:
            return "Upcoming"
        if open_d <= today_str <= close_d:
            return "Live"
        if close_d >= cutoff_14d:
            return "Closed"
    return item.get("status") or "Closed"


def fetch_json(url: str, timeout: int = 10) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"Missing {DATA_PATH}")

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    cleaned = [x for x in data.get("ipos", []) if is_valid_ipo(x)]
    by_slug = {re.sub(r"[^a-z0-9]", "", x["name"].lower()): x for x in cleaned}

    for url in JSON_FEEDS:
        try:
            payload = fetch_json(url)
            for incoming in payload.get("ipos", []):
                if not is_valid_ipo(incoming):
                    continue
                slug = re.sub(r"[^a-z0-9]", "", incoming["name"].lower())
                if slug in by_slug:
                    cur = by_slug[slug]
                    for k in ("subscription", "gmp_rs", "gmp_pct", "listing_price", "listing_gain", "verdict", "score"):
                        if incoming.get(k) not in (None, "", "TBD"):
                            cur[k] = incoming[k]
        except Exception as exc:
            print(f"[WARN] Feed skipped ({url}): {exc}")

    now_ist = datetime.now(IST)
    today_str = now_ist.strftime("%Y-%m-%d")
    cutoff_14d = (now_ist - timedelta(days=14)).strftime("%Y-%m-%d")

    final_list = []
    for item in by_slug.values():
        item["status"] = classify_status(item, today_str, cutoff_14d)
        # Keep Closed IPOs within 14 days + all active/upcoming
        if item["status"] == "Closed" and (item.get("close_date") or "") < cutoff_14d:
            continue
        final_list.append(item)

    rank = {"Closing Today": 0, "Live": 1, "Upcoming": 2, "Closed": 3}
    final_list.sort(key=lambda x: (rank.get(x.get("status"), 9), -(float(x.get("subscription") or 0))))

    data["ipos"] = final_list
    data["last_updated"] = now_ist.strftime("%d-%b-%y · %I:%M %p IST")

    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, DATA_PATH)
    print(f"Saved {len(final_list)} clean IPOs at {data['last_updated']}")


if __name__ == "__main__":
    main()
