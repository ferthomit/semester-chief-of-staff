"""Dec 2 final review: the two real bugs left after PR #2.

R1 A calendar rule that never matches ("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30", every
February 30th) made dateutil search for its next date until the year 9999: about 2 s of
CPU per series, and ~700 fit in the 200 KB demo data anyone can edit (or in a calendar
link), so one paste held the server for ~30 minutes. Expansion now has a CPU-time limit.
R2 An upcoming assignment that Canvas marks "missing" was called a past deadline and left
out of the priorities. Found by the review of that fix:
R3 icalendar built zones from a calendar's own VTIMEZONE rules and kept them process-wide:
Outlook calendars read ~10x slower (the CPU limit then refused some), a crafted DST rule
cost minutes outside the limit, and the first calendar to name a TZID decided the times of
later visitors' calendars. Zones now come from zoneinfo only.
R4 (pre-existing) a past exam Canvas marks missing was also listed under exams and read
aloud; plan.md put a past missing item at row 1; the checks panel miscounted optional ones.
No network, no model."""
from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from chief import checks, render, replay, summary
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
    t0 = time.thread_time()                           # what the limit counts (wall time varies with load)
    with pytest.raises(IcsError, match="^That calendar is too complex to read.$"):
        parse_ics(text, LO, HI)
    assert time.thread_time() - t0 < 6                # was ~30 minutes
    # The next rerun with the same text is refused at once.
    t0 = time.thread_time()
    with pytest.raises(IcsError, match="too complex"):
        parse_ics(text, LO, HI)
    assert time.thread_time() - t0 < 0.5


def test_r1_the_demo_calendar_becomes_a_warning_not_an_error():
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ}, "courses": [], "assignments": {},
            "announcements": [], "calendar_events": [], "ics": calendar(NEVER, 40, tag="demo")}
    t0 = time.thread_time()
    ws = replay.demo_workspace(DemoSource(snap), NOW, TZ)
    assert time.thread_time() - t0 < 6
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


def outlook_zone(name: str = "Eastern Standard Time", std: str = "-0500", dst: str = "-0400",
                 std_rule: str = "FREQ=YEARLY;INTERVAL=1;BYDAY=1SU;BYMONTH=11",
                 dst_rule: str = "FREQ=YEARLY;INTERVAL=1;BYDAY=2SU;BYMONTH=3") -> str:
    """A VTIMEZONE the way Outlook / Exchange exports it."""
    return (f"BEGIN:VTIMEZONE\r\nTZID:{name}\r\n"
            f"BEGIN:STANDARD\r\nDTSTART:16010101T020000\r\nTZOFFSETFROM:{dst}\r\nTZOFFSETTO:{std}\r\n"
            f"RRULE:{std_rule}\r\nEND:STANDARD\r\n"
            f"BEGIN:DAYLIGHT\r\nDTSTART:16010101T020000\r\nTZOFFSETFROM:{std}\r\nTZOFFSETTO:{dst}\r\n"
            f"RRULE:{dst_rule}\r\nEND:DAYLIGHT\r\nEND:VTIMEZONE\r\n")


def outlook_calendar(n: int, zone: str, tzid: str = "Eastern Standard Time", since: str = "20200907",
                     extra: str = "") -> str:
    events = "".join(f"BEGIN:VEVENT\r\nUID:class{i}@outlook\r\nSUMMARY:Class {i}\r\n"
                     f"DTSTART;TZID={tzid}:{since}T103000\r\nDTEND;TZID={tzid}:{since}T120000\r\n"
                     f"RRULE:FREQ=WEEKLY;BYDAY=MO,WE\r\nEND:VEVENT\r\n" for i in range(n))
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:Microsoft Exchange Server 2010\r\n{extra}{zone}{events}END:VCALENDAR\r\n"


def test_r3_an_outlook_calendar_reads_fast_with_the_right_times():
    # The review's case: 30 weekly classes since 2020, Exchange zone. Refused on the first
    # version of this fix (3 s of CPU); 1.3 s on main.
    t0 = time.thread_time()
    events = parse_ics(outlook_calendar(30, outlook_zone()), LO, HI)
    assert time.thread_time() - t0 < 1.0
    assert len(events) == 30 * 6                       # Mon/Wed, Dec 7 - Dec 23
    assert {e.start_utc.strftime("%H:%M") for e in events} == {"15:30"}   # 10:30 AM Eastern = 15:30 UTC


