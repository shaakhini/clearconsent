"""Run from backend/:  python -m pytest -q   (no API key needed)"""

import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as app_module  # noqa: E402
import planner  # noqa: E402
from extraction import Section, is_heading, load_document  # noqa: E402
from schedule import build_schedule, day_to_date, expand, parse_timing, to_ics  # noqa: E402
from verify import numbers_in, ungrounded, verify_plan  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "sample_forms"
TEXT = (SAMPLES / "sample_trial_consent.txt").read_text()
PDF = (SAMPLES / "sample_trial_consent.pdf").read_bytes()


# ---------- reading the form ----------

def test_long_numbered_question_is_a_heading():
    assert is_heading("3. What will happen if I take part in this study?")


@pytest.mark.parametrize("kind", ["text", "pdf"])
def test_each_visit_gets_its_own_section(kind):
    sections = load_document(text=TEXT) if kind == "text" else load_document(pdf_bytes=PDF)
    titles = [s.title for s in sections]
    assert "Day 1 Visit (Baseline)" in titles
    assert "Week 14 Telephone Follow-Up" in titles
    assert any(t.startswith("7. Will I be paid") for t in titles)


# ---------- dates and schedule (pure code) ----------

@pytest.mark.parametrize("timing,expected", [
    ("Day 1", (1, None)),
    ("Week 2", (15, None)),
    ("Week 12 Visit", (85, None)),
    ("Month 6", (181, None)),
    ("Day -28 to Day -1", (-28, -1)),
    ("approximately 2 weeks after your last dose", None),
])
def test_parse_timing(timing, expected):
    assert parse_timing(timing) == expected


def test_study_days_map_to_dates_without_a_day_zero():
    start = date(2027, 1, 11)
    assert day_to_date(start, 1) == start
    assert day_to_date(start, -1) == date(2027, 1, 10)
    assert day_to_date(start, 15) == date(2027, 1, 25)


def test_repeating_visits_expand():
    visits = expand([{"name": "Check-up", "day": 29, "repeat_every_days": 28, "repeat_count": 3}])
    assert [v["day"] for v in visits] == [29, 57, 85]
    assert visits[2]["name"] == "Check-up (3 of 3)"


def test_schedule_totals_and_windows():
    visits = [
        {"name": "A", "kind": "clinic", "day": 1, "duration_minutes": 60, "payment_usd": 50},
        {"name": "B", "kind": "clinic", "day": 15, "window_days": 3, "duration_minutes": 30, "payment_usd": 50},
        {"name": "C", "kind": "phone", "day": None, "duration_minutes": None},
    ]
    s = build_schedule(visits, date(2027, 1, 11))
    b = next(v for v in s["visits"] if v["name"] == "B")
    assert (b["earliest"], b["date"], b["latest"]) == ("2027-01-22", "2027-01-25", "2027-01-28")
    t = s["totals"]
    assert t["in_person_visits"] == 2 and t["phone_calls"] == 1
    assert t["total_minutes"] == 90 and t["minutes_unknown"] == 1 and t["payment_usd"] == 100


def test_calendar_file_is_valid():
    visits = [{"name": "Week 2, with labs; fasting", "kind": "clinic", "day": 15, "window_days": 3,
               "duration_minutes": 60, "what_happens": ["A very long description " * 10], "prepare": []}]
    ics = to_ics(build_schedule(visits, date(2027, 1, 11)), "Study")
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    assert "SUMMARY:Study: Week 2\\, with labs\\; fasting" in ics
    assert "DTSTART;VALUE=DATE:20270125" in ics


# ---------- checking the AI ----------

def test_number_words_count():
    assert {2.0, 8.0} <= numbers_in("two hours, 8 hours")


def test_made_up_number_is_flagged():
    assert ungrounded("Takes 5 hours and pays $90", "This visit takes about 5 hours. You get $75.") == ["90"]


def _sections():
    return load_document(text=TEXT)


def test_wrong_day_math_is_fixed():
    sections = _sections()
    raw = {"study": {}, "visits": [{"name": "Week 8 visit", "timing": "Week 8", "day": 56, "cites": ["S7"]}]}
    plan, checks = verify_plan(raw, sections)
    assert plan["visits"][0]["day"] == 57 and plan["visits"][0]["day_fixed"]
    assert any(not c["ok"] and "Recalculated" in c["text"] for c in checks)


def test_payment_total_mismatch_is_reported():
    sections = _sections()
    raw = {"study": {}, "stated_total_usd": 475,
           "visits": [{"name": "A", "timing": "Day 1", "day": 1, "payment_usd": 75, "cites": ["S6"]}]}
    _, checks = verify_plan(raw, sections)
    assert any(not c["ok"] and "$475" in c["text"] for c in checks)


def test_bad_citations_and_string_lists_are_handled():
    sections = _sections()
    raw = {"study": {"title": "X", "cites": "S2"},
           "rules": '[{"text": "Avoid grapefruit.", "cites": ["S10", "S99"]}]',
           "visits": []}
    plan, checks = verify_plan(raw, sections)
    assert plan["rules"][0]["text"] == "Avoid grapefruit." and plan["rules"][0]["cites"] == ["S10"]
    assert any("Removed 1 source link" in c["text"] for c in checks)


