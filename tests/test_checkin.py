"""chief.checkin: check-in sentences read by code (no model, no network)."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from chief.checkin import own_item, parse_checkin, parse_when
from chief.dates import fmt_local
from chief.sources.base import DemoSource
from chief.synth import make_semester
from chief.tools import Workspace

TZ = "America/New_York"
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)      # Mon Nov 30, 10:00 AM Eastern


@pytest.fixture(scope="module")
def ws():
    w = Workspace(source=DemoSource(make_semester(seed=7)), now=NOW, tzname=TZ)
    w.load_everything()
    w.rank()
    return w


def run(ws, text):
    labels = {c.id: c.code for c in ws.courses.values()}
    return parse_checkin(text, ws.items.values(), ws.now, ws.tzname, labels)


@pytest.mark.parametrize("text", ["done with problem set 6", "Finished pset6", "I'm done with PS 6",
                                  "problem set 6 is done", "submitted Problem Set 6!"])
def test_done_finds_problem_set_6(ws, text):
    r = run(ws, text)
    assert r.kind == "done" and [m.title for m in r.matches] == ["Problem Set 6"]


def test_numbers_must_match(ws):
    r = run(ws, "done with problem set 9")
    assert r.kind == "done" and r.matches == []


def test_course_code_breaks_a_tie(ws):
    r = run(ws, "submitted hw 7")
    assert r.kind == "done" and len(r.matches) == 2 and "several" in r.message
    r = run(ws, "done with homework 6 FIN 557")
    assert [(m.title, m.course_name) for m in r.matches] == [("Homework 6", "Machine Learning for Finance")]


def test_done_never_matches_done_or_duplicate_items(ws):
    graded = [i for i in ws.items.values() if i.title == "Problem Set 1"]
    assert graded and all(i.done for i in graded)
    assert run(ws, "done with problem set 1").matches == []
    r = run(ws, "done with problem set 4")
    assert len(r.matches) == 1                                       # the duplicate is not offered


def test_course_name_alone_names_no_item(ws):
    assert run(ws, "done with derivatives").matches == []


@pytest.mark.parametrize("text,title,when", [
    ("essay draft by Friday 5pm", "Essay draft", "Fri Dec 4, 5:00 PM"),
    ("finish slides by Dec 2 at 17:00", "Finish slides", "Wed Dec 2, 5:00 PM"),
    ("read chapter 4 by tomorrow noon", "Read chapter 4", "Tue Dec 1, 12:00 PM"),
    ("I want to call the TA by next monday 9am", "Call the TA", "Mon Dec 7, 9:00 AM"),
    ("read the paper by Smith by Wednesday 8pm", "Read the paper by Smith", "Wed Dec 2, 8:00 PM"),
])
def test_own_deadline(ws, text, title, when):
    r = run(ws, text)
    assert r.kind == "deadline" and r.title == title and r.time_known
    assert fmt_local(r.due_utc, TZ) == when


def test_own_deadline_without_a_time_is_the_end_of_that_day(ws):
    r = run(ws, "outline by Thursday")
    assert r.kind == "deadline" and not r.time_known
    assert fmt_local(r.due_utc, TZ) == "Thu Dec 3, 11:59 PM"


@pytest.mark.parametrize("text", ["prep by 9am", "outline by Nov 2"])
def test_past_times_are_refused(ws, text):
    assert run(ws, text).kind == "error"


@pytest.mark.parametrize("text", ["", "   ", "blah", "problem set 6", "by friday", "!!!", "x" * 5000])
def test_anything_else_is_unknown_and_never_raises(ws, text):
    assert run(ws, text).kind in ("unknown", "error")


def test_parse_when_weekday_today_and_next():
    # Monday Nov 30: "monday" is today (end of day), "next monday" a week later.
    d, known = parse_when("monday", NOW, TZ)
    assert fmt_local(d, TZ, known) == "Mon Nov 30 (time TBC)"
    d, known = parse_when("next monday", NOW, TZ)
    assert fmt_local(d, TZ, known) == "Mon Dec 7 (time TBC)"
    assert parse_when("in 3 days", NOW, TZ)[0].date().isoformat() == "2026-12-04"
    assert parse_when("someday", NOW, TZ) is None


def test_own_item_rejects_bad_rows():
    assert own_item({"id": "self:1", "title": "x", "due_utc": "2026-12-01"}) is None
    assert own_item({"title": "x"}) is None
    it = own_item({"id": "self:1", "title": "Essay", "due_utc": NOW, "time_known": False})
    assert it.source == "self" and not it.time_known and not it.done
