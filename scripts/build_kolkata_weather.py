import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import urlopen
from PIL import Image, ImageDraw, ImageFont

IST = timezone(timedelta(hours=5, minutes=30))
LAT, LON = 22.5726, 88.3639
OUT_DIR = Path("weather/kolkata")
OUT_DIR.mkdir(parents=True, exist_ok=True)

wx_url = (
    f"https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}"
    "&current=temperature_2m,dew_point_2m,wind_gusts_10m,weather_code,is_day"
    "&hourly=surface_pressure,precipitation_probability,wind_gusts_10m"
    "&forecast_days=2&timezone=Asia%2FKolkata"
)
aq_url = (
    f"https://air-quality-api.open-meteo.com/v1/air-quality?latitude={LAT}&longitude={LON}"
    "&current=pm2_5,ozone&hourly=pm2_5&forecast_days=2&timezone=Asia%2FKolkata"
)

wx = json.loads(urlopen(wx_url, timeout=20).read())
aq = json.loads(urlopen(aq_url, timeout=20).read())

cur = wx["current"]
now_ist = datetime.now(IST)
pm25 = round(aq["current"]["pm2_5"])
dp = round(cur["dew_point_2m"], 1)
gust = round(cur["wind_gusts_10m"])

pressures = wx["hourly"]["surface_pressure"]
pressure_drop_6h = round(pressures[0] - pressures[6], 1) if len(pressures) > 6 else 0.0
max_rain_6h = max(wx["hourly"]["precipitation_probability"][:6] or [0])

if gust >= 35 or pressure_drop_6h >= 4:
    trigger = "gusty"
    headline = f"Sudden {gust} km/h gusts — skip open stretches"
elif dp >= 24:
    trigger = "muggy"
    headline = f"Dew point {dp} °C — sweat lingers after sunset"
elif pm25 >= 90:
    trigger = "hazy"
    headline = f"PM2.5 at {pm25} — keep walks short, close windows"
else:
    trigger = "clear"
    headline = "Decent window outside — air out rooms mid-afternoon"

walk_status = "skip" if (gust >= 35 or pm25 >= 110) else ("caution" if (dp >= 24 or pm25 >= 70) else "go")
laundry_status = "skip" if (max_rain_6h >= 40 or now_ist.hour >= 16 or now_ist.hour < 7) else ("caution" if dp >= 23 else "go")
vent_status = "skip" if pm25 >= 100 else ("caution" if pm25 >= 65 else "go")

payload = {
    "city": "Kolkata",
    "updated_ist": now_ist.strftime("%Y-%m-%d %H:%M IST"),
    "source": "Open-Meteo (CC BY 4.0)",
    "trigger": trigger,
    "headline": headline,
    "current": {
        "temp_c": round(cur["temperature_2m"], 1),
        "dew_point_c": dp,
        "gust_kmh": gust,
        "pressure_drop_6h": pressure_drop_6h,
        "pm2_5": pm25,
        "wmo_code": cur["weather_code"],
        "is_day": cur["is_day"],
    },
    "windows": [
        {
            "id": "walk",
            "label": "Evening Walk",
            "status": walk_status,
            "window": "Short loop only" if walk_status != "go" else "45–60 min fine",
            "why": f"Dew point {dp} °C · PM2.5 {pm25}",
        },
        {
            "id": "laundry",
            "label": "Balcony Laundry",
            "status": laundry_status,
            "window": "10:30 AM–3:30 PM" if laundry_status != "go" else "Next 3 hrs",
            "why": f"Rain chance {max_rain_6h}% in next 6h",
        },
        {
            "id": "ventilate",
            "label": "Open Windows",
            "status": vent_status,
            "window": "12:30–4:00 PM" if vent_status != "go" else "Open 20–30 min now",
            "why": "Afternoon mixing generally clears trapped haze",
        },
    ],
    "spots": [
        {"name": "Salt Lake", "lat": 22.5867, "lon": 88.4171},
        {"name": "Ballygunge", "lat": 22.5280, "lon": 88.3659},
        {"name": "Behala", "lat": 22.5016, "lon": 88.3183},
        {"name": "New Town", "lat": 22.5922, "lon": 88.4847},
    ],
}

(OUT_DIR / "weather.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

def load_font(size):
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

img = Image.new("RGB", (1200, 630), "#0f172a")
draw = ImageDraw.Draw(img)
draw.text((64, 58), "KOLKATA · STEP-OUT CALL", fill="#38bdf8", font=load_font(28))
draw.text((64, 130), headline[:42], fill="#f8fafc", font=load_font(46))
if len(headline) > 42:
    draw.text((64, 192), headline[42:84], fill="#f8fafc", font=load_font(46))
draw.text(
    (64, 310),
    f"Temp {payload['current']['temp_c']} C  |  Dew point {dp} C  |  PM2.5 {pm25}  |  Gusts {gust} km/h",
    fill="#cbd5e1",
    font=load_font(28),
)
draw.text((64, 525), f"Updated {payload['updated_ist']}  ·  ankitkrshah.github.io/weather/kolkata/", fill="#94a3b8", font=load_font(24))
img.save(OUT_DIR / "og-card.png", format="PNG")