def test_r3_one_calendar_cannot_change_another_calendars_times():
    # Before: the first calendar to define a Windows zone name set it for the whole process.
    # A name no other test uses, so the attacker's calendar really is the first one.
    tokyo = "Tokyo Standard Time"
    bogus = outlook_zone(name=tokyo, std="+0300", dst="+0300")
    parse_ics(outlook_calendar(1, bogus, tzid=tokyo, since="20261207"), LO, HI)
    real = outlook_zone(name=tokyo, std="+0900", dst="+0900")
    events = parse_ics(outlook_calendar(1, real, tzid=tokyo, since="20261207"), LO, HI)
    assert [e.start_utc.strftime("%m-%d %H:%M") for e in events][:2] == ["12-07 01:30", "12-09 01:30"]


def test_r3_an_unknown_zone_with_no_definition_reads_in_the_calendars_or_the_students_zone():
    events = parse_ics(outlook_calendar(1, "", tzid="Mystery Zone", since="20261207"), LO, HI)
    assert events[0].start_utc.strftime("%m-%d %H:%M") == "12-07 15:30"           # student's zone: New York
    paris = outlook_calendar(1, "", tzid="Mystery Zone", since="20261207", extra="X-WR-TIMEZONE:Europe/Paris\r\n")
    assert parse_ics(paris, LO, HI)[0].start_utc.strftime("%m-%d %H:%M") == "12-07 09:30"


EU_RULES = dict(std_rule="FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=10", dst_rule="FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=3")


@pytest.mark.parametrize("zone, tzid, want", [
    # Outlook stores invites from other systems under "Customized Time Zone" with the sender's rules.
    (outlook_zone("Customized Time Zone", std="+0100", dst="+0200", **EU_RULES), "Customized Time Zone", "09:30"),
    (outlook_zone("Customized Time Zone", std="-0800", dst="-0700"), "Customized Time Zone", "18:30"),
    (outlook_zone("Customized Time Zone"), "Customized Time Zone", "15:30"),
    # Apple writes "last Sunday" as BYMONTHDAY=25,...,31.
    (outlook_zone("Custom London", std="+0000", dst="+0100",
                  std_rule="FREQ=YEARLY;BYMONTH=10;BYDAY=SU;BYMONTHDAY=25,26,27,28,29,30,31",
                  dst_rule="FREQ=YEARLY;BYMONTH=3;BYDAY=SU;BYMONTHDAY=25,26,27,28,29,30,31"), "Custom London", "10:30"),
    # A fixed offset (Exchange's tzone://Microsoft/Utc, "UTC+11").
    (outlook_zone('tzone://Microsoft/Utc', std="+0000", dst="+0000"), '"tzone://Microsoft/Utc"', "10:30"),
])
def test_r5_a_zone_the_calendar_defines_is_matched_by_its_rules(zone, tzid, want):
    # The review of the rework: these were read in the student's zone, hours off.
    events = parse_ics(outlook_calendar(1, zone, tzid=tzid, since="20261207"), LO, HI)
    assert events[0].start_utc.strftime("%m-%d %H:%M") == f"12-07 {want}"


def test_r5_a_custom_zone_series_keeps_its_utc_exceptions():
    zone = outlook_zone("Customized Time Zone")                       # Eastern rules
    extra_ev = ("BEGIN:VEVENT\r\nUID:s1\r\nSUMMARY:Series\r\nDTSTART;TZID=Customized Time Zone:20261202T100000\r\n"
                "DTEND;TZID=Customized Time Zone:20261202T110000\r\nRRULE:FREQ=WEEKLY\r\n"
                "EXDATE:20261209T150000Z\r\nEND:VEVENT\r\n")
    text = f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\n{zone}{extra_ev}END:VCALENDAR\r\n"
    got = [e.start_utc.strftime("%m-%d %H:%M") for e in parse_ics(text, LO, HI)]
    assert got == ["12-16 15:00", "12-23 15:00"]                     # 12-09 excluded, Eastern times


@pytest.mark.parametrize("tzid", ["/x" * 150 + "/UTC", "A" * 200])
def test_r5_absurd_zone_names_are_refused_before_parsing(tzid):
    # 337 such properties cost 15 s of CPU in icalendar's lookups (200 KB demo paste), 258 s for a 2 MB link.
    lines = "".join(f"EXDATE;TZID={tzid}:20261209T100000\r\n" for _ in range(50))
    text = (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:a\r\nSUMMARY:x\r\n"
            f"DTSTART:20261207T100000Z\r\n{lines}END:VEVENT\r\nEND:VCALENDAR\r\n")
    t0 = time.thread_time()
    with pytest.raises(IcsError, match="too complex"):
        parse_ics(text, LO, HI)
    assert time.thread_time() - t0 < 0.5


