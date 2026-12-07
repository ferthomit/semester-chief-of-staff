"""Short course names, the natural read-aloud text, and Checks on your data (Nov 29)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from chief import checks, names, summary
from chief.agent import scorer_only_plan
from chief.sources.base import DemoSource
from chief.synth import DEFAULT_ANCHOR, demo_now, make_semester
from chief.tools import Workspace, t_rank_priorities

TZ = "America/New_York"


@pytest.mark.parametrize("code,name,label", [
    ("15.425_FA26", "15.425 Corporate Finance", "15.425 CorpFin"),
    ("15.431_FA26", "15.431 Entrepreneurial Finance and Venture Capital", "15.431 EFVC"),
    ("15.456_FA26", "15.456 Financial Engineering", "15.456 Fin Eng"),
    ("15.457_FA26", "15.457 Advanced Analytics of Finance", "15.457 AAOF"),
    ("15.776_FA26", "15.776 Intensive Hands-on Deep Learning", "15.776 HODL"),
    ("15.S50_FA26", "15.S50 SSIM: Leading Agentic AI Transformation", "15.S50 SSIM"),
    ("FIN 520", "Corporate Valuation", "FIN 520 CorpVal"),
    ("", "", "Course"),
])
def test_labels_put_a_short_name_next_to_the_number(code, name, label):
    assert names.label(code, name) == label
    assert len(names.short_name(code, name)) <= names.MAX_SHORT


def test_a_students_own_short_name_wins_and_is_cleaned():
    assert names.label("15.433_FA26", "15.433 Financial Markets", "Mkts<b>!") == "15.433 Mktsb"
    assert names.clean_short("A very long name") == "A very l"


def test_titles_lose_the_repeated_course():
    assert names.strip_course("Financial Engineering Project #3", "Financial Engineering", "15.456") == "Project #3"
    assert names.strip_course("FIN 556 Final Exam", "Derivatives", "FIN 556") == "Final Exam"
    assert names.strip_course("Problem Set 6", "Corporate Finance", "15.425") == "Problem Set 6"


def test_spoken_names_are_titles_or_acronyms_never_stubs():
    assert names.speakable("FinMkts", "Financial Markets") == "Financial Markets"     # up to 3 words: said in full
    assert names.speakable("LinAlg", "Linear Algebra") == "Linear Algebra"
    assert names.speakable("AAOF", "Advanced Analytics of Finance") == "AAOF"           # longer: the acronym
    assert names.speakable("", "", fallback="15.456") == "15.456"


def _demo_week():
    snap = make_semester(DEFAULT_ANCHOR)
    ws = Workspace(source=DemoSource(snap), now=demo_now(DEFAULT_ANCHOR, TZ), tzname=TZ)
    plan = scorer_only_plan(ws)
    return ws, plan


def test_read_aloud_sounds_like_a_person():
    ws, plan = _demo_week()
    said = summary.spoken(plan.week)
    assert said.startswith("You have ") and "First, " in said and "Plus " in said
    assert "FIN 5" not in said and "CS 576" not in said                 # no course numbers read out
    assert "#" not in said and "missing" not in said                    # no symbols; stale items not read out
    assert len(said) < 900


def test_natural_dates():
    now = datetime(2026, 12, 3, 14, tzinfo=timezone.utc)                 # Thu 9 AM Eastern
    assert summary.natural_when(now + timedelta(hours=3), now, TZ) == "today at noon"
    assert summary.natural_when(datetime(2026, 12, 4, 4, 59, tzinfo=timezone.utc), now, TZ) == "tonight"
    assert summary.natural_when(datetime(2026, 12, 7, 4, 59, tzinfo=timezone.utc), now, TZ) == "Sunday night"
    assert summary.natural_when(datetime(2026, 12, 14, 14, tzinfo=timezone.utc), now, TZ) == "Monday, December 14 at 9 AM"


def test_checks_show_the_planted_traps_being_handled():
    ws, plan = _demo_week()
    found = {c.name: c for c in checks.report(ws, plan, hidden_courses=[])}
    assert found["Past deadlines Canvas marks missing"].found >= 1
    assert found["Texts aimed at an AI"].found >= 1 and found["Texts hidden from human readers"].found >= 1
    refs = {str(f.get("ref")) for f in ws.flags}
    assert found["Texts aimed at an AI"].found + found["Texts hidden from human readers"].found == len(refs)
    assert found["The same work listed twice"].found >= 1
    assert all(c.did for c in found.values())


def test_the_model_is_told_past_missing_items_are_stale():
    ws, _ = _demo_week()
    out = json.loads(t_rank_priorities(ws).split("\n<untrusted")[0])
    over = [r for r in out["priorities"] if r["bucket"] == "overdue"]
    assert over and all("usually a data error" in r["caution"] for r in over)
    from chief.prompt import SYSTEM_PROMPT
    assert "never call them the top priority" in SYSTEM_PROMPT


@pytest.mark.parametrize("code,name,label", [
    ("HST.953_FA26", "HST.953 Clinical Data Learning", "HST.953 CDL"),
    ("SCM.260", "SCM.260 Supply Chain Analytics", "SCM.260 SCA"),
    ("6.1200J", "6.1200J/18.062J Mathematics for Computer Science", "6.1200J MCS"),
    ("15.456_FA26", "Financial Engineering", "15.456 Fin Eng"),
    ("15.456_FA26", "15.456_FA26", "15.456"),
    ("8.02", "8.02 Physics II", "8.02 PhysII"),
    ("", "Ethics", "Ethics"),
    ("X", "Pricing (S1)", "Pricing"),
])
def test_review_label_cases(code, name, label):
    assert names.label(code, name) == label


def test_strip_course_needs_a_word_boundary():
    assert names.strip_course("Financeday celebration", "Finance", "") == "Financeday celebration"


def test_midnight_is_the_end_of_the_day_before():
    now = datetime(2026, 12, 3, 20, tzinfo=timezone.utc)                 # Thu 3 PM Eastern
    assert summary.natural_when(datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc), now, TZ) == "tonight at midnight"
    assert summary.natural_when(datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc), now, TZ) == "Saturday night at midnight"


def test_titles_keep_words_in_brackets_unless_they_are_codes():
    assert summary._say_title("Case (HBS) write-up") == "Case (HBS) write-up"
    assert summary._say_title("Lab [LAB-2] report") == "Lab report"
    assert summary._say_title("(R01)") == "(R01)"


def test_two_courses_that_sound_the_same_are_told_apart():
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ}, "announcements": [], "calendar_events": [],
            "courses": [{"id": 1, "name": "15.S08 SSIM: FinTech", "course_code": "15.S08"},
                        {"id": 2, "name": "15.S50 SSIM: Leading Agentic AI Transformation", "course_code": "15.S50"}],
            "assignments": {"1": [], "2": []}}
    ws = Workspace(source=DemoSource(snap), now=datetime(2026, 12, 3, 14, tzinfo=timezone.utc), tzname=TZ)
    ws.load_courses()
    said = {cid: v[0] for cid, v in ws.spoken_names().items()}
    assert len(set(said.values())) == 2
