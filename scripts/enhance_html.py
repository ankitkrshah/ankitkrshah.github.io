import json
import os
import urllib.request
from pathlib import Path

api_key = os.environ["GEMINI_API_KEY"]
instruction = os.environ["INSTRUCTION"]
brief = Path("SITE_BRIEF.md").read_text(encoding="utf-8")

# Allow optional "file: calculator.html" on the first line of the Issue body
target_name = "index.html"
cleaned_lines = []
for line in instruction.splitlines():
    if line.lower().startswith("file:") and len(cleaned_lines) == 0:
        target_name = line.split(":", 1)[1].strip()
    else:
        cleaned_lines.append(line)

target = Path(target_name)
if not target.exists():
    raise FileNotFoundError(f"Target file not found: {target_name}")

html = target.read_text(encoding="utf-8")
prompt = f"""Follow these site rules:
{brief}

User instruction:
{chr(10).join(cleaned_lines).strip()}

Current {target}:
{html}
"""

model = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})

with urllib.request.urlopen(req, timeout=90) as resp:
    data = json.loads(resp.read().decode("utf-8"))

updated = data["candidates"][0]["content"]["parts"][0]["text"].strip()
if updated.startswith("```"):
    lines = updated.splitlines()[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    updated = "\n".join(lines).strip()

if "<html" not in updated.lower() or "</html>" not in updated.lower():
    raise RuntimeError("Output did not contain a complete HTML document.")

target.write_text(updated + "\n", encoding="utf-8")
print(f"Updated {target} using {model}")
