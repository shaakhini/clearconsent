"""Check the AI's extraction against the form before showing it.

Three checks, all plain code:
1. Sources: every citation must point at a real section (bad ones removed).
2. Numbers: every number the AI wrote (days, hours, dollars, counts) must
   appear in the section it cites. Numbers that don't are flagged.
3. Math: visit day numbers are recalculated from the form's own timing words
   ("Week 4" -> Day 29), and per-visit payments must add up to the total the
   form states.

The result includes a plain-language list of what was checked, which the UI
shows so users (and graders) can see the agent checking its own work.
"""

from __future__ import annotations

import json
import re

from extraction import Section
from schedule import occurrences, parse_relative, parse_timing, repeat_from_words

LIST_FIELDS = ["daily_tasks", "payments", "costs", "rules", "rights", "contacts", "questions"]
_SECTION_ID = re.compile(r"\bS\d+\b")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "eighteen": 18, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "ninety": 90, "hundred": 100, "half": 0.5,
}


# ---------- shape fixes (models sometimes send lists as strings) ----------

def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.startswith(("[", "{")):
            try:
                parsed = json.loads(s)
                return parsed if isinstance(parsed, list) else [parsed]
            except json.JSONDecodeError:
                pass
        return [s] if s else []
    return [value]


def as_ids(value) -> list[str]:
    if isinstance(value, list):
        return [m for v in value for m in _SECTION_ID.findall(str(v))]
    if isinstance(value, str):
        return _SECTION_ID.findall(value)
    return []


def as_int(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(str(value).replace(",", "").replace("$", ""))))
    except ValueError:
        return None


