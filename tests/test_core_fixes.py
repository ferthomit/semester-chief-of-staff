"""Regression tests for the red-team findings in the core (dates, normalize, scorer, tools,
guard). Offline: no network, no LLM. All data is fictional (example.edu)."""
import json
from datetime import date, datetime, timedelta, timezone

from chief import guard, normalize, scorer
from chief.dates import fmt_local, parse_date_in_text, parse_iso
from chief.models import Course, Item, Ranked
from chief.sources.base import DemoSource
from chief.tools import Workspace, call_tool

NY = "America/New_York"
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)   # Mon Nov 30, 10:00 AM Eastern


def _snap(courses, assignments=None, announcements=None, events=None, tz=NY):
    return {"profile": {"id": 1, "name": "Test Student", "primary_email": "t@example.edu", "time_zone": tz},
            "courses": courses, "assignments": assignments or {}, "announcements": announcements or [],
            "calendar_events": events or []}


def _a(aid, name, due, pts=10, sub=None):
    return {"id": aid, "name": name, "due_at": due, "points_possible": pts, "submission_types": ["online_upload"],
            "html_url": f"https://canvas.example.edu/courses/1/assignments/{aid}",
            "submission": sub or {"workflow_state": "unsubmitted", "missing": False}}


def _ws(snap, now=NOW, tz=None):
    return Workspace(source=DemoSource(snap), now=now, tzname=tz or snap["profile"]["time_zone"])


def _first_json(out: str) -> dict:
    return json.loads(out.split("\n", 1)[0])


# ---- status ---------------------------------------------------------------------------
def test_missing_work_auto_graded_zero_is_still_missing():
    sub = {"workflow_state": "graded", "score": 0, "grade": "0", "submitted_at": None,
           "missing": True, "late_policy_status": "missing", "excused": False}
    ws = _ws(_snap([{"id": 1, "name": "C1"}], {"1": [_a(7, "Problem Set 4", "2026-11-28T04:59:00Z", 100, sub)]}))
    ws.load_everything()
    assert ws.items["canvas:1:7"].status == "missing"
    assert [r.item.id for r in scorer.plan_items(ws.rank())] == ["canvas:1:7"]


def test_really_graded_work_stays_done():
    sub = {"workflow_state": "graded", "score": 8, "submitted_at": "2026-11-27T12:00:00Z", "missing": False}
    ws = _ws(_snap([{"id": 1, "name": "C1"}], {"1": [_a(7, "Problem Set 4", "2026-11-28T04:59:00Z", 10, sub)]}))
    ws.load_everything()
    assert ws.items["canvas:1:7"].done


# ---- all-day exam events -----------------------------------------------------------------
def test_all_day_exam_event_keeps_its_day_and_stays_until_the_evening():
    ev = {"id": 9, "title": "Final Exam", "all_day": True, "all_day_date": "2026-12-03",
          "start_at": "2026-12-03T05:00:00Z", "end_at": "2026-12-03T05:00:00Z", "context_code": "course_1"}
    snap = _snap([{"id": 1, "name": "C1"}], events=[ev], tz="America/Los_Angeles")
    morning_of_exam = datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc)   # 8 AM Pacific, exam day
    ws = _ws(snap, now=morning_of_exam)
    ws.load_everything()
    it = ws.items["event:9"]
    assert not it.time_known
    assert fmt_local(it.due_utc, "America/Los_Angeles", False) == "Thu Dec 3 (time TBC)"
    assert "event:9" in [r.item.id for r in scorer.plan_items(ws.rank())]


# ---- syllabus date parser ---------------------------------------------------------------------
def test_time_zone_written_in_the_quote_wins():
    p = parse_date_in_text("Final project due Dec 3, 11:59pm ET", date(2026, 11, 27), "America/Los_Angeles")
    assert p.due_utc == datetime(2026, 12, 4, 4, 59, tzinfo=timezone.utc)
    assert fmt_local(p.due_utc, "America/Los_Angeles") == "Thu Dec 3, 8:59 PM" and p.warnings


def test_time_without_am_pm_is_not_guessed():
    p = parse_date_in_text("Problem Set 7 due December 4 by 11:59", date(2026, 11, 27), NY)
    assert not p.time_known and p.warnings
    assert fmt_local(p.due_utc, NY, p.time_known) == "Fri Dec 4 (time TBC)"


