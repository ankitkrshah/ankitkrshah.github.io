import json
import os
import urllib.request
from pathlib import Path

api_key = os.environ["GEMINI_API_KEY"]
model = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
instruction = os.environ["INSTRUCTION"].strip()
brief = Path("SITE_BRIEF.md").read_text(encoding="utf-8")


def ask_gemini(prompt: str) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["candidates"][0]["content"]["parts"][0]["text"].strip()


def strip_fences(text: str) -> str:
    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


html_files = sorted(
    str(p) for p in Path(".").rglob("*.html") if ".git" not in p.parts
)
if not html_files:
    raise RuntimeError("No HTML files found in repository.")

page_summaries = []
for file_path in html_files:
    content = Path(file_path).read_text(encoding="utf-8", errors="ignore")
    first_lines = " ".join(content.splitlines()[:25])[:350]
    page_summaries.append(f"- {file_path}: {first_lines}")

picker_prompt = f"""Pick which HTML file(s) need changes for this request.
Return ONLY a JSON array of file paths from the list below.
Pick index.html only if the request is about the home page.
Pick multiple files if the request updates shared items like a navbar or footer.

Available HTML files:
{chr(10).join(page_summaries)}

Request:
{instruction}
"""

picked_raw = strip_fences(ask_gemini(picker_prompt))
picked = [p for p in json.loads(picked_raw) if p in html_files]
if not picked:
    raise RuntimeError(f"Could not match a page from: {picked_raw}")

for file_path in picked:
    target = Path(file_path)
    html = target.read_text(encoding="utf-8")
    edit_prompt = f"""Follow these site rules:
{brief}

User instruction:
{instruction}

Current {file_path}:
{html}
"""
    updated = strip_fences(ask_gemini(edit_prompt))
    if "<html" not in updated.lower() or "</html>" not in updated.lower():
        raise RuntimeError(f"Incomplete HTML returned for {file_path}")
    target.write_text(updated + "\n", encoding="utf-8")
    print(f"Updated {file_path}")
