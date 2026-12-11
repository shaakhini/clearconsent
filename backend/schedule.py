"""Turn extracted visits and home activities into dates, weekly earnings and a calendar file.

Everything in this file is plain code, not AI. Once the model has pulled the
visits and activities out of the form, the date math, payment totals, week-by-
week earnings and calendar are computed here, so they are exact and repeatable.

Study-day convention (the one most trial protocols use):
  Day 1  = the first day of treatment (the start date the user picks)
  Day -1 = the day before Day 1 (there is no Day 0)
  Week N = Day 7N + 1, so "Week 2" = Day 15
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone

MAX_VISIT_REPEATS = 60        # guard against a model asking for thousands of visits
MAX_ACTIVITY_REPEATS = 400    # home activities can be daily for a year
CALENDAR_MIN_INTERVAL = 7     # daily home activities would flood a calendar, so only weekly+ are added


# ---------- reading the form's own timing words ----------

_DAY_RANGE = re.compile(r"\bday\s*(-?\d+)\s*(?:to|through|-|–)\s*(?:day\s*)?(-?\d+)\b", re.I)
_DAY = re.compile(r"\bday\s*(-?\d+)\b", re.I)
_WEEK = re.compile(r"\bweek\s*(\d+)\b", re.I)
_MONTH = re.compile(r"\bmonth\s*(\d+)\b", re.I)
_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1}
_RELATIVE = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|an?)[\s-]*"
                       r"(day|week|month|year)s?\b(?:\s+(?:after|later|from|following|post))", re.I)
_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
_REPEAT_WORDS = [(re.compile(r"\b(daily|every day|each day)\b", re.I), 1),
                 (re.compile(r"\b(weekly|every week|each week|once a week)\b", re.I), 7),
                 (re.compile(r"\b(monthly|every month|each month|once a month)\b", re.I), 30)]


def parse_timing(timing: str | None) -> tuple[int, int | None] | None:
    """Read "Day 1", "Week 4", "Month 6" or "Day -28 to Day -1" into study days.

    Returns (day, day_latest) or None if the text doesn't name a study day.
    Used to double-check the day number the AI calculated.
    """
    if not timing:
        return None
    m = _DAY_RANGE.search(timing)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return (min(a, b), max(a, b))
    m = _DAY.search(timing)
    if m:
        return (int(m.group(1)), None)
    m = _WEEK.search(timing)
    if m:
        return (7 * int(m.group(1)) + 1, None)
    m = _MONTH.search(timing)
    if m:
        return (30 * int(m.group(1)) + 1, None)
    return None


def parse_relative(timing: str | None) -> int | None:
    """Read "1 month after Visit 1" or "six months after your first dose" as an approximate study day.

    Only used when the AI gave no day at all, and always marked as an estimate.
    """
    if not timing:
        return None
    m = _RELATIVE.search(timing)
    if not m:
        return None
    n = m.group(1).lower()
    n = int(n) if n.isdigit() else _NUM_WORDS[n]
    return 1 + n * _UNIT_DAYS[m.group(2).lower()]


def repeat_from_words(text: str) -> int | None:
    """'weekly' -> 7, 'daily' -> 1, 'monthly' -> 30."""
    for pattern, days in _REPEAT_WORDS:
        if pattern.search(text or ""):
            return days
    return None


def day_to_date(start: date, day: int) -> date:
    """Study day -> calendar date, with Day 1 = start and no Day 0."""
    return start + timedelta(days=day - 1 if day > 0 else day)


def study_week(day: int) -> int:
    """Week 1 = Days 1-7, Week 2 = Days 8-14 ... Anything before Day 1 is week 0."""
    return 0 if day < 1 else (day - 1) // 7 + 1


def occurrences(item: dict) -> int:
    every, count = item.get("repeat_every_days"), item.get("repeat_count")
    return int(count) if every and count and count > 1 else 1


# ---------- building the schedule ----------

def expand(items: list[dict], limit: int = MAX_VISIT_REPEATS) -> list[dict]:
    """Repeat items that say e.g. "every 4 weeks, 3 times" into separate dated items."""
    out = []
    for v in items:
        n = occurrences(v)
        if v.get("day") is not None and n > 1:
            every = int(v["repeat_every_days"])
            for i in range(min(n, limit)):
                copy = dict(v, day=v["day"] + i * every, name=f"{v['name']} ({i + 1} of {n})", base_name=v["name"])
                if v.get("day_latest") is not None:
                    copy["day_latest"] = v["day_latest"] + i * every
                out.append(copy)
        else:
            out.append(dict(v, base_name=v["name"]))
    return out


def _date_items(items: list[dict], start: date, limit: int) -> tuple[list[dict], list[dict]]:
    dated, undated = [], []
    for v in expand(items, limit):
        day = v.get("day")
        if day is None:
            undated.append(dict(v, date=None, earliest=None, latest=None))
            continue
        lo, hi = day, v.get("day_latest")
        w = v.get("window_days") or 0
        if hi is None and w:
            lo, hi = day - w, day + w
        latest = day_to_date(start, hi) if hi is not None else None
        dated.append(dict(v, date=day_to_date(start, day).isoformat(), earliest=day_to_date(start, lo).isoformat(),
                          latest=latest.isoformat() if latest else None))
    dated.sort(key=lambda v: v["earliest"])
    return dated, undated


def build_schedule(visits: list[dict], start: date, activities: list[dict] | None = None) -> dict:
    """Give every visit and home activity a date, then work out totals and week-by-week earnings."""
    v_dated, v_undated = _date_items(visits, start, MAX_VISIT_REPEATS)
    a_dated, a_undated = _date_items(activities or [], start, MAX_ACTIVITY_REPEATS)
    all_visits = v_dated + v_undated
    all_acts = a_dated + a_undated

    # ---- week-by-week ledger: what happens and what can be earned each study week ----
    weeks: dict[int, dict] = {}

    def bucket(day: int) -> dict:
        w = study_week(day)
        if w not in weeks:
            if w == 0:
                first = min(x["day"] for x in v_dated + a_dated if x["day"] < 1)
                label, d0, d1 = "Before Day 1", day_to_date(start, first), day_to_date(start, -1)
            else:
                d0, d1 = day_to_date(start, 7 * (w - 1) + 1), day_to_date(start, 7 * w)
                # Labelled by date, not "Week N": forms number weeks differently ("Week 2" = Day 15).
                label = f"Week of {d0:%b} {d0.day}"
            weeks[w] = {"week": w, "label": label, "start": d0.isoformat(), "end": d1.isoformat(),
                        "visits": [], "activities": {}, "visit_usd": 0.0, "home_usd": 0.0}
        return weeks[w]

    for v in v_dated:
        b = bucket(v["day"])
        b["visits"].append(v["name"])
        b["visit_usd"] += v.get("payment_usd") or 0
    for a in a_dated:
        b = bucket(a["day"])
        entry = b["activities"].setdefault(a["base_name"], {"count": 0, "usd": 0.0})
        entry["count"] += 1
        entry["usd"] += a.get("payment_usd") or 0
        b["home_usd"] += a.get("payment_usd") or 0

    running = 0.0
    ledger = []
    for w in sorted(weeks):
        b = weeks[w]
        b["total_usd"] = b["visit_usd"] + b["home_usd"]
        running += b["total_usd"]
        b["running_usd"] = running
        b["activities"] = [{"name": k, **v} for k, v in b["activities"].items()]
        ledger.append(b)

    # ---- totals ----
    def paid(items):
        vals = [x.get("payment_usd") for x in items if x.get("payment_usd") is not None]
        return sum(vals) if vals else None

    visit_usd, home_usd = paid(all_visits), paid(all_acts)
    minutes = [v.get("duration_minutes") for v in all_visits]
    home_minutes = sum(a.get("duration_minutes") or 0 for a in all_acts) or None

    dated = v_dated + a_dated
    first = min((x["earliest"] for x in dated), default=None)
    last = max(((x["latest"] or x["date"]) for x in dated), default=None)
    span_days = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1 if first else None

    # Longest visit, and the busiest 7-day stretch (most visit time; ties: most visits)
    longest = max((v for v in all_visits if v.get("duration_minutes")),
                  key=lambda v: v["duration_minutes"], default=None)
    busiest = None
    for v0 in v_dated:
        group = [v for v in v_dated if v0["day"] <= v["day"] < v0["day"] + 7]
        if len(group) < 2:
            continue
        group_minutes = sum(v.get("duration_minutes") or 0 for v in group)
        if busiest is None or (group_minutes, len(group)) > busiest[0]:
            busiest = ((group_minutes, len(group)), v0, len(group), group_minutes)

    return {
        "visits": all_visits,
        "activities": all_acts,
        "weeks": ledger,
        "totals": {
            "in_person_visits": sum(1 for v in all_visits if v.get("kind", "clinic") == "clinic"),
            "phone_calls": sum(1 for v in all_visits if v.get("kind") == "phone"),
            "home_activities": len(all_acts),
            "total_minutes": sum(m for m in minutes if m) or None,
            "minutes_unknown": sum(1 for m in minutes if not m),
            "home_minutes": home_minutes,
            "visit_payment_usd": visit_usd,
            "home_payment_usd": home_usd,
            "payment_usd": (visit_usd or 0) + (home_usd or 0) if (visit_usd is not None or home_usd is not None) else None,
            "unscheduled_payment_usd": paid([x for x in v_undated + a_undated]),
            "span_days": span_days,
            "first_date": first,
            "last_date": last,
            "longest_minutes": longest["duration_minutes"] if longest else None,
            "longest_name": longest["name"] if longest else None,
            "busiest_week": ({"start": busiest[1]["date"], "visits": busiest[2], "minutes": busiest[3] or None}
                             if busiest else None),
        },
    }


# ---------- calendar file (.ics, works with Google, Apple and Outlook calendars) ----------

def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Calendar lines must be at most 75 bytes; longer ones continue on the next line."""
    out, raw = [], line.encode("utf-8")
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # don't split a multi-byte character
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return "\r\n".join(out)


