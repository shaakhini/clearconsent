"""AI step: pull a structured study plan out of a research consent form.

The model does one job here: read the form and fill in a fixed structure
(visits, payments, rules, rights...). It does NOT do the date math, totals or
calendar; plain code does that afterwards (schedule.py), and other code checks
the model's answer against the form (verify.py).
"""

from __future__ import annotations

import json
import os
import re

from extraction import Section

ANTHROPIC_DEFAULT_MODEL = "claude-haiku-5-5"
META_BASE_URL = "https://api.meta.ai"
META_DEFAULT_MODEL = "muse-spark-1.1"

SYSTEM_PROMPT = """You help people understand what joining a clinical trial would involve, using their research consent form.

Your job is to EXTRACT information from the form into the submit_trial_plan tool. Rules:
- Use ONLY what the form says. If something isn't in the form, leave it out or use null. Never guess numbers, dates, or amounts.
- Write every text field in plain language at a 6th-grade reading level. Explain medical terms in the same sentence (for example "ECG (a test of your heart's rhythm)").
- Every item must cite the section ids it came from, like ["S5"].
- visits: list EVERY in-person visit and phone call separately, in order. Copy the form's own timing words into "timing" (for example "Week 4" or "Day -28 to Day -1").
  - "day" is the study day. Day 1 is the first day of treatment, days before it are negative (Day -1 is the day before Day 1), and Week N is Day 7N+1.
  - Use "day_latest" for a range ("Day -28 to Day -1" -> day -28, day_latest -1) and "window_days" for "within 3 days before or after".
  - Only use repeat_every_days / repeat_count for visits the form describes as repeating ("every 4 weeks for 6 months").
  - If the timing is relative ("1 month after Visit 1", "6 months after your first dose"), still fill in "day", counting the first dose or first visit as Day 1 and a month as 30 days.
  - duration_minutes: convert "about 3 hours" to 180. Use null if the form doesn't say.
  - payment_usd: what the form says is paid for that visit, or null.
- home_activities: activities done at home that the form schedules or pays for (surveys, diaries, app check-ins, home samples). Do not put these in visits.
  - For repeating ones give the FIRST study day in "day", plus repeat_every_days and repeat_count (for example a survey every 7 days from Day 7 to Day 84 -> day 7, repeat_every_days 7, repeat_count 12).
  - If the form says it repeats for the whole study ("weekly for the length of the study") without a count, set repeat_count so it continues until the last visit.
  - A daily diary paid per complete week is ONE activity per week: day 7, repeat_every_days 7, with payment_usd for the week and payment_rule "only if all 7 daily entries are complete".
  - payment_usd is the amount for ONE completion. payment_rule explains any condition, in plain words. Use null if the activity isn't paid.
- daily_tasks: unpaid routines to do at home (daily pills, avoiding foods), with how long they take if stated.
- payments, costs: money paid to the person, and anything they or their insurance must pay.
- rules: things they must do or avoid during the study (foods, medicines, birth control, other studies).
- rights: being voluntary, stopping anytime, what happens to data, injury coverage.
- contacts: who to call, the phone number exactly as written, and when.
- stated_total_usd: the most the person can be paid in total (visits plus home activities), if the form states it.
- questions: 3 to 6 questions the person could ask the study team about things the form leaves unclear (for example missing visit times, who pays for travel, what happens after the study). These may cite the section that prompted them.
- glossary: 4 to 10 medical or research terms that are actually written in the form (for example "placebo" or "ECG"). Give each a one-sentence meaning at a 6th-grade level and cite the section where the term appears. This is the one field where you may use general knowledge for the meaning, but the term itself must appear in the form.
- Do not give medical advice or say whether the person should join."""

