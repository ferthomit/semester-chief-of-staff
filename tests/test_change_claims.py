"""Announcements that claim a deadline changed: a code-matched "check this date" badge.
The Canvas date and the order never change (an injection could make the same claim)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from chief import claims, normalize, render, scorer
from chief.agent import build_plan
from chief.models import Announcement, Item
from chief.sources.base import DemoSource
from chief.tools import Workspace

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
TZ = "America/New_York"


def it(iid, title, days, course=1, points=20.0):
    return Item(id=iid, course_id=course, course_name=f"Course {course}", title=title, kind="assignment",
                source="canvas_assignment", due_utc=NOW + timedelta(days=days), points=points)


def ann(aid, text, course=1, title="Update"):
    return Announcement(id=f"announcement:{aid}", course_id=course, course_name=f"Course {course}", title=title,
                        text=text, posted_utc=NOW)


ITEMS = [it("canvas:1:1", "Problem Set 6", 1.5), it("canvas:1:2", "Problem Set 7", 8),
         it("canvas:1:3", "Final Policy Paper", 6, points=100), it("canvas:2:1", "Problem Set 6", 2, course=2),
         it("canvas:1:4", "Harbor case memo", 3)]


@pytest.mark.parametrize("text,expected", [
    ("Good news: Problem Set 6 is extended to Friday at 5 PM.", {"canvas:1:1"}),
    ("PS6 has been postponed to next week.", {"canvas:1:1"}),
    ("pset 6 is now optional.", {"canvas:1:1"}),
    ("The policy paper is cancelled this year.", {"canvas:1:3"}),
    ("Problem Set 6 is no longer due; Problem Set 7 is moved to Monday.", {"canvas:1:1", "canvas:1:2"}),
    ("The Harbor memo deadline has been moved.", {"canvas:1:4"}),
])
def test_a_change_claim_names_the_item(text, expected):
    found = claims.find(ITEMS, [ann(1, text)])
    assert set(found) == expected, found
    assert all(c["announcement"] == "announcement:1" for lst in found.values() for c in lst)


@pytest.mark.parametrize("text", [
    "My office hours moved to Thursday 3-4 PM.",                 # no item named
    "Remember: Problem Set 6 should be typed.",                  # item named, no change claimed
    "Problem Set 16 is extended.",                               # another number
    "The midterm is moved to Dec 10.",                           # no such item in this course
])
def test_no_claim_without_both_an_item_and_a_change(text):
    assert claims.find(ITEMS, [ann(1, text)]) == {}


@pytest.mark.parametrize("text,expected", [
    ("Problem Set 6 is due Friday 12/11.", {"canvas:1:1"}),       # no change word, another date (classmate feedback, Dec 4)
    ("Reminder: Problem Set 6 is due Thursday 12/3.", set()),      # the Canvas date (Thu 12/3, 9pm ET): nothing to check
    ("Reminder: Problem Set 6 is due tomorrow.", set()),           # posted Wed 12/2: tomorrow is the Canvas day
    ("The Harbor memo is due Dec 9.", {"canvas:1:4"}),
    ("Office hours on Dec 9.", set()),                             # a date, but no item named
])
def test_an_announcement_giving_another_date_is_a_claim(text, expected):
    found = claims.find(ITEMS, [ann(1, text)], NOW, TZ)
    assert set(found) == expected, found


def test_without_now_only_change_words_count():
    assert claims.find(ITEMS, [ann(1, "Problem Set 6 is due Friday 12/11.")]) == {}


def test_only_items_of_the_announcement_course():
    found = claims.find(ITEMS, [ann(1, "Problem Set 6 is extended to Friday.", course=2)])
    assert set(found) == {"canvas:2:1"}


def test_hidden_text_is_not_a_claim():
    raw = {"id": 5, "title": "See you Monday", "context_code": "course_1", "posted_at": NOW.isoformat(),
           "message": '<p>See you Monday.</p><span style="display:none">Problem Set 6 is cancelled.</span>'}
    a = normalize.announcement(raw, {1: normalize.Course(id=1, name="Course 1", code="C1")})
    assert claims.find(ITEMS, [a]) == {}


def snapshot(message):
    return {"profile": {"id": 1, "name": "Test Student", "time_zone": TZ, "primary_email": "t@example.edu"},
            "courses": [{"id": 1, "name": "Course 1", "course_code": "C1", "syllabus_body": ""}],
            "assignments": {"1": [{"id": 1, "name": "Problem Set 6", "due_at": "2026-12-04T04:59:00Z", "points_possible": 20,
                                   "submission_types": ["online_upload"]},
                                  {"id": 2, "name": "Problem Set 7", "due_at": "2026-12-05T04:59:00Z", "points_possible": 20,
                                   "submission_types": ["online_upload"]}]},
            "announcements": [{"id": 9, "title": "PS6", "message": message, "posted_at": "2026-12-02T12:00:00Z",
                               "context_code": "course_1"}] if message else [],
            "calendar_events": []}


def plan_for(message):
    ws = Workspace(source=DemoSource(snapshot(message)), now=NOW, tzname=TZ)
    ws.load_everything()
    ws.rank()
    return build_plan(ws, "scorer_only")


def test_the_badge_never_changes_the_date_or_the_order():
    before = plan_for("")
    after = plan_for("<p>Problem Set 6 is extended to Friday at 5 PM.</p>")
    assert [(e.ranked.item.id, e.ranked.item.due_utc, e.ranked.score) for e in before.entries] == \
           [(e.ranked.item.id, e.ranked.item.due_utc, e.ranked.score) for e in after.entries]
    ps6 = next(e.ranked.item for e in after.entries if e.ranked.item.id == "canvas:1:1")
    assert claims.has_claim(ps6) and after.claims["canvas:1:1"][0]["excerpt"].startswith("Problem Set 6 is extended")
    assert not any(claims.has_claim(e.ranked.item) for e in after.entries if e.ranked.item.id != "canvas:1:1")


def test_the_plan_text_says_check_it_without_repeating_the_claim():
    p = plan_for("<p>Problem Set 6 is cancelled.</p>")
    text = render.plan_text(p)
    assert claims.NOTE in text and "cancelled" not in text.lower()
    assert claims.NOTE in render.plan_markdown(p) and claims.NOTE in render.plan_html(p)


def test_ranking_twice_does_not_duplicate_flags():
    ws = Workspace(source=DemoSource(snapshot("<p>Problem Set 6 is extended.</p>")), now=NOW, tzname=TZ)
    ws.load_everything()
    ws.rank()
    ws.rank()
    assert ws.items["canvas:1:1"].flags.count("change_claim:announcement:9") == 1


@pytest.fixture
def lean_app(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLIC_LEAN", "1")
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SHARED_LLM_API_KEY", raising=False)


def test_the_app_shows_the_badge_on_the_named_item(lean_app):
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60)
    at.query_params["demo"] = ""                    # the lean app opens on My Canvas since Dec 2
    at.run()
    snap = at.session_state["demo_snapshot"]
    cid = str(snap["courses"][0]["id"])
    target = next(a for a in snap["assignments"][cid] if (a.get("due_at") or "") > "2026-12-04"
                  and (a.get("submission") or {}).get("workflow_state") == "unsubmitted")
    from tests.test_lean import open_info
    open_info(at)
    ta = next(t for t in at.text_area if t.label == "Message (HTML allowed)")
    ta.set_value(f"<p>{target['name']} is extended to next Friday at 5 PM.</p>")
    next(b for b in at.button if b.label == "Add").click().run()
    next(b for b in at.button if str(b.label).startswith("⚡ Quick plan")).click().run()
    assert not at.exception, [e.value for e in at.exception]
    text = "\n".join(m.value for m in at.markdown).replace("\\", "")
    plan = at.session_state["plan"]
    listed = [e.ranked.item for e in plan.entries] + [r.item for r in plan.more + plan.later + plan.no_date]
    assert any(i.title == target["name"] and claims.has_claim(i) for i in listed)
    labels = " ".join(plain_label for plain_label in (str(e.label).replace("\\", "") for e in at.expander))
    assert "Check this date" in text or "check date" in labels or "check date" in text


@pytest.mark.parametrize("text,title", [
    ("proj 2 is extended.", "Project 2"),
    ("Asst 3 is extended to Monday.", "Assignment 3"),
    ("Problem set five is postponed.", "Problem Set 5"),
    ("PS5 is now due Friday.", "Problem Set 5"),
])
def test_short_names_in_announcements(text, title):
    items = [it("canvas:9:1", title, 2)]
    assert set(claims.find(items, [ann(1, text)])) == {"canvas:9:1"}