def _event(d: date, summary: str, desc: list[str], stamp: str) -> list[str]:
    return [
        "BEGIN:VEVENT",
        f"UID:{uuid.uuid4()}@clearconsent",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{d.strftime('%Y%m%d')}",
        f"DTEND;VALUE=DATE:{(d + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{_esc(summary)}",
        f"DESCRIPTION:{_esc(chr(10).join(desc))}",
        "TRANSP:TRANSPARENT",
        "END:VEVENT",
    ]


def to_ics(schedule: dict, study_title: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ClearConsent//Trial Planner//EN", "CALSCALE:GREGORIAN"]
    for v in schedule["visits"]:
        if not v.get("date"):
            continue
        desc = []
        if v.get("latest") and v.get("earliest") != v.get("latest"):
            desc.append(f"Can happen any day from {v['earliest']} to {v['latest']}. Confirm the exact date with the study team.")
        if v.get("duration_minutes"):
            desc.append(f"Takes about {format_minutes(v['duration_minutes'])}.")
        if v.get("payment_usd") is not None:
            desc.append(f"Payment: ${v['payment_usd']:g}")
        if v.get("what_happens"):
            desc.append("What happens: " + "; ".join(v["what_happens"]))
        if v.get("prepare"):
            desc.append("Before you go: " + "; ".join(v["prepare"]))
        desc.append(f"From your consent form for: {study_title}")
        lines += _event(date.fromisoformat(v["date"]), "Study: " + v["name"], desc, stamp)
    for a in schedule.get("activities", []):
        every = a.get("repeat_every_days") or 0
        if not a.get("date") or (occurrences(a) > 1 and every < CALENDAR_MIN_INTERVAL):
            continue
        desc = []
        if a.get("duration_minutes"):
            desc.append(f"Takes about {format_minutes(a['duration_minutes'])}.")
        if a.get("payment_usd") is not None:
            desc.append(f"Payment: ${a['payment_usd']:g}" + (f" ({a['payment_rule']})" if a.get("payment_rule") else ""))
        desc.append(f"From your consent form for: {study_title}")
        lines += _event(date.fromisoformat(a["date"]), "Study (at home): " + a["name"], desc, stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def format_minutes(m: int) -> str:
    if m < 60:
        return f"{m} minutes"
    h, rest = divmod(m, 60)
    hours = f"{h} hour{'s' if h != 1 else ''}"
    return hours if not rest else f"{hours} {rest} minutes"