def test_several_dates_pick_the_one_marked_due_and_never_borrow_a_time():
    ref = date(2026, 11, 27)
    p = parse_date_in_text("Problem Set 5 released Dec 1, due Dec 8 at 11:59pm", ref, NY, "Problem Set 5")
    assert fmt_local(p.due_utc, NY) == "Tue Dec 8, 11:59 PM" and p.warnings
    p = parse_date_in_text("Draft due Dec 3; final version due Dec 10 at 5pm", ref, NY, "Final version")
    assert fmt_local(p.due_utc, NY) == "Thu Dec 10, 5:00 PM"
    p = parse_date_in_text("Draft due Dec 3; final version due Dec 10 at 5pm", ref, NY, "Draft")
    assert fmt_local(p.due_utc, NY, p.time_known) == "Thu Dec 3 (time TBC)"
    p = parse_date_in_text("Dec 3: Problem Set 4 due; Dec 10: Problem Set 5 due", ref, NY, "Problem Set 5")
    assert fmt_local(p.due_utc, NY, p.time_known) == "Thu Dec 10 (time TBC)"
    p = parse_date_in_text("Lecture 20 on Dec 1 at 2pm; Project report due December 8", ref, NY, "Project report")
    assert fmt_local(p.due_utc, NY, p.time_known) == "Tue Dec 8 (time TBC)"     # 2pm belongs to the lecture


def test_date_range_uses_the_end_date():
    p = parse_date_in_text("Take-home final: Dec 14-18, submit by Friday 5pm", date(2026, 11, 27), NY)
    assert fmt_local(p.due_utc, NY) == "Fri Dec 18, 5:00 PM" and p.warnings


# ---- add_syllabus_deadline ----------------------------------------------------------------------
def _syllabus_ws(text, now=NOW, tz=NY):
    ws = _ws(_snap([{"id": 1, "name": "C1", "syllabus_body": f"<p>{text}</p>"}], tz=tz), now=now, tz=tz)
    call_tool(ws, "get_syllabus", {"course_id": 1})
    return ws


def test_title_must_come_from_the_quote():
    q = "Thursday, December 3: Midterm exam at 7:00 PM"
    ws = _syllabus_ws(q)
    out, err = call_tool(ws, "add_syllabus_deadline",
                         {"course_id": 1, "title": "Re-register at exam-signup.example", "kind": "exam", "quote": q})
    assert err and "title" in out.lower()
    out, err = call_tool(ws, "add_syllabus_deadline", {"course_id": 1, "title": "Midterm exam", "kind": "exam", "quote": q})
    assert not err and _first_json(out)["due_local"] == "Thu Dec 3, 7:00 PM"


def test_far_future_and_past_syllabus_dates_are_refused():
    for q in ("Midterm exam: December 1, 2099", "Midterm exam: March 3, 2020"):
        ws = _syllabus_ws(q)
        out, err = call_tool(ws, "add_syllabus_deadline", {"course_id": 1, "title": "Midterm exam", "kind": "exam", "quote": q})
        assert err, out


def test_calendar_midterm_and_syllabus_midterm_are_listed_once():
    ev = {"id": 77, "title": "Midterm", "start_at": "2026-12-04T00:00:00Z", "end_at": "2026-12-04T02:00:00Z",
          "context_code": "course_1"}
    q = "Midterm: Thursday, December 3, 7-9pm"
    ws = _ws(_snap([{"id": 1, "name": "C1", "syllabus_body": f"<p>{q}</p>"}], events=[ev]))
    for name, args in (("list_courses", {}), ("get_assignments", {"course_id": 1}), ("get_syllabus", {"course_id": 1})):
        call_tool(ws, name, args)
    call_tool(ws, "add_syllabus_deadline", {"course_id": 1, "title": "Midterm exam", "kind": "exam", "quote": q})
    call_tool(ws, "get_calendar", {"days_ahead": 7})
    ids = [p["item_id"] for p in _first_json(call_tool(ws, "rank_priorities", {})[0])["priorities"]]
    assert len(ids) == 1


