# ClearConsent Trial Planner (prototype)

Clinical trial consent forms are long, and the practical details are buried: how many visits, what happens at each one, how much time it takes, what you're paid, and what rules you have to follow. The Trial Planner reads a research consent form and turns it into a plan you can act on:

- every visit on a timeline, with estimated dates based on when you'd start
- what happens at each visit and how to prepare (for example fasting)
- home activities (surveys, diaries, check-ins) and what each one pays
- payments side by side with the timeline, plus a week-by-week table with a running total
- total time, number of visits, and total payments
- daily tasks, rules, your rights, and who to call
- questions to ask the study team about things the form leaves unclear
- a calendar file (.ics) to import into Google, Apple or Outlook calendars

Every detail links back to the section of the form it came from. It does not give medical advice or say whether to join.

USC AI Minor Capstone, TAC 459 · Prototype built on the ClearConsent MVP

## Why this isn't just a chatbot

The MVP made one AI call and showed what came back. The Trial Planner is a pipeline where the AI does one narrow job and plain code does the rest, including checking the AI:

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

Changing the start date reruns step 4 only. It's instant and makes no AI call.

The demo plan for the sample form includes one planted mistake (Week 8 listed as Day 56 instead of Day 57) so you can see the math check catch and fix it.

## Project structure

```
clearconsent-trial-planner/
├── backend/
│   ├── app.py          # FastAPI server: pages, API, QR page, usage limits
│   ├── extraction.py   # PDF/text -> numbered sections (shared with the MVP, plus visit splitting)
│   ├── planner.py      # prompt, tool schema, AI call, demo plan
│   ├── verify.py       # checks the AI's answer against the form
│   ├── schedule.py     # study days -> dates, totals, .ics calendar
│   ├── readability.py  # checks if language is readable at an 8th grade level
│   └── tests/test_planner.py
├── frontend/
│   ├── landing.html    # home page (/)
│   └── plan.html       # the planner (/plan; /plan?sample=1 runs the example)
├── render.yaml         # one-click setup for hosting on Render
├── sample_forms/       # fictional test forms (.txt and .pdf):
│                       #   sample_trial_consent: blood pressure study (works in demo mode)
│                       #   test_trial_consent_knee: knee injection study (needs an API key; payments
│                       #   deliberately don't add up to the stated total, to test that check)
├── ClearConsent_Trial_Planner_Colab.ipynb
├── requirements.txt
└── .env.example
```

## Setup and run

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # paste ONE key: ANTHROPIC_API_KEY or MODEL_API_KEY
cd backend
uvicorn app:app --reload
```

Open http://localhost:8000 for the home page, or http://localhost:8000/plan?sample=1 to go straight to the example. Without a key it runs in demo mode with a pre-written plan for the sample form.

**Google Colab:** upload `ClearConsent_Trial_Planner_Colab.ipynb`, add `ANTHROPIC_API_KEY` or `MODEL_API_KEY` under the key icon (Secrets) with notebook access on, then Runtime → Run all.


## Put the website online (free, about 15 minutes)

The site is ready to host on [Render](https://render.com), which runs Python web apps straight from a GitHub repo.

1. **Put the project on GitHub.** Create a new repository, then use *Add file → Upload files* and drag in everything inside the `clearconsent-trial-planner` folder (so `render.yaml` and `requirements.txt` sit at the top level of the repo). Don't upload a `.env` file.
2. **Create the site on Render.** Sign up at render.com with your GitHub account, then click **New → Blueprint** and pick the repository. Render reads `render.yaml` and asks for `ANTHROPIC_API_KEY`: paste your key there (it's stored by Render, never in the repo). Click **Deploy**.
   - Using a Meta key instead? After the first deploy, open the service's **Environment** tab, delete `ANTHROPIC_API_KEY`, and add `MODEL_API_KEY`.
   - Prefer clicking through? Choose **New → Web Service**, pick the repo, and set *Build command* `pip install -r requirements.txt` and *Start command* `cd backend && uvicorn app:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips "*"`, instance type *Free*, plus the API key under *Environment*.
3. **Open your site.** Render gives you an address like `https://clearconsent-xxxx.onrender.com`. Every push to GitHub redeploys it automatically.
4. **For the presentation,** open `/qr` on your site: it shows QR codes for the example and the home page, built for your site's own address.

**Free-tier note:** Render's free web services go to sleep after 15 minutes without visitors and take about a minute to wake up. Open the site a few minutes before you present.

**Protecting your API key:** anyone with the link can use the site, and each new form costs one AI call. The site limits each visitor to `PLANS_PER_VISITOR_PER_HOUR` (default 10) and the whole site to `PLANS_PER_DAY` (default 200); change them in Render's Environment tab. Uploading the same form again is answered from memory without a new AI call, so a room full of people trying the example costs about one call.

## Tests

```bash
cd backend
python -m pytest -q
```

33 tests cover section splitting (text and PDF), study-day math, repeating visits, schedule totals, the calendar file format, number grounding, the day-math fix, payment totals, home activities, the weekly earnings table, malformed AI output, retries, the API, the website pages, the usage limits and caching. No API key needed.

## API

| Route | What it does |
|---|---|
| `POST /api/plan` | Form data: `file` (PDF/.txt) or `text`, optional `start_date` (YYYY-MM-DD). Returns the checked plan, schedule, checks, and sections. |
| `POST /api/schedule` | JSON `{start_date, visits}`. Recomputes dates and totals. No AI call. |
| `POST /api/calendar` | JSON `{start_date, visits, title}`. Returns an .ics calendar file. |

## Metrics we can report

- **Number grounding rate:** share of extracted numbers found in their cited section (shown in "What we double-checked").
- **Day-math corrections:** how often code had to fix the AI's study-day arithmetic.
- **Payment consistency:** whether per-visit payments match the stated total.
- **Visit recall:** on hand-labelled test forms, share of real visits the planner found.
- **Cost:** one AI call per form (about 3,000 to 8,000 input tokens for a typical form); date changes and calendar files are free.

## Limitations

- Dates are estimates. Real visit dates are set by the study team, and the form usually gives windows, not exact days.
- Timing words like "2 weeks after your last dose" can't be checked by code, so the AI's day number is used as is.
- Scanned PDFs without a text layer aren't supported yet.
- The number check confirms a number appears in the cited section, not that it's attached to the right thing.
- Only test with sample or de-identified forms.