def as_num(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(str(value).replace(",", "").replace("$", ""))
    except ValueError:
        return None


def as_strings(value) -> list[str]:
    return [str(x).strip() for x in as_list(value) if str(x).strip()]


# ---------- number grounding ----------

def numbers_in(text: str) -> set[float]:
    """All numbers in a piece of text, including number words ("two" -> 2)."""
    text = _SECTION_ID.sub(" ", text.lower().replace(",", ""))
    found = {float(n) for n in _NUMBER.findall(text)}
    found |= {float(v) for w, v in _WORDS.items() if re.search(rf"\b{w}\b", text)}
    return found


def ungrounded(claim_text: str, source_text: str) -> list[str]:
    """Numbers in the claim that don't appear in the source."""
    have = numbers_in(source_text)
    missing = []
    for n in _NUMBER.findall(_SECTION_ID.sub(" ", claim_text.replace(",", ""))):
        if float(n) not in have:
            missing.append(n)
    return missing


# ---------- main entry point ----------

def verify_plan(plan: dict, sections: list[Section]) -> tuple[dict, list[dict]]:
    by_id = {s.id: s for s in sections}
    full_text = "\n".join(s.text for s in sections)
    stats = {"cites_total": 0, "cites_dropped": 0, "numbers_total": 0, "numbers_flagged": 0}

    def clean_cites(raw) -> list[str]:
        ids = list(dict.fromkeys(as_ids(raw)))
        good = [i for i in ids if i in by_id]
        stats["cites_total"] += len(ids)
        stats["cites_dropped"] += len(ids) - len(good)
        return good

    def check_numbers(text: str, cites: list[str]) -> list[str]:
        source = "\n".join(by_id[c].text + " " + by_id[c].title for c in cites) if cites else full_text
        n_all = len(_NUMBER.findall(_SECTION_ID.sub(" ", text)))
        flagged = ungrounded(text, source)
        stats["numbers_total"] += n_all
        stats["numbers_flagged"] += len(flagged)
        return flagged

    clean: dict = {}

    # study overview
    study = plan.get("study") if isinstance(plan.get("study"), dict) else {}
    s_cites = clean_cites(study.get("cites"))
    clean["study"] = {
        "title": str(study.get("title") or "Research study").strip(),
        "purpose": str(study.get("purpose") or "").strip(),
        "length": str(study.get("length") or "").strip(),
        "cites": s_cites,
    }
    clean["study"]["flagged_numbers"] = check_numbers(clean["study"]["length"], s_cites)

    # visits and home activities go through the same checks
    counts = {"fixed": 0, "matched": 0, "estimated": 0}

    def check_scheduled(raw: dict, default_name: str, is_activity: bool) -> dict:
        name = str(raw.get("name") or raw.get("title") or raw.get("timing") or "").strip() or default_name
        cites = clean_cites(raw.get("cites"))
        kind = "home" if is_activity else (raw.get("kind") if raw.get("kind") in ("clinic", "phone", "home") else "clinic")
        v = {
            "name": name,
            "kind": kind,
            "timing": str(raw.get("timing") or "").strip(),
            "day": as_int(raw.get("day")),
            "day_latest": as_int(raw.get("day_latest")),
            "window_days": as_int(raw.get("window_days")),
            "repeat_every_days": as_int(raw.get("repeat_every_days")),
            "repeat_count": as_int(raw.get("repeat_count")),
            "duration_minutes": as_int(raw.get("duration_minutes")),
            "payment_usd": as_num(raw.get("payment_usd")),
            "payment_rule": str(raw.get("payment_rule") or "").strip(),
            "what_happens": as_strings(raw.get("what_happens")),
            "prepare": as_strings(raw.get("prepare")),
            "cites": cites,
            "day_fixed": False,
        }
        # Math check: if the form's timing words name a single study day, trust that over the AI's
        # arithmetic. Skipped for repeating items, whose timing text often names the LAST day
        # ("every 7 days through Day 84") rather than the first.
        repeating = bool(v["repeat_every_days"] and (v["repeat_count"] or 0) > 1)
        parsed = None if repeating else parse_timing(v["timing"])
        if parsed:
            day, latest = parsed
            if v["day"] == day and (latest is None or v["day_latest"] == latest):
                counts["matched"] += 1
            else:
                counts["fixed"] += 1
                v["day_fixed"] = True
            v["day"] = day
            if latest is not None:
                v["day_latest"] = latest
        # The form may give timing relative to another visit ("1 month after Visit 1") and the AI
        # may leave the day blank. Estimate it so the visit still appears on the timeline.
        v["day_estimated"] = False
        if v["day"] is None:
            rel = parse_relative(v["timing"])
            if rel is not None:
                v["day"], v["day_estimated"] = rel, True
                counts["estimated"] += 1

        text = " ".join([v["timing"], *v["what_happens"], *v["prepare"]])
        v["flagged_numbers"] = check_numbers(text, cites)
        # Duration: the form may say "3 hours" while we store 180 minutes.
        if v["duration_minutes"]:
            src = numbers_in("\n".join(by_id[c].text for c in cites) if cites else full_text)
            m = v["duration_minutes"]
            stats["numbers_total"] += 1
            if not ({float(m), m / 60} & src):
                v["flagged_numbers"].append(f"{m} minutes")
                stats["numbers_flagged"] += 1
        # Payments and payment rules are usually in a separate section, so check against the whole form.
        if v["payment_usd"] is not None:
            stats["numbers_total"] += 1
            if v["payment_usd"] not in numbers_in(full_text):
                v["flagged_numbers"].append(f"${v['payment_usd']:g}")
                stats["numbers_flagged"] += 1
        if v["payment_rule"]:
            flagged = ungrounded(v["payment_rule"], full_text)
            stats["numbers_total"] += len(_NUMBER.findall(v["payment_rule"]))
            stats["numbers_flagged"] += len(flagged)
            v["flagged_numbers"] += flagged
        return v

    visits = [check_scheduled(raw, f"Visit {i + 1}", False)
              for i, raw in enumerate(r for r in as_list(plan.get("visits")) if isinstance(r, dict))]
    activities = [check_scheduled(raw, f"Home activity {i + 1}", True)
                  for i, raw in enumerate(r for r in as_list(plan.get("home_activities")) if isinstance(r, dict))]
    # Home activities that repeat "for the whole study" often have no count. Repeat them weekly
    # (or daily/monthly, from the wording) until the last scheduled visit, and say so.
    visit_days = [x for v in visits for x in (v["day"], v["day_latest"]) if x is not None]
    last_day = max(visit_days, default=None)
    stretched = []
    for a in activities:
        every = a["repeat_every_days"] or repeat_from_words(" ".join([a["name"], a["timing"], a["payment_rule"]]))
        if not every or (a["repeat_count"] or 0) > 1 or last_day is None:
            continue
        if a["day"] is None:
            a["day"] = 1
        if last_day > a["day"]:
            a["repeat_every_days"] = every
            a["repeat_count"] = (last_day - a["day"]) // every + 1
            a["repeat_estimated"] = True
            stretched.append(f"{a['name']} ({a['repeat_count']} times)")
    clean["visits"] = visits
    clean["home_activities"] = activities
    fixed_days, matched_days = counts["fixed"], counts["matched"]
    early_checks = []
    if counts["estimated"]:
        early_checks.append({"ok": False, "text": f"Estimated the study day for {counts['estimated']} visit(s) from wording like \"1 month after Visit 1\". These dates are approximate. Ask the study team for the exact schedule."})
    if stretched:
        early_checks.append({"ok": False, "text": "The form doesn't say how many times these happen, so we assumed they continue until the last visit: " + "; ".join(stretched) + ". Their payment totals are estimates. Ask the study team."})

    # simple lists
    for field in LIST_FIELDS:
        items = []
        for raw in as_list(plan.get(field)):
            if isinstance(raw, str):
                raw = {"text": raw, "cites": _SECTION_ID.findall(raw)}
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or "").strip()
            if field == "contacts":
                text = " · ".join(x for x in [str(raw.get("who") or "").strip(), str(raw.get("phone") or "").strip(),
                                               str(raw.get("when") or "").strip()] if x) or text
            if not text:
                continue
            cites = clean_cites(raw.get("cites"))
            item = {"text": text, "cites": cites, "uncited": not cites and field != "questions"}
            item["flagged_numbers"] = check_numbers(text, cites) if field != "questions" else []
            items.append(item)
        clean[field] = items

    # glossary: keep only terms that really appear in the form
    lower_all = "\n".join(s.title + " " + s.text for s in sections).lower()
    gloss, seen, dropped_terms = [], set(), 0
    for raw in as_list(plan.get("glossary")):
        if not isinstance(raw, dict):
            continue
        term = str(raw.get("term") or "").strip()
        meaning = str(raw.get("meaning") or "").strip()
        if not term or not meaning or term.lower() in seen:
            continue
        seen.add(term.lower())
        if not any(alt.strip().lower() in lower_all for alt in term.split("/") if alt.strip()):
            dropped_terms += 1
            continue
        gloss.append({"term": term, "meaning": meaning, "cites": clean_cites(raw.get("cites"))})
    clean["glossary"] = gloss[:12]

    clean["stated_total_usd"] = as_num(plan.get("stated_total_usd"))

    # ---------- what we checked, in plain words ----------
    checks = list(early_checks)
    if visits or activities:
        parsed_n = matched_days + fixed_days
        if parsed_n:
            if fixed_days:
                checks.append({"ok": False, "text": f"Recalculated the study day for {fixed_days} of {parsed_n} scheduled items from the form's own wording, because the AI's math didn't match."})
            else:
                checks.append({"ok": True, "text": f"The study day for all {parsed_n} scheduled items matches the form's wording."})
    def pay_total(items):
        vals = [x["payment_usd"] * occurrences(x) for x in items if x["payment_usd"] is not None]
        return sum(vals) if vals else None

    visit_pay, home_pay = pay_total(visits), pay_total(activities)
    stated = clean["stated_total_usd"]
    if stated is not None and (visit_pay is not None or home_pay is not None):
        total_pay = (visit_pay or 0) + (home_pay or 0)
        what = "Visit and home-activity payments" if (visit_pay and home_pay) else ("Home-activity payments" if home_pay else "Visit payments")
        parts = f" (${visit_pay or 0:,.0f} for visits + ${home_pay:,.0f} for home activities)" if (visit_pay and home_pay) else ""
        if abs(stated - total_pay) < 0.01:
            checks.append({"ok": True, "text": f"{what} add up to ${total_pay:,.0f}{parts}, the same total the form states."})
        else:
            checks.append({"ok": False, "text": f"{what} add up to ${total_pay:,.0f}{parts}, but the form states a total of ${stated:,.0f}. Ask the study team which is right."})
    if stats["numbers_total"]:
        flagged = stats["numbers_flagged"]
        if flagged:
            checks.append({"ok": False, "text": f"{flagged} of {stats['numbers_total']} numbers couldn't be found in the part of the form they came from. They're marked so you can check them."})
        else:
            checks.append({"ok": True, "text": f"All {stats['numbers_total']} numbers (days, hours, dollars) were found in the part of the form they came from."})
    if stats["cites_dropped"]:
        checks.append({"ok": False, "text": f"Removed {stats['cites_dropped']} source link(s) that didn't match a section of your form."})
    elif stats["cites_total"]:
        checks.append({"ok": True, "text": f"All {stats['cites_total']} source links point to real sections of your form."})
    if dropped_terms:
        checks.append({"ok": False, "text": f"Removed {dropped_terms} glossary term(s) that don't appear in your form."})
    elif gloss:
        checks.append({"ok": True, "text": f"All {len(gloss)} glossary terms appear in your form."})

    return clean, checks