# ---- de-duplication ------------------------------------------------------------------------------
def test_different_canvas_assignments_are_not_merged_and_status_is_not_copied():
    done = {"workflow_state": "submitted", "submitted_at": "2026-11-29T12:00:00Z"}
    rows = [_a(1, "Lab 3 Pre-lab Quiz", "2026-12-03T04:59:00Z", 5, done), _a(2, "Lab 3", "2026-12-03T04:59:00Z", 20),
            _a(3, "Homework 3 Part A", "2026-12-02T04:59:00Z"), _a(4, "Homework 3 Part B", "2026-12-03T04:59:00Z")]
    ws = _ws(_snap([{"id": 1, "name": "C1"}], {"1": rows}))
    ws.load_everything()
    assert ws.items["canvas:1:2"].status == "open"
    shown = {r.item.title for r in scorer.plan_items(ws.rank())}
    assert {"Lab 3", "Homework 3 Part A", "Homework 3 Part B"} <= shown


# ---- model text cleaning ----------------------------------------------------------------------------
def test_clean_model_text_removes_bare_domains_and_lookalike_addresses():
    for s in ("Upload PS6 at pset-portal.example/ps6", "see bit.ly/3xYz", "Contact ta＠evil.example",
              "hxxps://evil.example"):
        out = guard.clean_model_text(s)
        assert "example" not in out and "bit.ly" not in out, out


# ---- plan selection ------------------------------------------------------------------------------------
def _r(i, source, bucket, score):
    it = Item(id=f"{source}:{i}", course_id=1, course_name="C1", title=f"{source} {i}", kind="exam" if source != "canvas_assignment" else "assignment",
              source=source, due_utc=NOW + timedelta(days=3), points=10.0)
    return Ranked(it, score, bucket, None, [])


def test_syllabus_flood_never_pushes_canvas_work_out():
    canvas = [_r(i, "canvas_assignment", "this_week", 40 - i) for i in range(12)]
    flood = [_r(i, "syllabus", "this_week", 90 - i) for i in range(15)]
    ranked = sorted(canvas + flood, key=lambda r: -r.score)
    shown, hidden = scorer.plan_select(ranked)
    ids = {r.item.id for r in shown}
    assert all(r.item.id in ids for r in canvas)
    assert len([r for r in shown if r.item.source == "syllabus"]) == scorer.OTHER_ALWAYS_MAX
    assert len(hidden) == 15 - scorer.OTHER_ALWAYS_MAX


def test_a_real_exam_is_not_hidden_behind_an_optional_reading():
    # A busy week: 10 Canvas items due in 7 days + 2 big Canvas items to start, and the
    # midterm found in the syllabus with the second-best score.
    canvas = [_r(i, "canvas_assignment", "this_week", 50 - 3 * i) for i in range(10)]
    canvas += [_r(20, "canvas_assignment", "start_now", 54), _r(21, "canvas_assignment", "start_now", 35)]
    exam = _r(1, "syllabus", "this_week", 55.7)
    ranked = sorted(canvas + [exam], key=lambda r: -r.score)
    shown, hidden = scorer.plan_select(ranked)
    assert exam in shown and not hidden and len(shown) == 13
    assert [r.score for r in shown] == sorted((r.score for r in shown), reverse=True)


# ---- malformed data ------------------------------------------------------------------------------------
def test_garbage_years_mean_no_date_and_naive_times_are_utc():
    assert parse_iso("0001-01-01T00:00:00Z") is None
    assert parse_iso("9999-12-31T23:00:00Z") is None
    assert parse_iso("2026-11-27T10:00:00") == datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)


def test_demo_source_tolerates_odd_fields():
    snap = _snap([{"id": 1, "name": "C1"}],
                 {"1": [dict(_a(1, "Problem Set 1", "0001-01-01T00:00:00Z"), submission_types=[["x"]]),
                        _a(2, "Problem Set 2", "2026-12-02T04:59:00Z")]},
                 announcements=[{"id": 5, "title": "Hi", "message": "<p>Hello</p>", "posted_at": "2026-11-29T10:00:00",
                                 "context_code": "course_1"}])
    ws = _ws(snap)
    ws.load_everything()
    ws.rank()
    assert ws.items["canvas:1:1"].due_utc is None
    assert "canvas:1:2" in [r.item.id for r in scorer.plan_items(ws.ranked)]
    for bad in ({"profile": []}, {"assignments": [1, 2]}, {"courses": "abc"}):
        src = DemoSource({**snap, **bad})
        assert isinstance(src.profile(), dict) and isinstance(src.courses(), list) and src.assignments(1) is not None