_ITEM = {
    "type": "object",
    "properties": {"text": {"type": "string"}, "cites": {"type": "array", "items": {"type": "string"}}},
    "required": ["text", "cites"],
}
_VISIT = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Short name, e.g. 'Screening visit' or 'Week 4 visit'."},
        "kind": {"type": "string", "enum": ["clinic", "phone", "home"]},
        "timing": {"type": "string", "description": "The form's own timing words."},
        "day": {"type": ["integer", "null"]},
        "day_latest": {"type": ["integer", "null"]},
        "window_days": {"type": ["integer", "null"]},
        "repeat_every_days": {"type": ["integer", "null"]},
        "repeat_count": {"type": ["integer", "null"]},
        "duration_minutes": {"type": ["integer", "null"]},
        "payment_usd": {"type": ["number", "null"]},
        "what_happens": {"type": "array", "items": {"type": "string"}},
        "prepare": {"type": "array", "items": {"type": "string"}, "description": "What to do before the visit, e.g. fasting."},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "kind", "timing", "day", "duration_minutes", "what_happens", "prepare", "cites"],
}
_ACTIVITY = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Short name, e.g. 'Weekly symptom survey'."},
        "timing": {"type": "string", "description": "The form's own timing words."},
        "day": {"type": ["integer", "null"], "description": "First study day it is due."},
        "repeat_every_days": {"type": ["integer", "null"]},
        "repeat_count": {"type": ["integer", "null"]},
        "duration_minutes": {"type": ["integer", "null"], "description": "Time for one completion."},
        "payment_usd": {"type": ["number", "null"], "description": "Paid for ONE completion."},
        "payment_rule": {"type": "string", "description": "Any condition for being paid, in plain words."},
        "what_happens": {"type": "array", "items": {"type": "string"}},
        "cites": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["name", "timing", "day", "payment_usd", "cites"],
}
_CONTACT = {
    "type": "object",
    "properties": {"who": {"type": "string"}, "phone": {"type": "string"}, "when": {"type": "string"},
                   "cites": {"type": "array", "items": {"type": "string"}}},
    "required": ["who", "cites"],
}
PLAN_TOOL = {
    "name": "submit_trial_plan",
    "description": "Submit the structured plan extracted from the research consent form.",
    "input_schema": {
        "type": "object",
        "properties": {
            "study": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Plain-language name of the study."},
                    "purpose": {"type": "string"},
                    "length": {"type": "string", "description": "How long participation lasts, as the form says."},
                    "cites": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "purpose", "length", "cites"],
            },
            "visits": {"type": "array", "items": _VISIT},
            "home_activities": {"type": "array", "items": _ACTIVITY},
            "daily_tasks": {"type": "array", "items": _ITEM},
            "payments": {"type": "array", "items": _ITEM},
            "stated_total_usd": {"type": ["number", "null"]},
            "costs": {"type": "array", "items": _ITEM},
            "rules": {"type": "array", "items": _ITEM},
            "rights": {"type": "array", "items": _ITEM},
            "contacts": {"type": "array", "items": _CONTACT},
            "questions": {"type": "array", "items": _ITEM},
            "glossary": {"type": "array", "items": {
                "type": "object",
                "properties": {"term": {"type": "string"}, "meaning": {"type": "string"},
                               "cites": {"type": "array", "items": {"type": "string"}}},
                "required": ["term", "meaning", "cites"]}},
        },
        "required": ["study", "visits", "home_activities", "daily_tasks", "payments", "costs", "rules", "rights", "contacts", "questions"],
    },
}


def provider() -> str:
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.getenv("MODEL_API_KEY"):
        return "meta"
    return "demo"


def build_user_prompt(sections: list[Section]) -> str:
    parts = ["Here is the research consent form, split into sections:\n"]
    parts += [f"[{s.id}] {s.title}\n{s.text}\n" for s in sections]
    parts.append("Extract the study plan using the submit_trial_plan tool.")
    return "\n".join(parts)


