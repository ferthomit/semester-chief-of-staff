"""Dec 1 red-team fixes in the code-only core (dates, summary, render, scorer, Canvas token).

C1 a date far from now shows its year; C2 '~' is escaped in plan.md; C3 a quoted token or a
pasted web address in the token box; C4 NaN / Infinity points; C5 the no-date label wording.
Inputs are the red team's (scratchpad redteam_demo / redteam_sidebar). No network, no model."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import httpx
import pytest

from chief import dates, render, scorer, summary
from chief.agent import build_plan
from chief.dates import fmt_local, parse_iso
from chief.models import Course, Item
from chief.normalize import assignment_item
from chief.sources.base import DemoSource, SourceError
from chief.sources.canvas_live import CanvasSource
from chief.tools import Workspace

NOW = datetime(2026, 12, 1, 14, 0, tzinfo=timezone.utc)          # Tue Dec 1, 9:00 AM Eastern
TZ = "America/New_York"
HOST = "canvas.example.edu"
TOKEN = "4242~FAKEtokenForTestsOnly0123456789abcdef"


def plan_for(assignments: list[dict]):
    snap = {"profile": {"id": 1, "name": "T", "time_zone": TZ},
            "courses": [{"id": 102, "name": "Hands-on Deep Learning", "course_code": "15.776", "syllabus_body": ""}],
            "assignments": {"102": assignments}, "announcements": [], "calendar_events": []}
    ws = Workspace(source=DemoSource(snap), now=NOW, tzname=TZ)
    ws.load_everything()
    ws.rank()
    return ws, build_plan(ws, "scorer_only")


def test_c1_a_date_far_from_now_shows_its_year(monkeypatch):
    # Red team F4: an instructor's typo (2027 for 2026) read as "Fri 12/3, 11:59pm", two days away.
    _, plan = plan_for([{"id": 2, "name": "Final project report", "due_at": "2027-12-04T04:59:00Z",
                         "points_possible": 100, "submission_types": ["online_upload"],
                         "submission": {"workflow_state": "unsubmitted"}}])
    line = plan.week.important[0].text
    assert line.endswith("Final project report – Fri 12/3/2027, 11:59pm"), line
    assert "Friday, December 3, 2027, end of day" in summary.spoken(plan.week)
    assert "Fri 12/3/2027, 11:59pm" in render.plan_markdown(plan)
    typo = parse_iso("2027-12-04T04:59:00Z")
    assert fmt_local(typo, TZ, now=NOW) == "Fri Dec 3, 2027, 11:59 PM"
    assert fmt_local(typo, TZ, False, NOW) == "Fri Dec 3, 2027 (time TBC)"
    # Red team F3: 1970-01-01 read as "Wed Dec 31, 7:00 PM".
    epoch = parse_iso("1970-01-01T00:00:00Z")
    assert fmt_local(epoch, TZ, now=NOW) == "Wed Dec 31, 1969, 7:00 PM"
    assert summary.short_when(epoch, TZ, now=NOW) == "Wed 12/31/1969, 7pm"
    assert summary.natural_when(epoch, NOW, TZ) == "Wednesday, December 31, 1969 at 7 PM"
    # The app's own calls pass no `now`: the current time is used.
    monkeypatch.setattr(dates, "utcnow", lambda: NOW)
    assert fmt_local(typo, TZ) == "Fri Dec 3, 2027, 11:59 PM"
    assert summary.short_when(typo, TZ, False) == "Fri 12/3/2027"
    # Semester dates read exactly as before (no year).
    due = parse_iso("2026-12-04T04:59:00Z")
    assert fmt_local(due, TZ) == fmt_local(due, TZ, now=NOW) == "Thu Dec 3, 11:59 PM"
    assert summary.short_when(due, TZ, now=NOW) == "Thu 12/3, 11:59pm"
    assert summary.natural_when(parse_iso("2026-12-14T14:00:00Z"), NOW, TZ) == "Monday, December 14 at 9 AM"
    assert fmt_local(parse_iso("2027-05-20T16:00:00Z"), TZ, now=NOW) == "Thu May 20, 12:00 PM"   # next spring


def test_c2_tilde_is_escaped_in_the_markdown_download():
    _, plan = plan_for([{"id": 3, "name": "~~strike~~ Problem Set 6", "due_at": "2026-12-03T18:00:00Z",
                         "points_possible": 20, "submission_types": ["online_upload"]}])
    md = render.plan_markdown(plan)
    assert "\\~\\~strike\\~\\~ Problem Set 6" in md
    assert "~~" not in md                                   # no strikethrough anywhere
    assert render._mdesc("~~x~~") == "\\~\\~x\\~\\~"


@pytest.mark.parametrize("pasted", ['"' + TOKEN + '"', "'" + TOKEN + "'", "“" + TOKEN + "”",
                                    "‘" + TOKEN + "’", ' "' + TOKEN + '"\n'])
def test_c3_a_token_pasted_with_quotes_works(pasted):
    # Red team F10: '"<token>"' was sent with its quotes and reported as expired.
    seen = []

    def fake(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"id": 1, "name": "Ada Example"})

    src = CanvasSource(f"https://{HOST}", pasted, allowed_hosts=[HOST], resolve_dns=False,
                       transport=httpx.MockTransport(fake))
    src.profile()
    assert seen == [f"Bearer {TOKEN}"]


@pytest.mark.parametrize("pasted", ["https://canvas.mit.edu/profile/settings", "canvas.mit.edu/profile/settings",
                                    "www.canvas.mit.edu", "canvas.mit.edu"])
def test_c3_a_web_address_in_the_token_box_gets_a_clear_message(pasted):
    calls = []
    with pytest.raises(SourceError) as info:
        CanvasSource(f"https://{HOST}", pasted, allowed_hosts=[HOST], resolve_dns=False,
                     transport=httpx.MockTransport(lambda r: calls.append(r) or httpx.Response(401)))
    assert str(info.value) == "That looks like a web address; paste the access token instead."
    assert not calls                                        # nothing was sent to Canvas
    with pytest.raises(SourceError, match="missing"):
        CanvasSource(f"https://{HOST}", '""', allowed_hosts=[HOST], resolve_dns=False)


def test_c4_nan_or_infinite_points_count_as_unknown():
    # Red team F5 / s9_nan_order: points_possible NaN dropped Problem Set 4 from the priorities;
    # Infinity jumped it to #1.
    course = Course(id=1, name="FIN 533", code="FIN 533", time_zone="")
    for bad in (float("nan"), float("inf"), "Infinity", 10**400):
        raw = {"id": 4, "name": "Problem Set 4", "due_at": "2026-12-08T21:00:00Z", "points_possible": bad}
        assert assignment_item(raw, course, NOW).points is None
    rows = [{"id": i, "name": f"Problem Set {i}", "due_at": f"2026-12-0{i}T21:00:00Z", "points_possible": 20,
             "submission_types": ["online_upload"]} for i in (3, 5, 7)]
    rows.append({"id": 4, "name": "Problem Set 4", "due_at": "2026-12-04T21:00:00Z", "points_possible": float("nan"),
                 "submission_types": ["online_upload"]})                           # due this week
    ws, plan = plan_for(rows)
    assert "Problem Set 4" in [e.ranked.item.title for e in plan.entries]
    assert any("Problem Set 4" in ln.text for ln in plan.week.urgent)
    # Items built directly (not from Canvas data) are guarded by the scorer too.
    def item(iid, pts, days):
        return Item(id=iid, course_id=1, course_name="FIN 533", title=iid, kind="assignment",
                    source="canvas_assignment", due_utc=NOW.replace(day=1 + days), points=pts)
    base = [item("a", 20.0, 2), item("b", None, 4), item("c", 20.0, 6)]
    want = [r.item.id for r in scorer.rank(base, NOW, TZ)]
    for bad in (float("nan"), float("inf")):
        got = scorer.rank([item("a", 20.0, 2), item("b", bad, 4), item("c", 20.0, 6)], NOW, TZ)
        assert [r.item.id for r in got] == want
        assert all(math.isfinite(r.score) for r in got)
        assert not any("nan" in x or "inf" in x for r in got for x in r.reasons)


def test_c5_the_no_date_label_does_not_say_graded():
    # Red team F2: a junk due date ("4000-12-04T04:59:00Z") left "Graded, no date in Canvas",
    # which reads as if the work were already graded.
    ws, _ = plan_for([{"id": 6, "name": "Problem Set 6", "due_at": "4000-12-04T04:59:00Z", "points_possible": 20,
                       "submission_types": ["online_upload"]}])
    r = next(r for r in ws.ranked if r.item.title == "Problem Set 6")
    assert r.bucket == "no_date"
    assert scorer.BUCKET_LABEL[r.bucket] == "Counts for a grade, no due date in Canvas"
    assert not any("Graded" in v for v in scorer.BUCKET_LABEL.values())