def test_r5_many_distinct_zone_names_are_refused_and_real_vendor_names_still_work():
    many = "".join(f"EXDATE;TZID=/v{i}/UTC:20261209T100000\r\n" for i in range(101))
    text = (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:a\r\nSUMMARY:x\r\n"
            f"DTSTART:20261207T100000Z\r\n{many}END:VEVENT\r\nEND:VCALENDAR\r\n")
    with pytest.raises(IcsError, match="too complex"):
        parse_ics(text, LO, HI)
    lightning = "/freeassociation.sourceforge.net/Tzfile/America/Argentina/Buenos_Aires"   # 6 slashes, 72 characters
    events = parse_ics(outlook_calendar(1, "", tzid=lightning, since="20261207"), LO, HI)
    assert events[0].start_utc.strftime("%m-%d %H:%M") == "12-07 13:30"                  # 10:30 in Buenos Aires


@pytest.mark.parametrize("rule", ["FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30", "FREQ=MINUTELY"])
def test_r3_a_crafted_zone_rule_is_never_expanded(rule):
    # Before: 2.6 s per never-matching DST part, or 16 s and 500 MB for a MINUTELY one, outside
    # the CPU limit and never freed.
    parts = "".join(f"BEGIN:DAYLIGHT\r\nDTSTART:20100101T000000\r\nTZOFFSETFROM:-0500\r\nTZOFFSETTO:-0400\r\n"
                    f"RRULE:{rule}\r\nEND:DAYLIGHT\r\n" for _ in range(8))
    zone = f"BEGIN:VTIMEZONE\r\nTZID:Trap\r\n{parts}END:VTIMEZONE\r\n"
    t0 = time.thread_time()
    events = parse_ics(outlook_calendar(1, zone, tzid="Trap", since="20261207"), LO, HI)
    assert time.thread_time() - t0 < 1.0
    assert events and events[0].start_utc.strftime("%m-%d %H:%M") == "12-07 14:30"   # the zone's one offset, -4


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


def test_r4_a_past_missing_exam_is_only_the_check_it_line():
    rows = [{"id": 9, "name": "Midterm Exam", "due_at": "2026-12-02T19:00:00Z", "points_possible": 100,
             "submission_types": ["online_quiz"],
             "submission": {"workflow_state": "unsubmitted", "missing": True, "submitted_at": None}},
            {"id": 6, "name": "Problem Set 6", "due_at": "2026-12-08T21:00:00Z", "points_possible": 20,
             "submission_types": ["online_upload"]}]
    ws, plan = plan_for(rows)
    exam = next(r for r in ws.ranked if r.item.title == "Midterm Exam")
    assert exam.bucket == "overdue" and exam.item.kind == "exam"
    assert [ln.item_id for ln in plan.week.past] == [exam.item.id]
    assert not plan.week.exams and not plan.week.exams_spoken
    assert "Midterm" not in summary.spoken(plan.week)
    md = render.plan_markdown(plan)
    assert "Canvas marks 1 past deadline as missing" in md
    details = md.split("## Details", 1)[1]
    assert details.lstrip().startswith("### ") and "Problem Set 6" in details.split("###")[1]
    assert "Midterm Exam" not in details
    assert "Canvas marks 1 past deadline as missing" in render.plan_html(plan)


def test_r4_the_checks_panel_counts_past_missing_items_as_the_week_shows_them():
    rows = [{"id": 7, "name": "Optional reading quiz", "due_at": "2026-12-02T19:00:00Z", "points_possible": 0,
             "submission_types": ["online_quiz"],
             "submission": {"workflow_state": "unsubmitted", "missing": True, "submitted_at": None}}]
    ws, plan = plan_for(rows)
    assert not plan.week.past                          # optional: no "check it" line
    found = {c.name: c.found for c in checks.report(ws, plan)}
    assert found["Past deadlines Canvas marks missing"] == 0
    assert found["Optional, ungraded and class sessions"] == 1


def test_r5_plan_md_keeps_the_check_this_date_warning_and_counts_extra_past_items():
    rows = [{"id": i, "name": f"Group memo {i}", "due_at": f"2026-12-0{i}T19:00:00Z", "points_possible": 20,
             "submission_types": ["online_upload"],
             "submission": {"workflow_state": "unsubmitted", "missing": True, "submitted_at": None}}
            for i in (1, 2, 3)]
    rows.append(dict(rows[0], id=9, name="Group memo 9", due_at="2026-11-30T19:00:00Z"))
    ws, plan = plan_for(rows)
    assert len(plan.week.past) == 4
    line = summary.past_line(plan.week)
    assert "Canvas marks 4 past deadlines as missing" in line and "+1 more (under Everything else in the app)" in line
    memo = next(e.ranked.item for e in plan.entries if e.ranked.item.title == "Group memo 1")
    memo.flags = list(memo.flags or []) + ["date_conflict:announcement"]       # an announcement moved it
    md = render.plan_markdown(plan)
    assert "Check these dates (an announcement may change them): " in md and "Group memo 1" in md
