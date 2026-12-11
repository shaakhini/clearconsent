"""ClearConsent Trial Planner website.

Pages:   /         home page
         /plan     the planner  (/plan?sample=1 plans the sample form straight away)
         /qr       QR codes for sharing the site (handy for presentations)

Pipeline for a research consent form:
  1. extraction.py  read the PDF/text and split it into numbered sections
  2. planner.py     AI step: fill in a structured study plan (one model call)
  3. verify.py      code checks the AI: sources, numbers, day math, payment total
  4. schedule.py    code builds real dates, totals, weekly earnings and a calendar file

Run locally from backend/:   uvicorn app:app --reload   then open http://localhost:8000
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import time
from collections import OrderedDict, defaultdict, deque
from datetime import date, timedelta
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

from extraction import load_document, truncate
from planner import extract_plan, provider
from schedule import build_schedule, to_ics
from verify import verify_plan

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
DISCLAIMER = ("This plan is based only on your consent form and is not medical advice. Visit dates are estimates: "
              "the study team sets the real schedule. Confirm everything with the study team before you decide.")

# ---------- protecting the API key on a public site ----------
# Each AI call costs money, so limit how often one visitor (and the whole site) can make them.
# Repeat uploads of the same form are answered from memory and don't count.
PLANS_PER_VISITOR_PER_HOUR = int(os.getenv("PLANS_PER_VISITOR_PER_HOUR", "10"))
PLANS_PER_DAY = int(os.getenv("PLANS_PER_DAY", "200"))
CACHE_SIZE = 100

_visitor_calls: dict[str, deque] = defaultdict(deque)
_site_calls: deque = deque()
_cache: OrderedDict[str, tuple[dict, dict]] = OrderedDict()

app = FastAPI(title="ClearConsent Trial Planner")


def visitor_id(request: Request) -> str:
    # Hosting services put the real visitor address in X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def check_limits(visitor: str) -> None:
    now = time.time()
    mine = _visitor_calls[visitor]
    while mine and now - mine[0] > 3600:
        mine.popleft()
    while _site_calls and now - _site_calls[0] > 86400:
        _site_calls.popleft()
    if len(mine) >= PLANS_PER_VISITOR_PER_HOUR:
        raise HTTPException(429, f"You've planned {PLANS_PER_VISITOR_PER_HOUR} forms in the last hour, which is the limit for this demo. Please try again later.")
    if len(_site_calls) >= PLANS_PER_DAY:
        raise HTTPException(429, "This demo has reached its daily limit. Please try again tomorrow, or try the sample form.")
    mine.append(now)
    _site_calls.append(now)


def cached_extract(sections) -> tuple[dict, dict, bool]:
    """One AI call per distinct form: the same form uploaded again is answered from memory."""
    key = hashlib.sha256("\n".join(f"{s.title}\n{s.text}" for s in sections).encode()).hexdigest()
    if key in _cache:
        _cache.move_to_end(key)
        raw, meta = _cache[key]
        return raw, dict(meta, cached=True), True
    return key, {}, False


def remember(key: str, raw: dict, meta: dict) -> None:
    _cache[key] = (raw, meta)
    while len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)


def length_check(study_length: str, totals: dict) -> dict | None:
    """Compare the schedule's span with how long the form says the study lasts."""
    m = re.search(r"(\d+)\s*weeks?", study_length or "", re.I)
    if not m or not totals.get("span_days"):
        return None
    stated, ours = int(m.group(1)), totals["span_days"] / 7
    if abs(stated - ours) <= 1.5:
        return {"ok": True, "text": f"The visit schedule spans about {round(ours)} weeks, which matches the {stated} weeks the form states."}
    return {"ok": False, "text": f"The visit schedule spans about {round(ours)} weeks, but the form says {stated} weeks. Ask the study team about the difference."}


# ---------- pages ----------

@app.get("/")
def home():
    return FileResponse(FRONTEND / "landing.html")


@app.get("/plan")
def plan_page():
    return FileResponse(FRONTEND / "plan.html")


@app.get("/logo.png")
def logo():
    return FileResponse(FRONTEND / "logo.png")


@app.get("/qr", response_class=HTMLResponse)
def qr_page(request: Request):
    """Big QR codes for the home page and the example, built for this site's own address."""
    import qrcode
    import qrcode.image.svg

    base = str(request.base_url).rstrip("/")

    def svg(url: str) -> str:
        img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
        buf = io.BytesIO()
        img.save(buf)
        out = buf.getvalue().decode()
        out = out[out.index("<svg"):]  # drop the XML header so it can sit inside the page
        return re.sub(r'width="[^"]+" height="[^"]+"', 'width="100%" height="100%"', out, count=1)

    home_url, example_url = base + "/", base + "/plan?sample=1"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Share ClearConsent</title>