def _parse_text_json(text: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1:
        raise ValueError("The AI didn't return a plan")
    return json.loads(text[start : end + 1])


def read_response(response) -> dict:
    for block in response.content:
        if getattr(block, "type", "") == "tool_use" and isinstance(getattr(block, "input", None), dict):
            return block.input
    if getattr(response, "stop_reason", "") == "max_tokens":
        raise ValueError("The plan was too long and got cut off")
    return _parse_text_json("".join(getattr(b, "text", "") for b in response.content if getattr(b, "type", "") == "text"))


def extract_plan(sections: list[Section]) -> tuple[dict, dict]:
    """Returns (raw_plan, meta). Demo mode when no API key is set."""
    which = provider()
    if which == "demo":
        return demo_plan(sections), {"mode": "demo", "model": None}

    import anthropic

    if which == "anthropic":
        model = os.getenv("ANTHROPIC_MODEL", ANTHROPIC_DEFAULT_MODEL)
        client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    else:
        model = os.getenv("META_MODEL", META_DEFAULT_MODEL)
        client = anthropic.Anthropic(base_url=META_BASE_URL, auth_token=os.environ["MODEL_API_KEY"], api_key=None)

    request = dict(
        model=model,
        max_tokens=12000,
        system=SYSTEM_PROMPT,
        tools=[PLAN_TOOL],
        tool_choice={"type": "tool", "name": PLAN_TOOL["name"]},
        messages=[{"role": "user", "content": build_user_prompt(sections)}],
    )
    tokens_in = tokens_out = 0
    for attempt in range(2):
        response = client.messages.create(**request)
        usage = getattr(response, "usage", None)
        tokens_in += getattr(usage, "input_tokens", 0) or 0
        tokens_out += getattr(usage, "output_tokens", 0) or 0
        try:
            plan = read_response(response)
            break
        except ValueError as e:
            if attempt == 1:
                raise
    return plan, {"mode": "live", "provider": which, "model": model,
                  "input_tokens": tokens_in, "output_tokens": tokens_out, "attempts": attempt + 1}


# ---------------------------------------------------------------------------
# Demo mode: a hand-written plan for the sample trial form, so the app runs
# without an API key. Day numbers are left for the code to check, and one is
# deliberately off (Week 8 says Day 56) to show the math check fixing it.
# ---------------------------------------------------------------------------

def _sid(sections: list[Section], *words: str) -> list[str]:
    for s in sections:
        if any(w in s.title.lower() for w in words):
            return [s.id]
    return []


def demo_plan(sections: list[Section]) -> dict:
    text = " ".join(s.text for s in sections).lower()
    if "exz-101" not in text:
        first = [sections[0].id] if sections else []
        return {"study": {"title": "Demo mode: no API key found", "purpose": "Without an API key, the planner can only show the built-in sample form. Add ANTHROPIC_API_KEY or MODEL_API_KEY (in Colab: key icon, then turn on Notebook access for this notebook), restart, and try again.", "length": "", "cites": first},
                "visits": [], "home_activities": [], "daily_tasks": [], "payments": [], "costs": [], "rules": [], "rights": [], "contacts": [], "questions": [], "glossary": []}

    why, howlong, what = _sid(sections, "why"), _sid(sections, "how long"), _sid(sections, "what will happen")
    # Visits: each labelled visit paragraph is its own section; fall back to a single "schedule" section.
    sched = _sid(sections, "schedule")
    screen = _sid(sections, "screening") or sched
    day1 = _sid(sections, "day 1 visit", "baseline") or sched
    weeks = _sid(sections, "week 2") or sched
    wk12 = _sid(sections, "week 12") or sched
    phone = _sid(sections, "telephone") or sched
    resp, paid, cost = _sid(sections, "responsib"), _sid(sections, "paid"), _sid(sections, "cost")
    injury, stop, contact = _sid(sections, "injur"), _sid(sections, "stop"), _sid(sections, "contact")
    return {
        "study": {
            "title": "Testing a new blood pressure medicine (EXZ-101)",
            "purpose": "To see if an experimental medicine called EXZ-101 is safe and lowers blood pressure. It is not approved by the FDA yet. About 120 people will take part.",
            "length": "About 18 weeks, with 6 visits at the clinic and 1 phone call.",
            "cites": why + howlong,
        },
        "visits": [
            {"name": "Screening visit", "kind": "clinic", "timing": "Day -28 to Day -1", "day": -28, "day_latest": -1,
             "duration_minutes": 180, "payment_usd": 75,
             "what_happens": ["Questions about your health and medicines", "Physical exam and blood pressure check", "ECG (a test of your heart's rhythm)", "Blood and urine samples", "Pregnancy test, if you can become pregnant"],
             "prepare": ["Don't eat or drink anything except water for 8 hours before"], "cites": screen},
            {"name": "Day 1 visit (first dose)", "kind": "clinic", "timing": "Day 1", "day": 1, "duration_minutes": 240, "payment_usd": 75,
             "what_happens": ["Blood pressure check and blood samples", "You take your first pill at the clinic", "The team watches you for 2 hours after", "You get a home blood pressure monitor and diary"],
             "prepare": [], "cites": day1},
            {"name": "Week 2 visit", "kind": "clinic", "timing": "Week 2", "day": 15, "window_days": 3, "duration_minutes": 60, "payment_usd": 75,
             "what_happens": ["Blood pressure check", "The team reviews your diary and counts leftover pills", "Questions about side effects"], "prepare": ["Bring your diary and pill bottle"], "cites": weeks},
            {"name": "Week 4 visit", "kind": "clinic", "timing": "Week 4", "day": 29, "window_days": 3, "duration_minutes": 60, "payment_usd": 75,
             "what_happens": ["Blood pressure check", "Diary review and pill count", "Questions about side effects", "Blood samples (this visit only)"], "prepare": ["Bring your diary and pill bottle"], "cites": weeks},
            {"name": "Week 8 visit", "kind": "clinic", "timing": "Week 8", "day": 56, "window_days": 3, "duration_minutes": 60, "payment_usd": 75,
             "what_happens": ["Blood pressure check", "Diary review and pill count", "Questions about side effects"], "prepare": ["Bring your diary and pill bottle"], "cites": weeks},
            {"name": "Week 12 visit (last treatment visit)", "kind": "clinic", "timing": "Week 12", "day": 85, "window_days": 3, "duration_minutes": 120, "payment_usd": 75,
             "what_happens": ["Physical exam and ECG", "Blood and urine samples", "You return leftover pills and your diary"],
             "prepare": ["Don't eat or drink anything except water for 8 hours before", "Bring your pills and diary"], "cites": wk12},
            {"name": "Phone check-in", "kind": "phone", "timing": "Week 14", "day": 99, "duration_minutes": 15, "payment_usd": 25,
             "what_happens": ["Someone from the study calls to ask about your health and side effects"], "prepare": [], "cites": phone},
        ],
        "home_activities": [
            {"name": "Weekly symptom survey", "timing": "Day 7, Day 14, and every 7 days through Day 84", "day": 7,
             "repeat_every_days": 7, "repeat_count": 12, "duration_minutes": 10, "payment_usd": 10,
             "payment_rule": "Paid for each survey you complete.",
             "what_happens": ["A short survey on your phone about any symptoms"], "cites": what + paid},
            {"name": "Complete diary week", "timing": "Each treatment week", "day": 7,
             "repeat_every_days": 7, "repeat_count": 12, "duration_minutes": None, "payment_usd": 5,
             "payment_rule": "Only if all 7 daily blood pressure entries that week are complete.",
             "what_happens": ["Check your blood pressure every morning and write it in your diary (about 5 minutes a day)"], "cites": what + paid},
        ],
        "daily_tasks": [
            {"text": "Take 1 pill every morning for 12 weeks.", "cites": what},
        ],
        "payments": [
            {"text": "$75 for each clinic visit and $25 for the phone call, up to $475 for visits.", "cites": paid},
            {"text": "$10 for each weekly survey (up to $120) and $5 for each week your diary is complete (up to $60).", "cites": paid},
            {"text": "Up to $655 in total.", "cites": paid},
            {"text": "Visit payments go on a debit card within 2 weeks after each visit. Home activity payments are added every 2 weeks.", "cites": paid},
            {"text": "Parking at the clinic is free.", "cites": paid},
            {"text": "If you leave early, you're paid for the visits you finished.", "cites": paid},
        ],
        "stated_total_usd": 655,
        "costs": [
            {"text": "The study medicine, blood pressure monitor, and study tests are free.", "cites": cost},
            {"text": "You or your insurance pay for your regular medical care that isn't part of the study.", "cites": cost},
        ],
        "rules": [
            {"text": "Don't take other blood pressure medicines unless the study doctor says so.", "cites": resp},
            {"text": "Avoid grapefruit and grapefruit juice.", "cites": resp},
            {"text": "Ask the study team before taking pain relievers like ibuprofen or naproxen.", "cites": resp},
            {"text": "Don't join another study that tests an experimental medicine.", "cites": resp},
            {"text": "If you can become pregnant, use birth control during the study and for 30 days after your last pill.", "cites": resp},
        ],
        "rights": [
            {"text": "Joining is your choice. You can stop at any time without losing any benefits you would normally have.", "cites": stop},
            {"text": "If you stop, tell the study team so they can do a final safety visit. Information already collected may still be used.", "cites": stop},
            {"text": "If the study hurts you, the team will help you get care. The sponsor may pay reasonable medical costs, but nothing else.", "cites": injury},
        ],
        "contacts": [
            {"who": "Study coordinator (questions or side effects)", "phone": "(555) 010-4477", "when": "Monday to Friday, 8 a.m. to 5 p.m.", "cites": contact},
            {"who": "Review board (your rights as a participant)", "phone": "(555) 010-2200", "when": "", "cites": contact},
        ],
        "questions": [
            {"text": "Can visits be scheduled early in the morning or on weekends?", "cites": weeks},
            {"text": "Will I find out whether I got the real medicine or the placebo after the study ends?", "cites": what},
            {"text": "What happens with my blood pressure care after the study is over?", "cites": []},
            {"text": "Is there help with travel costs other than parking?", "cites": paid},
            {"text": "If I feel dizzy or faint at home, what should I do and who do I call after hours?", "cites": contact},
        ],
        "glossary": [
            {"term": "hypertension", "meaning": "Another name for high blood pressure.", "cites": why},
            {"term": "investigational", "meaning": "Still being tested. It has not been approved for sale yet.", "cites": why},
            {"term": "randomly assigned", "meaning": "A computer picks your group by chance, like flipping a coin. You and the team don't choose.", "cites": what},
            {"term": "placebo", "meaning": "A pill that looks like the real one but has no medicine in it.", "cites": what},
            {"term": "ECG", "meaning": "A test that records your heart's rhythm using small stickers on your chest.", "cites": screen},
            {"term": "fast / fasting", "meaning": "Not eating or drinking anything except water for a set time before a test.", "cites": screen},
            {"term": "NSAIDs", "meaning": "A group of common pain medicines, like ibuprofen (Advil) and naproxen (Aleve).", "cites": resp},
            {"term": "IRB", "meaning": "A group of people who review studies to protect the people who take part.", "cites": contact},
        ],
    }