def test_demo_plan_passes_every_check_except_the_planted_one():
    sections = _sections()
    plan, checks = verify_plan(planner.demo_plan(sections), sections)
    failed = [c["text"] for c in checks if not c["ok"]]
    assert len(failed) == 1 and "Recalculated the study day for 1 of 7" in failed[0]



def test_longest_visit_and_busiest_week():
    visits = [{"name": "A", "kind": "clinic", "day": 1, "duration_minutes": 240},
              {"name": "B", "kind": "clinic", "day": 4, "duration_minutes": 60},
              {"name": "C", "kind": "clinic", "day": 29, "duration_minutes": 120}]
    t = build_schedule(visits, date(2027, 1, 11))["totals"]
    assert t["longest_name"] == "A" and t["longest_minutes"] == 240
    assert t["busiest_week"] == {"start": "2027-01-11", "visits": 2, "minutes": 300}


def test_glossary_keeps_only_terms_in_the_form():
    raw = {"study": {}, "visits": [], "glossary": [
        {"term": "placebo", "meaning": "A pill with no medicine.", "cites": ["S3"]},
        {"term": "Placebo", "meaning": "duplicate", "cites": []},
        {"term": "angioplasty", "meaning": "Not in the form.", "cites": ["S1"]}]}
    plan, checks = verify_plan(raw, _sections())
    assert [g["term"] for g in plan["glossary"]] == ["placebo"]
    assert any("Removed 1 glossary" in c["text"] for c in checks)


def test_demo_glossary_terms_are_all_in_the_form():
    sections = _sections()
    plan, _ = verify_plan(planner.demo_plan(sections), sections)
    assert len(plan["glossary"]) == 8


# ---------- the AI call, with a fake client ----------

class _B:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _R:
    def __init__(self, content):
        self.content, self.stop_reason, self.usage = content, "end_turn", _B(input_tokens=10, output_tokens=5)


