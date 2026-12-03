"""The week at a glance (chief/summary.py): the student's weekly-plan format, by code.

    Priorities by Thu 12/10            <- top 5 due in the next 7 days, scorer order, noise left out
    Important, not urgent              <- exams, projects, 50+ points further out (incl. 'start now')
    Exam dates: ...                    <- exams not already listed
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from chief import render, scorer, summary
from chief.agent import build_plan
from chief.models import Item
from chief.sources.base import DemoSource
from chief.tools import Workspace

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc)          # Thu Dec 3, 9:00 AM Eastern
TZ = "America/New_York"


def it(iid, title, days, kind="assignment", points=10.0, course=1, source="canvas_assignment", status="open",
       time_known=True, hour=None):
    due = NOW + timedelta(days=days) if hour is None else (NOW + timedelta(days=days)).replace(hour=hour, minute=0)
    return Item(id=iid, course_id=course, course_name=f"Course {course}", title=title, kind=kind, source=source,
                due_utc=due, points=points, status=status, time_known=time_known)


def week(items, labels=None):
    return summary.summarize(scorer.rank(items, NOW, TZ), NOW, TZ, labels or {1: "FIN 1", 2: "CS 2"})


def test_urgent_is_the_top_five_due_this_week_in_scorer_order_without_noise():
    items = [it(f"c:{i}", f"Problem Set {i}", 1 + i * 0.5) for i in range(7)]
    items += [it("c:opt", "Optional practice set", 1, points=None), it("c:read", "Reading: chapter 3", 1, "reading", None),
              it("c:ev", "Guest lecture", 1, "event", None)]
    w = week(items)
    ids = [ln.item_id for ln in w.urgent]
    assert len(ids) == 5 and not {"c:opt", "c:read", "c:ev"} & set(ids)
    assert len(w.more_urgent) == 2 and summary.more_line(w).startswith("+2 more due by Thu 12/10: ")   # never dropped
    ranked_ids = [r.item.id for r in scorer.rank(items, NOW, TZ) if r.item.id in ids]
    assert ids == ranked_ids
    assert w.urgent_title == "Priorities by Thu 12/10"


def test_important_is_big_work_further_out():
    items = [it("c:proj", "Team project final report", 20, "project", 160), it("c:big", "Case write-up", 12, points=60),
             it("c:small", "Problem Set 9", 12, points=10), it("c:soon", "Problem Set 6", 2)]
    w = week(items)
    imp = [ln.item_id for ln in w.important]
    assert "c:proj" in imp and "c:big" in imp and "c:small" not in imp and "c:soon" not in imp
    assert [ln.item_id for ln in w.urgent] == ["c:soon"]


def test_exam_dates_line_lists_exams_not_already_listed():
    big = [it(f"p:{i}", f"Project {i} report", 9 + i, "project", 150) for i in range(5)]
    items = big + [it("e:1", "Midterm exam", 3, "exam", None, source="syllabus"),
                   it("e:2", "Final exam", 25, "exam", None, course=2), it("e:3", "Final exam", 70, "exam", None)]
    w = week(items)
    listed = {ln.item_id for ln in w.urgent + w.important}
    assert "e:1" in listed and "e:2" not in listed               # the important list is full of bigger work
    assert w.exams == ["CS 2 Final exam Mon 12/28 (9am)"]          # listed once; e:3 is beyond 60 days


def test_line_format_matches_the_weekly_plan():
    items = [it("c:1", "Problem Set 6", 1, hour=18), it("c:2", "Memo", 2, hour=13),
             it("s:1", "Midterm exam", 3, "exam", None, source="syllabus", time_known=False),
             it("m:1", "Team project", -2, "project", 150, status="missing")]
    w = week(items)
    texts = {ln.item_id: ln.text for ln in w.urgent}
    assert texts["c:1"] == "FIN 1: Problem Set 6 – Fri 12/4, 1pm"          # 18:00 UTC = 1 PM Eastern
    assert texts["c:2"] == "FIN 1: Memo – Sat 12/5, 8am"
    assert texts["s:1"] == "FIN 1: Midterm exam – Sun 12/6"                 # time not known: no clock
    assert not any(ln.tags for ln in w.urgent)                              # no clutter: the source is in the details
    # A past deadline Canvas marks missing is never a priority: it is set apart as a check.
    assert "m:1" not in texts and [ln.item_id for ln in w.past] == ["m:1"]
    assert summary.past_line(w).startswith("Canvas marks 1 past deadline as missing: FIN 1: Team project (due Tue 12/1, 9am)")


def test_clock_and_spoken_forms():
    d = datetime(2026, 12, 4, 4, 59, tzinfo=timezone.utc)
    assert summary.short_when(d, TZ) == "Thu 12/3, 11:59pm"
    assert summary.spoken_when(d, TZ) == "Thursday, December 3, at 11:59 PM"
    assert summary.short_when(datetime(2026, 12, 4, 13, 30, tzinfo=timezone.utc), TZ) == "Fri 12/4, 8:30am"


def test_empty_week_says_so():
    w = week([])
    t = summary.text(w)
    assert "Nothing is due in the next 7 days." in t and "Nothing big further out." in t and w.empty


def test_plan_carries_the_week_and_the_email_uses_it():
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ, "primary_email": "t@example.edu"},
            "courses": [{"id": 1, "name": "Corporate Finance", "course_code": "FIN 520", "syllabus_body": ""}],
            "assignments": {"1": [{"id": 1, "name": "Problem Set 6", "due_at": "2026-12-04T18:00:00Z", "points_possible": 20,
                                   "submission_types": ["online_upload"]}]},
            "announcements": [], "calendar_events": []}
    ws = Workspace(source=DemoSource(snap), now=NOW, tzname=TZ)
    ws.load_everything()
    ws.rank()
    plan = build_plan(ws, "scorer_only")
    assert plan.week.urgent[0].text == "FIN 520 CorpFin: Problem Set 6 – Fri 12/4, 1pm"   # number + short name
    txt = render.plan_text(plan)
    assert txt.splitlines()[2] == "Priorities by Thu 12/10" and "1. FIN 520 CorpFin: Problem Set 6 – Fri 12/4, 1pm" in txt
    assert "Important, not urgent" in txt and "FIRST STEPS" not in txt          # no model notes in a code-only plan
    assert "## Priorities by Thu 12/10" in render.plan_markdown(plan)
    assert "<ol" in render.plan_html(plan) and "Problem Set 6" in render.plan_html(plan)


def test_the_summary_never_contains_model_text():
    """Lines are built from item data only (titles, courses, dates): never from notes."""
    items = [it("c:1", "Problem Set 6", 1)]
    w = week(items)
    assert all(set(vars(ln)) == {"item_id", "text", "spoken", "tags"} for ln in w.urgent)


# --------------------------------------------------------------------------- read aloud
def test_read_aloud_text_cannot_escape_the_script():
    src = (ROOT / "app.py").read_text()
    ns = {"json": json}
    exec(src[src.index("def read_aloud_doc"):src.index("def read_aloud(")], ns)
    evil = "PS6 </script><script>alert(1)</script> <!-- x \u2028 \"quote\" & \\ end"
    doc = ns["read_aloud_doc"](evil)
    payload = re.search(r"const t = (.*?);\n", doc, re.S).group(1)
    assert not set(payload) & set("<>&\u2028\u2029\n")             # nothing the HTML parser could act on
    assert doc.count("</script>") == 1 and doc.count("<script>") == 1   # only the template's own tags
    assert json.loads(payload) == evil                               # the voice still reads the exact text


# --------------------------------------------------------------------------- the app
@pytest.fixture
def lean(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_LEAN", "1")
    monkeypatch.delenv("CHIEF_RECORDING", raising=False)
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SHARED_LLM_API_KEY", raising=False)
    from chief import agent
    monkeypatch.setattr(agent, "make_provider", lambda cfg: (_ for _ in ()).throw(AssertionError("no model call")))


def test_priorities_tab_is_minimal(lean):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["demo"] = ""                    # the lean app opens on My Canvas since Dec 2
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    md = [m.value for m in at.markdown]
    assert any(m.startswith("**Priorities by ") for m in md) and "**Important, not urgent**" in md
    labels = [str(e.label).replace("\\", "") for e in at.expander]
    assert any(l.startswith("1. ") for l in labels)                              # lines open their details
    assert not any(l.startswith("⚠️ Warnings (") for l in labels)                 # AI-aimed text: under ⓘ (Dec 2)
    from tests.test_lean import open_info, texts
    assert "Text aimed at an AI, item by item" in texts(open_info(at))
    assert any(l.startswith("Everything else (") for l in labels)
    assert "### Do now" not in md and "### Not urgent" not in md
    plan = at.session_state["plan"]
    assert any("Midterm exam" in ln.text for ln in plan.week.urgent + plan.week.important)   # syllabus-only, found by the AI
    assert not any(ln.item_id.startswith("canvas:104:10405") for ln in plan.week.urgent)      # the 'missing' pitch book
    assert plan.week.past and "Canvas marks" in " ".join(m.value for m in at.caption)


def test_one_week_card_whose_lines_open_their_details(lean):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["demo"] = ""                    # the lean app opens on My Canvas since Dec 2
    at.run()
    md = [m.value.replace("\\", "") for m in at.markdown]
    first = at.session_state["plan"].week.urgent[0].text
    assert any(first in str(e.label).replace("\\", "") for e in at.expander)     # tap a line for its details
    assert sum(1 for m in md if m.startswith("**Priorities by ")) == 1           # one week card (tabs merged)


def test_graded_work_is_never_noise_whatever_its_title_says():
    w = week([it("c:b", "Problem Set 6 (with a bonus question)", 1, points=20),
              it("c:x", "Homework 5 - extra credit problem included", 2, points=15)])
    assert {ln.item_id for ln in w.urgent} == {"c:b", "c:x"}


def test_priorities_by_a_day_covers_that_whole_day():
    # now = Thu 9 AM; an exam the next Thursday at 6 PM is past the scorer's 7 x 24 h, but on the title day
    w = week([it("e:1", "Midterm exam", 7, "exam", None, hour=23)])
    assert w.urgent_title == "Priorities by Thu 12/10" and [ln.item_id for ln in w.urgent] == ["e:1"]


def test_start_now_work_comes_first_in_important():
    items = [it("p:far", "Final report", 26, "project", 100), it("p:soon", "Draft report", 9, "project", None)]
    w = week(items)
    assert [ln.item_id for ln in w.important][0] == "p:soon"


def test_read_aloud_says_the_warnings_and_the_exams():
    from chief.models import Item as I
    items = [it("c:1", "Problem Set 6", 1, source="syllabus"),
             it("e:2", "Final exam", 25, "exam", None, course=2)] + [it(f"p:{i}", f"Project {i}", 9 + i, "project", 150) for i in range(5)]
    w = week(items)
    spoken = summary.spoken(w)
    assert "Exams later:" in spoken and "Final exam, Monday, December 28" in spoken


def test_important_is_soonest_first_and_the_horizon_lists_the_rest_by_date():
    items = [it("p:far", "Final report", 20, "project", 100), it("p:soon", "Draft report", 9, "project", 60),
             it("c:hw", "Problem Set 9", 12, points=10), it("c:hw2", "Problem Set 10", 16, points=10)]
    w = week(items)
    assert [ln.item_id for ln in w.important] == ["p:soon", "p:far"]
    assert [ln.item_id for ln in w.horizon] == ["c:hw", "c:hw2"]
    assert summary.horizon_text(w.horizon[0]) == "Tue 12/15, 9am · FIN 1: Problem Set 9"