<style>
 body {{ margin: 0; font: 18px/1.5 "Atkinson Hyperlegible", system-ui, sans-serif; color: #1D2B36; background: #EEF3F6; }}
 main {{ max-width: 1000px; margin: 0 auto; padding: 2rem 1.5rem; }}
 h1 {{ margin: 0 0 .25rem; font-size: 2rem; }} p {{ margin: 0 0 2rem; color: #52616D; }}
 .codes {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 2rem; }}
 .code {{ background: #fff; border: 1px solid #CBD5DD; border-radius: 14px; padding: 1.5rem; text-align: center; }}
 .code div {{ width: min(320px, 100%); aspect-ratio: 1; margin: 0 auto 1rem; }}
 .code h2 {{ margin: 0 0 .25rem; font-size: 1.3rem; }} .code a {{ color: #2F5D8A; word-break: break-all; font-size: .95rem; }}
</style></head><body><main>
<h1>Scan to try ClearConsent</h1><p>Point your phone camera at a code.</p>
<div class="codes">
 <div class="code"><div>{svg(example_url)}</div><h2>Try the example</h2><a href="{example_url}">{example_url}</a></div>
 <div class="code"><div>{svg(home_url)}</div><h2>Home page</h2><a href="{home_url}">{home_url}</a></div>
</div></main></body></html>"""


# ---------- API ----------

@app.get("/api/health")
def health():
    which = provider()
    return {"ok": True, "mode": "demo" if which == "demo" else "live", "provider": which}


@app.get("/api/sample")
def sample():
    return {"text": (ROOT / "sample_forms" / "sample_trial_consent.txt").read_text()}


@app.post("/api/plan")
async def plan_form(request: Request, file: UploadFile | None = File(None), text: str | None = Form(None),
                    start_date: str | None = Form(None)):
    try:
        if file is not None and file.filename:
            data = await file.read()
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "File is larger than 10 MB.")
            name = file.filename.lower()
            if name.endswith(".pdf"):
                sections = load_document(pdf_bytes=data)
            elif name.endswith(".txt"):
                sections = load_document(text=data.decode("utf-8", errors="replace"))
            else:
                raise HTTPException(400, "Please upload a PDF or .txt file, or paste the text.")
        elif text and text.strip():
            sections = load_document(text=text)
        else:
            raise HTTPException(400, "Upload a file or paste the form's text.")
        start = date.fromisoformat(start_date) if start_date else date.today() + timedelta(days=28)
    except ValueError as e:
        raise HTTPException(422, str(e))

    sections, truncated = truncate(sections)
    live = provider() != "demo"
    try:
        if live:
            hit = cached_extract(sections)
            if hit[2]:
                raw, meta = hit[0], hit[1]
            else:
                check_limits(visitor_id(request))
                raw, meta = extract_plan(sections)
                remember(hit[0], raw, meta)
        else:
            raw, meta = extract_plan(sections)
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(502, f"The AI response couldn't be read ({e}). Please try again.")
    except Exception as e:
        return JSONResponse(status_code=502, content={"detail": f"AI service error: {type(e).__name__}: {e}"})

    plan, checks = verify_plan(raw, sections)
    schedule = build_schedule(plan["visits"], start, plan["home_activities"])
    span = length_check(plan["study"]["length"], schedule["totals"])
    if span:
        checks.append(span)

    return {
        "plan": plan,
        "schedule": schedule,
        "start_date": start.isoformat(),
        "checks": checks,
        "sections": [s.to_dict() for s in sections],
        "truncated": truncated,
        "meta": meta,
        "disclaimer": DISCLAIMER,
    }


@app.post("/api/schedule")
def reschedule(payload: dict = Body(...)):
    """Recompute dates for a new start date. No AI call, so it's instant and free."""
    try:
        start = date.fromisoformat(payload["start_date"])
    except (KeyError, ValueError):
        raise HTTPException(422, "start_date must look like 2027-01-11")
    return build_schedule(payload.get("visits", []), start, payload.get("home_activities", []))


@app.post("/api/calendar")
def calendar(payload: dict = Body(...)):
    try:
        start = date.fromisoformat(payload["start_date"])
    except (KeyError, ValueError):
        raise HTTPException(422, "start_date must look like 2027-01-11")
    schedule = build_schedule(payload.get("visits", []), start, payload.get("home_activities", []))
    ics = to_ics(schedule, payload.get("title") or "Research study")
    return Response(content=ics, media_type="text/calendar",
                    headers={"Content-Disposition": 'attachment; filename="study-visits.ics"'})