def _fake(monkeypatch, responses):
    import anthropic
    calls = []

    class Fake:
        def __init__(self, **kw):
            self.messages = self

        def create(self, **kw):
            calls.append(kw)
            return responses[len(calls) - 1]

    monkeypatch.setattr(anthropic, "Anthropic", Fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    return calls


def test_tool_answer_is_used(monkeypatch):
    calls = _fake(monkeypatch, [_R([_B(type="tool_use", input={"study": {"title": "T"}, "visits": []})])])
    plan, meta = planner.extract_plan(_sections())
    assert plan["study"]["title"] == "T" and calls[0]["tool_choice"]["name"] == "submit_trial_plan"


def test_broken_reply_is_retried(monkeypatch):
    calls = _fake(monkeypatch, [_R([_B(type="text", text='{"study": {"title": "a "quote" here"}}')]),
                                _R([_B(type="tool_use", input={"study": {"title": "T"}, "visits": []})])])
    plan, meta = planner.extract_plan(_sections())
    assert meta["attempts"] == 2 and len(calls) == 2


# ---------- API ----------

@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("MODEL_API_KEY", raising=False)
    return TestClient(app_module.app)


def test_plan_endpoint_demo(client):
    r = client.post("/api/plan", data={"text": TEXT, "start_date": "2027-01-11"})
    assert r.status_code == 200
    body = r.json()
    assert body["schedule"]["totals"]["payment_usd"] == 655
    assert body["schedule"]["totals"]["home_payment_usd"] == 180
    assert body["schedule"]["totals"]["in_person_visits"] == 6
    assert any("18 weeks" in c["text"] and c["ok"] for c in body["checks"])


def test_pdf_upload(client):
    r = client.post("/api/plan", files={"file": ("form.pdf", PDF, "application/pdf")})
    assert r.status_code == 200 and len(r.json()["plan"]["visits"]) == 7


def test_reschedule_and_calendar(client):
    visits = client.post("/api/plan", data={"text": TEXT}).json()["plan"]["visits"]
    plan = client.post("/api/plan", data={"text": TEXT}).json()["plan"]
    acts = plan["home_activities"]
    s = client.post("/api/schedule", json={"start_date": "2027-03-01", "visits": visits, "home_activities": acts}).json()
    day1 = next(v for v in s["visits"] if v["timing"] == "Day 1")
    assert day1["date"] == "2027-03-01"
    assert s["weeks"][-1]["running_usd"] == 655
    r = client.post("/api/calendar", json={"start_date": "2027-03-01", "visits": visits, "home_activities": acts, "title": "T"})
    assert r.headers["content-type"].startswith("text/calendar") and r.text.count("BEGIN:VEVENT") == 7 + 24


def test_rejects_unsupported_file(client):
    assert client.post("/api/plan", files={"file": ("form.docx", b"x", "application/octet-stream")}).status_code == 400


def test_visit_without_a_name_is_kept():
    plan, _ = verify_plan({"study": {}, "visits": [{"timing": "Week 4", "day": 29, "cites": ["S7"]}]}, _sections())
    assert len(plan["visits"]) == 1 and plan["visits"][0]["name"] == "Week 4"



# ---------- home activities and week-by-week payments ----------

SURVEY = {"name": "Survey", "kind": "home", "day": 7, "repeat_every_days": 7, "repeat_count": 3,
          "duration_minutes": 10, "payment_usd": 10, "payment_rule": ""}


def test_home_activities_fill_the_weekly_ledger():
    visits = [{"name": "Day 1", "kind": "clinic", "day": 1, "payment_usd": 50}]
    s = build_schedule(visits, date(2027, 1, 11), [SURVEY])
    assert s["totals"]["home_payment_usd"] == 30 and s["totals"]["payment_usd"] == 80
    assert [w["total_usd"] for w in s["weeks"]] == [60, 10, 10]      # week 1: visit + survey
    assert [w["running_usd"] for w in s["weeks"]] == [60, 70, 80]
    assert s["weeks"][0]["label"] == "Week of Jan 11"


def test_daily_activities_stay_off_the_calendar():
    daily = dict(SURVEY, name="Diary", day=1, repeat_every_days=1, repeat_count=30)
    ics = to_ics(build_schedule([], date(2027, 1, 11), [daily, SURVEY]), "T")
    assert ics.count("BEGIN:VEVENT") == 3 and "Diary" not in ics


def test_repeating_activity_keeps_its_first_day():
    """'every 7 days through Day 84' names the last day; the first day must not be overwritten."""
    raw = {"study": {}, "visits": [], "home_activities": [
        {"name": "Survey", "timing": "every 7 days through Day 84", "day": 7, "repeat_every_days": 7,
         "repeat_count": 12, "payment_usd": 10, "cites": ["S4"]}]}
    plan, _ = verify_plan(raw, _sections())
    assert plan["home_activities"][0]["day"] == 7 and not plan["home_activities"][0]["day_fixed"]


def test_payment_check_includes_home_activities():
    plan, checks = verify_plan(planner.demo_plan(_sections()), _sections())
    assert any(c["ok"] and "$475 for visits + $180 for home activities" in c["text"] for c in checks)


# ---------- website pages and protections ----------

def test_pages(client):
    home = client.get("/")
    assert home.status_code == 200 and "Plan a study" in home.text
    assert client.get("/plan").status_code == 200 and 'id="startDate"' in client.get("/plan").text
    qr = client.get("/qr")
    assert qr.status_code == 200 and qr.text.count("<svg") == 2 and "/plan?sample=1" in qr.text


def _live_with_fake_model(monkeypatch, calls):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(app_module, "extract_plan", lambda sections: (calls.append(1) or planner.demo_plan(sections), {"mode": "live"}))
    app_module._cache.clear(); app_module._visitor_calls.clear(); app_module._site_calls.clear()


def test_same_form_twice_makes_one_ai_call(client, monkeypatch):
    calls = []
    _live_with_fake_model(monkeypatch, calls)
    for _ in range(3):
        assert client.post("/api/plan", data={"text": TEXT}).status_code == 200
    assert len(calls) == 1


def test_visitor_limit(client, monkeypatch):
    calls = []
    _live_with_fake_model(monkeypatch, calls)
    monkeypatch.setattr(app_module, "PLANS_PER_VISITOR_PER_HOUR", 2)
    codes = [client.post("/api/plan", data={"text": TEXT + f"\nVersion {i}."}).status_code for i in range(3)]
    assert codes == [200, 200, 429] and len(calls) == 2


def test_relative_timing_and_open_ended_weekly_diary():
    """Like a vaccine booster form: visits given as 'N months after Visit 1', weekly diary with no count."""
    raw = {"study": {}, "visits": [
        {"name": "Visit 1", "kind": "clinic", "timing": "Day 1", "day": 1, "payment_usd": 119, "cites": []},
        {"name": "1-month phone call", "kind": "phone", "timing": "1 month after Visit 1", "day": None, "payment_usd": 10, "cites": []},
        {"name": "6-month visit", "kind": "clinic", "timing": "six months after Visit 1", "day": None, "payment_usd": 119, "cites": []},
        {"name": "12-month phone call", "kind": "phone", "timing": "12 months after Visit 1", "day": None, "payment_usd": 10, "cites": []}],
        "home_activities": [{"name": "Weekly illness e-diary", "timing": "every week for the length of the study",
                             "day": 1, "payment_usd": 5, "cites": []}]}
    plan, checks = verify_plan(raw, _sections())
    assert [v["day"] for v in plan["visits"]] == [1, 31, 181, 361]
    assert plan["home_activities"][0]["repeat_every_days"] == 7
    assert plan["home_activities"][0]["repeat_count"] == 52
    t = build_schedule(plan["visits"], date(2027, 1, 8), plan["home_activities"])["totals"]
    assert t["visit_payment_usd"] == 258 and t["home_payment_usd"] == 260
    texts = " ".join(c["text"] for c in checks)
    assert "Estimated the study day for 3" in texts and "52 times" in texts


def test_relative_parse_ignores_plain_durations():
    from schedule import parse_relative
    assert parse_relative("takes about 2 hours") is None
    assert parse_relative("a week after the injection") == 8
