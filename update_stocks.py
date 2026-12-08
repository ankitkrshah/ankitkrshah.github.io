import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yfinance as yf
from google import genai
from google.genai import types

IST = timezone(timedelta(hours=5, minutes=30))


def load_json(path: str, default):
    p = Path(path)
    if not p.exists():
        return default
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def fetch_quote(ticker: str) -> dict:
    """Fetch last close, 1D %, 52W range, and basic ratios. Never LLM-generated."""
    for suffix in (".NS", ".BO"):
        try:
            tk = yf.Ticker(f"{ticker}{suffix}")
            hist = tk.history(period="1y", auto_adjust=False)
            if hist.empty:
                continue

            closes = hist["Close"].dropna()
            if closes.empty:
                continue

            cmp_val = float(closes.iloc[-1])
            prev_val = float(closes.iloc[-2]) if len(closes) >= 2 else cmp_val
            chg_pct = ((cmp_val - prev_val) / prev_val * 100.0) if prev_val else 0.0

            low_52 = float(hist["Low"].dropna().min())
            high_52 = float(hist["High"].dropna().max())
            off_high = ((cmp_val - high_52) / high_52 * 100.0) if high_52 else 0.0
            price_date = closes.index[-1].strftime("%d %b %Y")

            info = {}
            try:
                info = tk.info or {}
            except Exception:
                info = {}

            pe = info.get("trailingPE")
            roe = info.get("returnOnEquity")

            return {
                "cmp_num": round(cmp_val, 2),
                "change_pct": round(chg_pct, 2),
                "low_52w": round(low_52, 2),
                "high_52w": round(high_52, 2),
                "off_52w_high_pct": round(off_high, 2),
                "pe": round(float(pe), 1) if isinstance(pe, (int, float)) else None,
                "roe_pct": round(float(roe) * 100.0, 1) if isinstance(roe, (int, float)) else None,
                "price_date": price_date,
                "exchange_used": suffix.lstrip("."),
            }
        except Exception:
            continue

    return {
        "cmp_num": None,
        "change_pct": None,
        "low_52w": None,
        "high_52w": None,
        "off_52w_high_pct": None,
        "pe": None,
        "roe_pct": None,
        "price_date": None,
        "exchange_used": None,
    }


def fetch_ai_notes(universe: list[dict], quotes: dict[str, dict]) -> dict[str, dict]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return {}

    lines = []
    for item in universe:
        q = quotes[item["id"]]
        lines.append(
            f"{item['id']} | {item['name']} | {item['sector']} | "
            f"CMP={q['cmp_num']} | Off52WHigh={q['off_52w_high_pct']}% | PE={q['pe']}"
        )

    prompt = (
        "Act as an Indian Cost & Management Accountant (CMA). "
        "Do NOT output prices or price targets. "
        "Return ONLY a JSON array with one object per stock using exact keys: "
        '"id", "stance", "thesis", "risks", "metric". '
        '"stance": 2-3 words (e.g., "Core Compounder", "Cyclical Watch", "Valuation Check"). '
        '"thesis": 1-2 crisp sentences on business model and unit economics. '
        '"risks": 1 crisp sentence on downside risk. '
        '"metric": 1 CMA ratio to track (e.g., "Track: CFO/PAT & NIM").\n\n'
        + "\n".join(lines)
    )

    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2),
        )
        raw = (resp.text or "").strip()
        match = re.search(r"\[.*\]", raw, re.DOTALL)
        if not match:
            return {}
        parsed = json.loads(match.group(0))
        return {row["id"]: row for row in parsed if isinstance(row, dict) and "id" in row}
    except Exception:
        return {}


def main():
    universe = load_json("universe.json", [])
    if not universe:
        raise ValueError("universe.json is missing or empty.")

    prev_data = load_json("stocks.json", {"stocks": []})
    prev_map = {s["id"]: s for s in prev_data.get("stocks", []) if "id" in s}

    quotes = {item["id"]: fetch_quote(item["id"]) for item in universe}
    ai_notes = fetch_ai_notes(universe, quotes)

    merged = []
    latest_price_date = None

    for item in universe:
        sid = item["id"]
        q = quotes[sid]
        ai = ai_notes.get(sid) or prev_map.get(sid) or {}

        if q["price_date"]:
            latest_price_date = q["price_date"]

        merged.append({
            "id": sid,
            "name": item["name"],
            "symbol": item["bse"],
            "screenerUrl": f"https://www.screener.in/company/{sid}/consolidated/",
            "tvUrl": f"https://in.tradingview.com/symbols/{item['bse'].replace(':', '-')}/",
            "sector": item["sector"],
            **q,
            "stance": ai.get("stance", "Watchlist"),
            "thesis": ai.get("thesis", "Review annual report, margin stability, and cash conversion."),
            "risks": ai.get("risks", "Valuation compression or earnings slowdown."),
            "metric": ai.get("metric", "Track: ROCE & CFO/PAT"),
        })

    output = {
        "screen_updated_at": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "price_as_of": latest_price_date or "Unavailable",
        "count": len(merged),
        "stocks": merged,
    }

    with open("stocks.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"Updated stocks.json ({len(merged)} stocks, prices as of {output['price_as_of']}).")


if __name__ == "__main__":
    main()
