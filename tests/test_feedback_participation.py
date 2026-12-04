"""Classmate feedback, Dec 4 (Minor): "Class participation is part of assignments for one of my
classes. It has no due date. It's not helpful to have it shown on my feed."

Canvas lists participation (or attendance) as an undated assignment only to weight the grade:
there is nothing to do or submit, so it is left off the plan. It stays in the course data, and a
participation item WITH a due date stays on the plan (it may be a real reflection or form).
"""
from __future__ import annotations

from datetime import datetime, timezone

from chief import render
from chief.agent import build_plan, is_standing_grade
from chief.sources.base import DemoSource
from chief.tools import Workspace

NY = "America/New_York"
NOW = datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc)


def _a(aid, name, due=None, points=10.0):
    return {"id": aid, "name": name, "due_at": due, "points_possible": points,
            "submission_types": ["online_upload"], "html_url": f"https://canvas.example.edu/courses/1/assignments/{aid}",
            "submission": {"workflow_state": "unsubmitted"}}


def _ws():
    snap = {
        "profile": {"name": "Test Student", "primary_email": "t@example.edu", "time_zone": NY},
        "courses": [{"id": 1, "name": "15.394 EFVC", "course_code": "15.394"}],
        "assignments": {"1": [
            _a(21, "Class Participation", points=20.0),
            _a(22, "Attendance", points=5.0),
            _a(23, "Participation reflection", due="2026-12-10T04:59:00Z"),
            _a(24, "Final paper", points=40.0),                      # undated real work: kept
            _a(25, "Problem Set 6", due="2026-12-06T04:59:00Z"),
        ]},
        "announcements": [], "calendar_events": [],
    }
    ws = Workspace(DemoSource(snap), NOW, NY)
    ws.load_everything(syllabi=False)
    ws.rank()
    return ws


def _titles(rs):
    return [r.item.title for r in rs]


def test_undated_participation_and_attendance_are_not_on_the_plan():
    ws = _ws()
    plan = build_plan(ws, "scorer_only")
    shown = _titles(plan.no_date) + _titles(plan.later) + _titles(plan.more) + [e.ranked.item.title for e in plan.entries]
    assert "Class Participation" not in shown and "Attendance" not in shown
    assert "Final paper" in _titles(plan.no_date)                   # other undated graded work stays
    assert "Participation reflection" in shown                      # a dated one stays
    md = render.plan_markdown(plan)
    assert "Class Participation" not in md and "Attendance" not in md
    assert "canvas:1:21" in ws.items                                # still in the data (the chat can find it)


def test_the_rule_is_narrow():
    class It:
        def __init__(self, title, due=None):
            self.title, self.due_utc = title, due
    assert is_standing_grade(It("Class participation"))
    assert is_standing_grade(It("In-class Participation (20%)"))
    assert is_standing_grade(It("Attendance_and_Participation"))
    assert not is_standing_grade(It("Class participation", due=NOW))
    assert not is_standing_grade(It("Final project"))
    assert not is_standing_grade(It("Participatory budgeting case"))
