import json
import os
import re
from datetime import datetime, timezone, timedelta
from google import genai
from google.genai import types

def main():
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    ist = timezone(timedelta(hours=5, minutes=30))
    today_str = datetime.now(ist).strftime("%d %b %Y, %I:%M %p IST")

    prompt = f"""
    Today is {today_str}. Act as a senior Indian Cost & Management Accountant (CMA) and equity research analyst.
    Select 20 diversified Indian stocks strictly from the NSE 500 index across multiple sectors
    (Banking, IT, Pharma, Auto, FMCG, Infra/EPC, Capital Goods, Energy, Financial Services, Chemicals, Consumer Tech, etc.)
    that show strong fundamental quality, growth catalysts, or attractive risk-reward for educational study.

    Return ONLY a valid JSON array of exactly 20 objects (no markdown fences, no extra text).
    Each object must have these exact keys:
    - "id": short NSE ticker (e.g., "HDFCBANK")
    - "name": full company name (e.g., "HDFC Bank")
    - "symbol": BSE TradingView ticker (e.g., "BSE:HDFCBANK", or "NSE:CDSL" only if NSE-only)
    - "tvUrl": TradingView URL (e.g., "https://in.tradingview.com/symbols/NSE-HDFCBANK/")
    - "sector": sector name (e.g., "Private Banking", "IT Services", "Pharma", "Infra & EPC")
    - "cmp": approximate reference share price in INR as a string (e.g., "₹1,720")
    - "stance": 2-3 word educational label (e.g., "Core Compounder", "Growth Catalyst", "Value Play", "Momentum Watch")
    - "thesis": 1-2 crisp sentences on business moat, recent earnings, or growth catalyst
    - "risks": 1 crisp sentence on key downside risks
    - "metric": 1 key CMA metric to track (e.g., "Focus: ROCE & Deposit Growth")
    """

    try:
        # Try with Google Search grounding first (works on Paid Tier)
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                tools=[{"google_search": {}}],
                temperature=0.3,
            ),
        )
    except Exception:
        # Fallback for Free Tier (runs cleanly without Search grounding)
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.3,
            ),
        )

    raw_text = response.text.strip()
    match = re.search(r"\[.*\]", raw_text, re.DOTALL)
    if not match:
        raise ValueError("Could not find JSON array in model response.")

    stocks = json.loads(match.group(0))

    output = {
        "updated_at": today_str,
        "count": len(stocks),
        "stocks": stocks,
    }

    with open("stocks.json", "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)

    print(f"Successfully generated stocks.json with {len(stocks)} stocks.")

if __name__ == "__main__":
    main()
