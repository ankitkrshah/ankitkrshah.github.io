import json
import os
from datetime import datetime, timezone, timedelta

DATA_PATH = "data/ipos.json"
IST = timezone(timedelta(hours=5, minutes=30))


def auto_update_status(data):
    """Automatically flips status between Upcoming, Live, and Closed based on IST date."""
    today = datetime.now(IST).strftime("%Y-%m-%d")
    for ipo in data.get("ipos", []):
        open_d = ipo.get("open_date", "")
        close_d = ipo.get("close_date", "")
        if open_d and close_d:
            if today < open_d:
                ipo["status"] = "Upcoming"
            elif open_d <= today <= close_d:
                ipo["status"] = "Live"
            elif today > close_d:
                ipo["status"] = "Closed"
    return data


def main():
    if not os.path.exists(DATA_PATH):
        raise FileNotFoundError(f"{DATA_PATH} not found.")

    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    data = auto_update_status(data)
    data["last_updated"] = datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")

    # Sort: Live first, then Upcoming, then Closed; within group by subscription desc
    order = {"Live": 0, "Upcoming": 1, "Closed": 2}
    data["ipos"].sort(
        key=lambda x: (
            order.get(x.get("status", "Upcoming"), 3),
            -float(x.get("subscription", 0) or 0),
            x.get("open_date", "9999-99-99"),
        )
    )

    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Updated {len(data['ipos'])} IPO records at {data['last_updated']}")


if __name__ == "__main__":
    main()
