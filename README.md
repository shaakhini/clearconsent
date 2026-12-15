# ClearConsent

**ClearConsent turns long clinical trial consent forms into a plan you can act on: every visit on a calendar, what each involves, time commitment, payments and rules. An AI model extracts the details into a fixed structure, and code checks every number against the form and fixes errors.**

- **Live website:** https://clearconsent.onrender.com/
- **Try the example:** https://clearconsent.onrender.com/plan?sample=1
- **Team:** Shaakhini Satchi, Joy Wang
- USC AI Minor Capstone, TAC 459 · Built on the original ClearConsent MVP

### Open it on your phone

Scan to open ClearConsent on a mobile device:

<img src="docs/qr-code.png" alt="QR code for https://clearconsent.onrender.com/" width="220">

(The site also serves live QR codes at https://clearconsent.onrender.com/qr.)

---

## The problem

Clinical trial consent forms are long, and the practical details are buried: how many visits there are, what happens at each one, how much time it takes, what you're paid, and what rules you have to follow. ClearConsent reads a research consent form and gives you:

- every visit on a timeline, with estimated dates based on when you'd start
- what happens at each visit and how to prepare (for example, fasting)
- home activities (surveys, diaries, check-ins) and what each one pays
- payments next to the timeline, plus a week-by-week table with a running total
- total time, number of visits, and total payments
- daily tasks, rules, your rights, and who to call
- questions to ask the study team about things the form leaves unclear
- a calendar file (.ics) to import into Google, Apple or Outlook calendars

Every detail links back to the section of the form it came from. ClearConsent does not give medical advice or tell anyone whether to join a study.

## Screenshots

<!-- Add your 5 desktop and 5 mobile screenshots to docs/screenshots/ and update the file names below. -->

| Desktop | Mobile |
|---|---|
| ![Home page](docs/screenshots/desktop-1-home.png) | ![Home page](docs/screenshots/mobile-1-home.png) |
| ![Visit timeline](docs/screenshots/desktop-2-timeline.png) | ![Visit timeline](docs/screenshots/mobile-2-timeline.png) |
| ![Payments](docs/screenshots/desktop-3-payments.png) | ![Payments](docs/screenshots/mobile-3-payments.png) |
| ![Rules and rights](docs/screenshots/desktop-4-rules.png) | ![Rules and rights](docs/screenshots/mobile-4-rules.png) |
| ![What we double-checked](docs/screenshots/desktop-5-checks.png) | ![What we double-checked](docs/screenshots/mobile-5-checks.png) |

---

## AI integration

### Models and APIs

| | Default | Alternative |
|---|---|---|
| Provider | Anthropic (Claude API) | Meta |
| Model | `claude-haiku-5-5` | `muse-spark-1.1` |
| Key | `ANTHROPIC_API_KEY` | `MODEL_API_KEY` |
| Change model with | `ANTHROPIC_MODEL` | `META_MODEL` |

Both providers are called through the official `anthropic` Python SDK. The Meta option points the same client at Meta's Anthropic-compatible endpoint (`https://api.meta.ai`). If both keys are set, Anthropic is used. If no key is set, the app runs in **demo mode** with a pre-written plan for the sample form, so it can be shown without any API cost.

### What the AI does (and doesn't do)

The original MVP made one AI call and showed whatever came back. ClearConsent gives the AI one narrow job and uses ordinary code for everything else, including checking the AI's work:

- **Structured output with tool use.** The model doesn't write free text. It fills in a fixed schema (study info, visits, procedures, payments, home activities, rules, rights, contacts, open questions) by calling a tool, so the answer comes back as data the app can check.
- **Citations.** Every item the model extracts must cite the numbered section of the form it came from.
- **One call per form.** A typical form uses about 3,000–8,000 input tokens. Changing the start date or downloading a calendar file needs no AI call.
- **Caching.** If someone uploads a form that's already been processed, the saved answer is reused, so a room full of people trying the example costs about one call.
- **Retries.** Malformed model output is retried before showing an error.

### How code checks the AI

```
 consent form (PDF or text)
        │
 1. extraction.py   split into numbered sections; each labelled visit gets its own section
        │
 2. planner.py      AI step: fill in a fixed structure (visits, payments, rules, rights...)
        │            using tool use, so the answer comes back as data, not free text
        │
 3. verify.py       code checks the AI:
        │              • every source link points to a real section
        │              • every number (days, hours, dollars) appears in the section it cites
        │              • visit day numbers are recalculated from the form's own words ("Week 4" → Day 29)
        │              • visit + home-activity payments add up to the total the form states
        │              • the schedule's length matches how long the form says the study lasts
        │
 4. schedule.py     code turns study days into real dates, totals, and a calendar file
        │
    web page: timeline, visits, money, rules, rights, "What we double-checked"
```

The results of these checks are shown to the user in a **"What we double-checked"** panel. The demo plan for the sample form includes one planted mistake (Week 8 listed as Day 56 instead of Day 57) so you can watch the math check catch and fix it.

---

## Technical documentation

### Architecture

A single Python web service (FastAPI) serves both the web pages and the JSON API. The browser uploads a form, the server runs the four-step pipeline above and returns the checked plan as JSON, and the page renders it. Changing the start date calls a lightweight endpoint that only recalculates dates.

```
Browser (landing.html, plan.html)
   │  upload PDF/text, pick start date
   ▼
FastAPI (backend/app.py) ── usage limits, cache
   │
   ├── extraction.py ──► planner.py ──► Claude / Meta API
   │                          │
   │                     verify.py ──► schedule.py
   ▼
JSON plan + checks + .ics calendar
```

### Technologies

| Layer | Technology |
|---|---|
| Backend | Python 3, FastAPI, Uvicorn |
| PDF reading | pdfplumber |
| AI | Anthropic Python SDK (Claude Haiku 5.5; Meta Muse Spark 1.1 optional) |
| Frontend | HTML, CSS and vanilla JavaScript (no framework or build step) |
| QR codes | qrcode |
| Tests | pytest, httpx |
| Hosting | Render (free web service, deployed from GitHub) |

### Frontend

Two static pages in `frontend/`, served by FastAPI:

- `landing.html` (`/`): home page explaining the product.
- `plan.html` (`/plan`): upload a form or run the example (`/plan?sample=1`), choose a start date, and view the timeline, visits, payments, rules, rights, contacts, questions and checks. The layout is responsive, so the same page works on phones.

### Backend

| File | Purpose |
|---|---|
| `backend/app.py` | FastAPI server: pages, API, QR page, usage limits, cache |
| `backend/extraction.py` | PDF/text → numbered sections, with each visit split into its own section |
| `backend/planner.py` | Prompt, tool schema, AI call, provider choice, demo plan |
| `backend/verify.py` | Checks the AI's answer against the form |
| `backend/schedule.py` | Study days → dates, totals, weekly earnings, .ics calendar |
| `backend/readability.py` | Estimates reading grade level (Flesch-Kincaid) to check that text is readable at about an 8th-grade level |
| `backend/tests/test_planner.py` | Automated tests |

### Database

ClearConsent has **no database**, by design. Uploaded forms are processed in memory and never written to disk. Processed plans are kept in an in-memory cache only to avoid repeat AI calls, and usage limits are counted in memory; both reset when the server restarts. Not storing forms keeps sensitive health information out of the system.

### API

| Route | What it does |
|---|---|
| `GET /api/health` | Health check (used by Render). |
| `GET /api/sample` | Returns the sample consent form. |
| `POST /api/plan` | Form data: `file` (PDF/.txt) or `text`, optional `start_date` (YYYY-MM-DD). Returns the checked plan, schedule, checks, and sections. |
| `POST /api/schedule` | JSON `{start_date, visits}`. Recomputes dates and totals. No AI call. |
| `POST /api/calendar` | JSON `{start_date, visits, title}`. Returns an .ics calendar file. |
| `GET /qr` | Page with QR codes for the home page and the example. |

### Project structure

```
clearconsent/
├── backend/            # FastAPI app and pipeline (see table above)
│   └── tests/
├── frontend/
│   ├── landing.html
│   ├── plan.html
│   └── logo.png
├── sample_forms/       # fictional test forms (.txt and .pdf)
│                       #   sample_trial_consent: blood pressure study (works in demo mode)
│                       #   test_trial_consent_knee: knee injection study (needs an API key;
│                       #   payments deliberately don't add up, to test that check)
├── docs/               # QR code and screenshots
├── ClearConsent_Trial_Planner_Colab.ipynb
├── render.yaml         # Render deployment settings
├── requirements.txt
└── .env.example
```

---

## Setup and run

**Requirements:** Python 3.10 or newer. An Anthropic or Meta API key is optional (without one, the app runs in demo mode).

```bash
git clone https://github.com/shaakhini/clearconsent.git
cd clearconsent
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # paste ONE key: ANTHROPIC_API_KEY or MODEL_API_KEY
cd backend
uvicorn app:app --reload
```

Open http://localhost:8000 for the home page, or http://localhost:8000/plan?sample=1 to go straight to the example.

**Dependencies** (`requirements.txt`): fastapi, uvicorn, python-multipart, pdfplumber, anthropic, python-dotenv, qrcode, and for tests pytest and httpx.

**Google Colab:** upload `ClearConsent_Trial_Planner_Colab.ipynb`, add `ANTHROPIC_API_KEY` or `MODEL_API_KEY` under the key icon (Secrets) with notebook access turned on, then choose Runtime → Run all.

### Tests

```bash
cd backend
python -m pytest -q
```

The tests cover section splitting (text and PDF), study-day math, repeating visits, schedule totals, the calendar file format, number grounding, the day-math fix, payment totals, home activities, the weekly earnings table, malformed AI output, retries, the API, the website pages, the usage limits and caching. No API key is needed.

---

## Deployment

The live site runs on [Render](https://render.com) and redeploys automatically on every push to `main`.

1. On Render, choose **New → Blueprint** and pick this repository. Render reads `render.yaml` and asks for `ANTHROPIC_API_KEY`, which is stored by Render and never in the repo.
   - To use a Meta key instead, open the service's **Environment** tab, delete `ANTHROPIC_API_KEY`, and add `MODEL_API_KEY`.
   - Manual setup: **New → Web Service**, build command `pip install -r requirements.txt`, start command `cd backend && uvicorn app:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips "*"`, instance type *Free*.
2. Render's free tier sleeps after 15 minutes without visitors and takes about a minute to wake up.

**Protecting the API key:** each new form costs one AI call. The site limits each visitor to `PLANS_PER_VISITOR_PER_HOUR` (default 10) and the whole site to `PLANS_PER_DAY` (default 200). Both can be changed in Render's Environment tab.

---

## Metrics

- **Number grounding rate:** share of extracted numbers found in their cited section (shown in "What we double-checked").
- **Day-math corrections:** how often code had to fix the AI's study-day arithmetic.
- **Payment consistency:** whether per-visit payments match the stated total.
- **Visit recall:** on hand-labelled test forms, share of real visits the planner found.
- **Cost:** one AI call per form; date changes and calendar files are free.

## Limitations

- Dates are estimates. Real visit dates are set by the study team, and forms usually give windows, not exact days.
- Timing words like "2 weeks after your last dose" can't be checked by code, so the AI's day number is used as is.
- Scanned PDFs without a text layer aren't supported yet.
- The number check confirms that a number appears in the cited section, not that it's attached to the right thing.
- Only test with sample or de-identified forms.

---

## Product evolution

1. **Original MVP:** one AI call that summarized a consent form in plain language.
2. **Small-group prototypes:** three directions explored by the class groups. <!-- Name each prototype and say what you kept from it. -->
3. **Final product (ClearConsent Trial Planner):** narrowed to the practical "what will this cost me in time, money and effort" question; added structured extraction, code verification, real dates, payments and a calendar export.

## Product roadmap

<!-- DRAFT: edit to match your two-page roadmap PDF. -->

**Now (shipped)**
- Consent form → checked visit plan, payments, rules, rights and calendar file
- Desktop and mobile website, demo mode, usage limits

**Next (0–3 months)**
- OCR so scanned PDFs work
- Check that each number is attached to the right item, not just present in the section
- Spanish and other languages; read-aloud for accessibility
- Show a reading-level score for every plain-language summary

**Later (3–12 months)**
- Compare two studies side by side
- Pilot with a university research office or patient advocacy group, measuring visit recall and user understanding
- Share a plan with a family member or caregiver
- Partner integrations: trial registries (ClinicalTrials.gov) and research-site scheduling

**Success measures**
- Visit recall and number grounding above 95% on labelled forms
- Users answering comprehension questions correctly after using ClearConsent vs. the form alone
