"""The syllabus gives the same work another date than Canvas: Canvas wins, the item says
"check this date" with the other date (the clearest gap in existing tools, Nov 29 research)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from chief import claims, normalize, render, scorer
from chief.agent import build_plan
from chief.models import Item
from chief.sources.base import DemoSource
from chief.tools import Workspace, call_tool

NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
TZ = "America/New_York"
CANVAS_DUE = datetime(2026, 12, 4, 4, 59, tzinfo=timezone.utc)        # Thu Dec 3, 11:59 PM Eastern


def pair(syllabus_due, time_known=True):
    c = Item(id="canvas:1:1", course_id=1, course_name="C", title="Problem Set 6", kind="assignment",
             source="canvas_assignment", due_utc=CANVAS_DUE, points=20)
    s = Item(id="syllabus:1:x", course_id=1, course_name="C", title="Problem Set 6", kind="assignment",
             source="syllabus", due_utc=syllabus_due, time_known=time_known)
    normalize.dedupe([c, s])
    return c, s


def test_a_different_time_is_flagged_and_canvas_keeps_its_date():
    c, s = pair(datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc))      # syllabus: Thu 5 PM
    assert normalize.is_duplicate(s) and not normalize.is_duplicate(c)  # listed once, as before
    assert claims.has_claim(c) and c.due_utc == CANVAS_DUE
    (src, other, known), = normalize.date_conflicts(c)
    assert src == "syllabus" and other == datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc) and known


def test_same_time_or_a_day_only_syllabus_line_on_the_same_day_is_not_a_conflict():
    c, _ = pair(CANVAS_DUE + timedelta(minutes=30))
    assert not claims.has_claim(c)
    c, _ = pair(datetime(2026, 12, 3, 17, 0, tzinfo=timezone.utc), time_known=False)   # same day, no time given
    assert not claims.has_claim(c)


def test_dedupe_twice_does_not_repeat_the_flag():
    c, s = pair(datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc))
    normalize.dedupe([c, s])
    assert sum(1 for f in c.flags if f.startswith(normalize.DATE_CONFLICT)) == 1


def test_the_agent_path_flags_it_and_the_plan_says_check_it():
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ},
            "courses": [{"id": 1, "name": "Corporate Finance", "course_code": "FIN 520",
                         "syllabus_body": "<p>Problem Set 6: due Thursday, December 3 at 5:00 PM.</p>"}],
            "assignments": {"1": [{"id": 1, "name": "Problem Set 6", "due_at": "2026-12-04T04:59:00Z",
                                   "points_possible": 20, "submission_types": ["online_upload"]}]},
            "announcements": [], "calendar_events": []}
    ws = Workspace(source=DemoSource(snap), now=NOW, tzname=TZ)
    ws.load_everything()
    out, err = call_tool(ws, "add_syllabus_deadline", {"course_id": 1, "title": "Problem Set 6", "kind": "assignment",
                                                       "quote": "Problem Set 6: due Thursday, December 3 at 5:00 PM."})
    assert not err and '"duplicate_of":"canvas:1:1"' in out.replace(" ", "")
    ws.rank()
    plan = build_plan(ws, "scorer_only")
    ps6 = next(e.ranked.item for e in plan.entries if e.ranked.item.id == "canvas:1:1")
    assert claims.has_claim(ps6) and ps6.due_utc == datetime(2026, 12, 4, 4, 59, tzinfo=timezone.utc)
    assert claims.NOTE in render.plan_text(plan)
    assert "check this date" in plan.week.urgent[0].tags


def _exam(iid, title, due, source, course=1):
    return Item(id=iid, course_id=course, course_name="OM", title=title, kind="exam", source=source,
                due_utc=due, time_known=source != "syllabus")


def test_a_moved_midterm_keeps_the_canvas_date():
    """Dec 4 feedback: the syllabus said Mon 12/7 for a midterm held Thu 12/3 (in Canvas)."""
    c = _exam("canvas:1:9", "OM Midterm", datetime(2026, 12, 3, 19, 0, tzinfo=timezone.utc), "canvas_assignment")
    s = _exam("syllabus:1:m", "Midterm exam", datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc), "syllabus")
    normalize.dedupe([c, s])
    assert normalize.is_duplicate(s) and not normalize.is_duplicate(c)
    assert claims.has_claim(c)                                         # "the syllabus gives Mon 12/7"
    ranked = scorer.rank([c, s], datetime(2026, 12, 4, 14, tzinfo=timezone.utc), TZ)
    assert not any(r.item.id == "syllabus:1:m" for r in ranked)        # not "due Monday" any more


def test_a_moved_exam_is_matched_only_when_it_is_clear():
    d = datetime(2026, 12, 3, 19, 0, tzinfo=timezone.utc)
    s_due = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)
    # two Canvas midterms: ambiguous, the syllabus line stays
    items = [_exam("canvas:1:1", "Midterm 1", d, "canvas_assignment"), _exam("canvas:1:2", "Midterm 2", d, "canvas_assignment"),
             _exam("syllabus:1:m", "Midterm", s_due, "syllabus")]
    normalize.dedupe(items)
    assert not normalize.is_duplicate(items[2])
    # a final is not a midterm; another course; more than 3 weeks apart
    for c in (_exam("canvas:1:3", "Final exam", d, "canvas_assignment"),
              _exam("canvas:2:3", "Midterm", d, "canvas_assignment", course=2),
              _exam("canvas:1:4", "Midterm", d - timedelta(days=30), "canvas_assignment")):
        s = _exam("syllabus:1:m", "Midterm exam", s_due, "syllabus")
        normalize.dedupe([c, s])
        assert not normalize.is_duplicate(s), c.title
    # "Midterm 2" in the syllabus is not "Midterm 1" in Canvas
    c, s = _exam("canvas:1:1", "Midterm 1", d, "canvas_assignment"), _exam("syllabus:1:m", "Midterm 2", s_due, "syllabus")
    normalize.dedupe([c, s])
    assert not normalize.is_duplicate(s)
