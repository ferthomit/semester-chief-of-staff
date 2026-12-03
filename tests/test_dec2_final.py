"""Dec 2 final review: the two real bugs left after PR #2.

R1 A calendar rule that never matches ("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30", every
February 30th) made dateutil search for its next date until the year 9999: about 2 s of
CPU per series, and ~700 fit in the 200 KB demo data anyone can edit (or in a calendar
link), so one paste held the server for ~30 minutes. Expansion now has a CPU-time limit.
R2 An upcoming assignment that Canvas marks "missing" was called a past deadline and left
out of the priorities. No network, no model."""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from chief import replay
from chief.agent import build_plan
from chief.sources.base import DemoSource
from chief.sources.ics import IcsError, parse_ics
from chief.tools import Workspace

NOW = datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc)          # Fri Dec 4, 9:00 AM Eastern
TZ = "America/New_York"
LO, HI = NOW - timedelta(hours=12), NOW + timedelta(days=21)      # the window the app reads
NEVER = "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30"


def calendar(rule: str, n: int, tag: str = "x") -> str:
    events = "".join(f"BEGIN:VEVENT\r\nUID:{tag}{i}\r\nDTSTART:20260101T100000Z\r\nSUMMARY:Event {i}\r\n"
                     f"RRULE:{rule}\r\nEND:VEVENT\r\n" for i in range(n))
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n{events}END:VCALENDAR\r\n"


def test_r1_never_matching_rules_stop_at_the_cpu_limit():
    text = calendar(NEVER, 736)                       # the review's count: fits under the 200 KB cap
    t0 = time.monotonic()
    with pytest.raises(IcsError, match="^That calendar is too complex to read.$"):
        parse_ics(text, LO, HI)
    assert time.monotonic() - t0 < 6                  # was ~30 minutes
    # The next rerun with the same text is refused at once.
    t0 = time.monotonic()
    with pytest.raises(IcsError, match="too complex"):
        parse_ics(text, LO, HI)
    assert time.monotonic() - t0 < 0.5


def test_r1_the_demo_calendar_becomes_a_warning_not_an_error():
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ}, "courses": [], "assignments": {},
            "announcements": [], "calendar_events": [], "ics": calendar(NEVER, 40, tag="demo")}
    t0 = time.monotonic()
    ws = replay.demo_workspace(DemoSource(snap), NOW, TZ)
    assert time.monotonic() - t0 < 6
    assert ws.ics_events == []
    assert ws.warnings == ["The student's calendar (ICS in the demo data): That calendar is too complex to read."]


def test_r1_the_previous_trace_function_is_restored():
    before = sys.gettrace()

    def outer(frame, event, arg):
        return None

    sys.settrace(outer)
    try:
        with pytest.raises(IcsError, match="too complex"):
            parse_ics(calendar(NEVER, 5, tag="trace"), LO, HI, cpu_seconds=0.2)
        assert sys.gettrace() is outer
        assert parse_ics(calendar("FREQ=WEEKLY;BYDAY=MO", 3, tag="ok"), LO, HI, cpu_seconds=0.2)
        assert sys.gettrace() is outer
    finally:
        sys.settrace(before)


def test_r1_a_normal_calendar_is_read_in_full():
    text = calendar("FREQ=WEEKLY;BYDAY=MO,WE,FR;UNTIL=20270601T000000Z", 40, tag="class")
    events = parse_ics(text, LO, HI)
    unlimited = parse_ics(text, LO, HI, cpu_seconds=float("inf"))
    assert len(events) == len(unlimited) > 300
    assert [e.id for e in events] == [e.id for e in unlimited]


def plan_for(assignments: list[dict]):
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ},
            "courses": [{"id": 102, "name": "Hands-on Deep Learning", "course_code": "15.776", "syllabus_body": ""}],
            "assignments": {"102": assignments}, "announcements": [], "calendar_events": []}
    ws = Workspace(source=DemoSource(snap), now=NOW, tzname=TZ)
    ws.load_everything()
    ws.rank()
    return ws, build_plan(ws, "scorer_only")


def test_r2_an_upcoming_assignment_marked_missing_stays_in_the_priorities():
    row = {"id": 6, "name": "Problem Set 6", "due_at": "2026-12-05T21:00:00Z", "points_possible": 20,
           "submission_types": ["online_upload"],
           "submission": {"workflow_state": "unsubmitted", "missing": True, "submitted_at": None}}
    ws, plan = plan_for([row])
    r = next(r for r in ws.ranked if r.item.title == "Problem Set 6")
    assert r.item.status == "missing"                 # what Canvas said is kept
    assert r.bucket != "overdue"
    assert r.reasons[0].startswith("due ") and not any("MISSING" in x for x in r.reasons)
    assert any("Problem Set 6" in ln.text for ln in plan.week.urgent)
    assert not plan.week.past
    # A past deadline Canvas marks missing is still the small "check it" line.
    ws, plan = plan_for([dict(row, due_at="2026-12-03T21:00:00Z")])
    r = next(r for r in ws.ranked if r.item.title == "Problem Set 6")
    assert r.bucket == "overdue" and r.reasons[0].startswith("MISSING")
    assert [ln.item_id for ln in plan.week.past] == [r.item.id]
