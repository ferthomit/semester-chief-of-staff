"""Tests for chief.sources.ics: parsing, fetching (SSRF / size / secrecy) and export.

All calendars, hosts and people here are fictional. No real network calls: DNS is faked
by monkeypatching chief.netguard.resolve_public, HTTP by httpx.MockTransport.
"""
from __future__ import annotations

import time
import tracemalloc
import zlib
from datetime import date, datetime, timedelta, timezone

import httpx
import icalendar
import pytest

from chief import netguard
from chief.models import Item
from chief.sources.ics import IcsError, export_ics, fetch_ics, parse_ics

UTC = timezone.utc


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def vcal(*events: str, header: str = "") -> str:
    """Wrap VEVENT bodies (lines without BEGIN/END) into a calendar."""
    out = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Example Corp//Test Calendar//EN"]
    if header:
        out.append(header)
    for body in events:
        out += ["BEGIN:VEVENT", body.strip(), "END:VEVENT"]
    out.append("END:VCALENDAR")
    return "\r\n".join(out) + "\r\n"


# --------------------------------------------------------------------------- parse_ics


WEEKLY = """UID:weekly-seminar@example.edu
DTSTART;TZID=America/New_York:20260105T083000
DTEND;TZID=America/New_York:20260105T100000
RRULE:FREQ=WEEKLY;BYDAY=MO,WE
SUMMARY:Seminar in Imaginary Economics
LOCATION:Room 101 - Example Hall"""


def test_weekly_rrule_expanded_inside_window():
    events = parse_ics(vcal(WEEKLY), utc(2026, 1, 12), utc(2026, 1, 19))
    assert [e.start_utc for e in events] == [utc(2026, 1, 12, 13, 30), utc(2026, 1, 14, 13, 30)]
    assert all(e.end_utc == e.start_utc + timedelta(hours=1, minutes=30) for e in events)
    assert all(e.source == "ics" and e.title == "Seminar in Imaginary Economics" for e in events)
    assert events[0].location == "Room 101 - Example Hall"
    assert len({e.id for e in events}) == 2 and all(e.id.startswith("ics:") for e in events)
    # Same input -> same ids (stable across refreshes).
    assert [e.id for e in parse_ics(vcal(WEEKLY), utc(2026, 1, 12), utc(2026, 1, 19))] == [e.id for e in events]


def test_rrule_exdate_respected():
    body = WEEKLY + "\nEXDATE;TZID=America/New_York:20260114T083000"
    events = parse_ics(vcal(body), utc(2026, 1, 12), utc(2026, 1, 19))
    assert [e.start_utc for e in events] == [utc(2026, 1, 12, 13, 30)]


def test_tzid_new_york_winter_and_summer():
    winter = "UID:w@example.edu\nDTSTART;TZID=America/New_York:20260115T083000\nSUMMARY:Winter class"
    summer = "UID:s@example.edu\nDTSTART;TZID=America/New_York:20260715T083000\nSUMMARY:Summer class"
    text = vcal(winter, summer)
    (jan,) = parse_ics(text, utc(2026, 1, 1), utc(2026, 2, 1))
    (jul,) = parse_ics(text, utc(2026, 7, 1), utc(2026, 8, 1))
    assert jan.start_utc == utc(2026, 1, 15, 13, 30)
    assert jul.start_utc == utc(2026, 7, 15, 12, 30)
    assert jan.start_utc.tzinfo is not None and jan.start_utc.utcoffset() == timedelta(0)


def test_floating_times_use_x_wr_timezone_then_default():
    body = "UID:f@example.edu\nDTSTART:20260115T083000\nSUMMARY:Floating"
    window = (utc(2026, 1, 14), utc(2026, 1, 17))
    # X-WR-TIMEZONE wins when valid (Paris is UTC+1 in January).
    (paris,) = parse_ics(vcal(body, header="X-WR-TIMEZONE:Europe/Paris"), *window)
    assert paris.start_utc == utc(2026, 1, 15, 7, 30)
    # No X-WR-TIMEZONE -> default_tz.
    (ny,) = parse_ics(vcal(body), *window)
    assert ny.start_utc == utc(2026, 1, 15, 13, 30)
    (la,) = parse_ics(vcal(body), *window, default_tz="America/Los_Angeles")
    assert la.start_utc == utc(2026, 1, 15, 16, 30)
    # Invalid X-WR-TIMEZONE -> ignored, default_tz used, no crash.
    (bad,) = parse_ics(vcal(body, header="X-WR-TIMEZONE:Not/AZone"), *window)
    assert bad.start_utc == utc(2026, 1, 15, 13, 30)


def test_all_day_event_starts_at_local_midnight():
    body = "UID:a@example.edu\nDTSTART;VALUE=DATE:20260116\nDTEND;VALUE=DATE:20260117\nSUMMARY:Reading day"
    (ev,) = parse_ics(vcal(body), utc(2026, 1, 16), utc(2026, 1, 17))
    assert ev.start_utc == utc(2026, 1, 16, 5)  # midnight in New York (UTC-5)
    assert ev.end_utc == utc(2026, 1, 17, 5)
    (paris,) = parse_ics(vcal(body, header="X-WR-TIMEZONE:Europe/Paris"), utc(2026, 1, 15), utc(2026, 1, 17))
    assert paris.start_utc == utc(2026, 1, 15, 23)


def test_event_that_started_before_window_but_is_ongoing_is_kept():
    body = "UID:long@example.edu\nDTSTART:20260111T220000Z\nDTEND:20260112T020000Z\nSUMMARY:Late session"
    (ev,) = parse_ics(vcal(body), utc(2026, 1, 12), utc(2026, 1, 13))
    assert ev.title == "Late session"
    assert parse_ics(vcal(body), utc(2026, 1, 12, 3), utc(2026, 1, 13)) == []


def test_cancelled_events_skipped():
    ok = "UID:ok@example.edu\nDTSTART:20260115T150000Z\nSUMMARY:Still on"
    gone = "UID:gone@example.edu\nDTSTART:20260115T160000Z\nSTATUS:CANCELLED\nSUMMARY:Called off"
    events = parse_ics(vcal(ok, gone), utc(2026, 1, 15), utc(2026, 1, 16))
    assert [e.title for e in events] == ["Still on"]


def test_titles_and_locations_truncated_and_defaulted():
    long_title = "T" * 500
    a = f"UID:a@example.edu\nDTSTART:20260115T150000Z\nSUMMARY:{long_title}\nLOCATION:{'L' * 500}"
    b = "UID:b@example.edu\nDTSTART:20260115T160000Z"
    first, second = parse_ics(vcal(a, b), utc(2026, 1, 15), utc(2026, 1, 16))
    assert first.title == "T" * 200 and first.location == "L" * 200
    assert second.title == "(no title)" and second.location == ""


@pytest.mark.parametrize(
    "text",
    [
        "hello world",
        "<html><body>Sign in</body></html>",
        "",
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nDTSTART:20260105T080000Z\r\n",  # truncated
        "BEGIN:VEVENT\r\nUID:x\r\nDTSTART:20260105T080000Z\r\nEND:VEVENT\r\n",  # not a VCALENDAR
    ],
)
def test_malformed_text_raises(text):
    with pytest.raises(IcsError, match="Couldn't read that calendar file."):
        parse_ics(text, utc(2026, 1, 1), utc(2026, 2, 1))


def test_one_broken_event_does_not_sink_the_calendar():
    broken = "UID:broken@example.edu\nDTSTART:notadate\nSUMMARY:Broken"
    ok = "UID:ok@example.edu\nDTSTART:20260115T150000Z\nSUMMARY:Fine"
    events = parse_ics(vcal(broken, ok), utc(2026, 1, 15), utc(2026, 1, 16))
    assert [e.title for e in events] == ["Fine"]


def test_max_events_cap_keeps_earliest():
    daily = "UID:d@example.edu\nDTSTART:20260101T120000Z\nRRULE:FREQ=DAILY\nSUMMARY:Daily standup"
    events = parse_ics(vcal(daily), utc(2026, 1, 1), utc(2026, 3, 1), max_events=10)
    assert len(events) == 10
    assert events[0].start_utc == utc(2026, 1, 1, 12)
    assert events[-1].start_utc == utc(2026, 1, 10, 12)
    assert events == sorted(events, key=lambda e: e.start_utc)


def test_expensive_recurrences_are_dropped_quickly():
    minutely = "UID:m@evil.example\nDTSTART:20200101T000000Z\nRRULE:FREQ=MINUTELY\nSUMMARY:Spam"
    ancient = "UID:old@evil.example\nDTSTART:16000101T000000Z\nRRULE:FREQ=DAILY\nSUMMARY:Ancient"
    ok = "UID:ok@example.edu\nDTSTART:20260115T150000Z\nSUMMARY:Real event"
    t0 = time.monotonic()
    events = parse_ics(vcal(minutely, ancient, ok), utc(2026, 1, 12), utc(2026, 1, 19))
    assert time.monotonic() - t0 < 2.0
    assert [e.title for e in events] == ["Real event"]


def test_long_running_real_world_series_are_not_dropped():
    # A weekly meeting since 2016 and a birthday since 1950 are ordinary, cheap to expand.
    weekly = "UID:club@example.com\nDTSTART;TZID=America/New_York:20160104T180000\nRRULE:FREQ=WEEKLY;BYDAY=MO\nSUMMARY:Club night"
    birthday = "UID:bday@example.com\nDTSTART;VALUE=DATE:19500113\nRRULE:FREQ=YEARLY\nSUMMARY:Grandparent birthday"
    finished = "UID:old@example.com\nDTSTART:17000101T000000Z\nRRULE:FREQ=DAILY;UNTIL=17010101T000000Z\nSUMMARY:Long over"
    events = parse_ics(vcal(weekly, birthday, finished), utc(2026, 1, 12), utc(2026, 1, 19))
    assert [e.title for e in events] == ["Club night", "Grandparent birthday"]
    assert events[0].start_utc == utc(2026, 1, 12, 23)


def test_nested_vevents_cannot_bypass_the_budget():
    # recurring_ical_events walks the whole tree; a VEVENT hidden inside another
    # component must not get expanded (it would skip the cost check).
    spam = "BEGIN:VEVENT\r\nUID:m@evil.example\r\nDTSTART:20200101T000000Z\r\nRRULE:FREQ=MINUTELY\r\nSUMMARY:Spam\r\nEND:VEVENT"
    ok = "UID:ok@example.edu\nDTSTART:20260115T150000Z\nSUMMARY:Real event"
    in_wrapper = vcal(ok, header=f"BEGIN:X-WRAPPER\r\n{spam}\r\nEND:X-WRAPPER")
    in_event = vcal(ok + f"\r\n{spam}")
    for text in (in_wrapper, in_event):
        t0 = time.monotonic()
        events = parse_ics(text, utc(2026, 1, 12), utc(2026, 1, 19))
        assert time.monotonic() - t0 < 2.0
        assert [e.title for e in events] == ["Real event"]


def test_dense_rule_inside_the_window_is_dropped_but_ordinary_ones_kept():
    # Starts just before the window, so walking the rule is cheap, but it has 1,440
    # occurrences a day; building them all would take seconds per series.
    hours = ",".join(str(h) for h in range(24))
    minutes = ",".join(str(m) for m in range(60))
    dense = [
        f"UID:dense{i}@evil.example\nDTSTART:20260111T000000Z\nRRULE:FREQ=DAILY;BYHOUR={hours};BYMINUTE={minutes}\nSUMMARY:Dense"
        for i in range(5)
    ]
    gym = "UID:gym@example.com\nDTSTART:20250101T120000Z\nRRULE:FREQ=DAILY;BYHOUR=7,19\nSUMMARY:Gym"
    t0 = time.monotonic()
    events = parse_ics(vcal(*dense, gym), utc(2026, 1, 12), utc(2026, 1, 13))
    assert time.monotonic() - t0 < 2.0
    assert [(e.title, e.start_utc) for e in events] == [("Gym", utc(2026, 1, 12, 7)), ("Gym", utc(2026, 1, 12, 19))]


@pytest.mark.parametrize(
    "bad",
    [
        "DTSTART;VALUE=DATE:20260112\nDTEND;VALUE=DATE:99991231",
        "DTSTART:20260112T100000Z\nDTEND:99991231T235959Z",
        "DTSTART:20260112T100000Z\nDURATION:P3000000D",
        "DTSTART;VALUE=DATE:00010101\nDURATION:-P1D",
        "DTSTART:20260105T100000Z\nDURATION:P2D\nRDATE:99991231T230000Z",
    ],
)
def test_event_with_dates_out_of_range_is_skipped_not_fatal(bad):
    broken = f"UID:far@example.com\n{bad}\nSUMMARY:Forever"
    ok = "UID:ok@example.edu\nDTSTART:20260114T083000Z\nSUMMARY:Fine"
    events = parse_ics(vcal(broken, ok), utc(2026, 1, 12), utc(2026, 1, 19))
    assert [e.title for e in events] == ["Fine"]


def test_lowercase_calscale_and_duplicate_status_are_understood():
    gone = "UID:gone@example.edu\nDTSTART:20260115T160000Z\nSTATUS:CANCELLED\nSTATUS:CONFIRMED\nSUMMARY:Called off"
    ok = "UID:ok@example.edu\nDTSTART:20260115T150000Z\nSUMMARY:Still on"
    events = parse_ics(vcal(ok, gone, header="CALSCALE:gregorian"), utc(2026, 1, 15), utc(2026, 1, 16))
    assert [e.title for e in events] == ["Still on"]


def test_oversize_text_rejected_before_parsing():
    huge = vcal("UID:x@example.com\nDTSTART:20260115T150000Z\nSUMMARY:x") + "X-FILLER:" + "x" * 5_000_001
    with pytest.raises(IcsError, match="too large"):
        parse_ics(huge, utc(2026, 1, 1), utc(2026, 2, 1))


def test_canvas_style_feed_with_utc_times():
    body = "UID:event-assignment-123\nDTSTART:20261204T045900Z\nDTEND:20261204T045900Z\nSUMMARY:Problem Set 4 [FIN 101]"
    (ev,) = parse_ics(vcal(body), utc(2026, 12, 1), utc(2026, 12, 8))
    assert ev.start_utc == utc(2026, 12, 4, 4, 59)
    assert ev.end_utc is None  # zero-length -> no end


# --------------------------------------------------------------------------- fetch_ics

CAL_URL = "https://cal.example.com/owa/calendar/abc/reachcalendar.ics?token=SECRET123"
GOOD_BODY = vcal("UID:x@example.com\nDTSTART:20260115T150000Z\nSUMMARY:Fetched")


@pytest.fixture
def fake_dns(monkeypatch):
    """Public hosts resolve to a documentation-style public IP; internal ones are blocked."""
    public = {"cal.example.com", "cdn.example.com", "hop1.example.com", "hop2.example.com",
              "hop3.example.com", "hop4.example.com"}

    def resolve(host: str) -> list[str]:
        if host in public:
            return ["93.184.216.34"]
        if host == "internal.example.com":
            raise netguard.BlockedURL(f"Host {host!r} points to a private or internal address; refusing to connect.")
        raise netguard.BlockedURL(f"Could not resolve host {host!r}.")

    monkeypatch.setattr(netguard, "resolve_public", resolve)


def transport_for(handler):
    seen: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return handler(request)

    return httpx.MockTransport(wrapped), seen


def test_fetch_ok_strips_bom(fake_dns):
    transport, seen = transport_for(
        lambda r: httpx.Response(200, content=b"\xef\xbb\xbf" + GOOD_BODY.encode(), headers={"content-type": "text/calendar"})
    )
    text = fetch_ics(CAL_URL, transport=transport)
    assert text.startswith("BEGIN:VCALENDAR")
    assert seen == [CAL_URL]
    assert [e.title for e in parse_ics(text, utc(2026, 1, 15), utc(2026, 1, 16))] == ["Fetched"]


def test_fetch_webcal_becomes_https(fake_dns):
    transport, seen = transport_for(lambda r: httpx.Response(200, text=GOOD_BODY))
    fetch_ics("webcal://cal.example.com/feed.ics", transport=transport)
    assert seen == ["https://cal.example.com/feed.ics"]


def test_fetch_follows_safe_relative_and_absolute_redirects(fake_dns):
    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.host == "cal.example.com" and r.url.path == "/start":
            return httpx.Response(302, headers={"location": "/moved"})
        if r.url.host == "cal.example.com" and r.url.path == "/moved":
            return httpx.Response(301, headers={"location": "https://cdn.example.com/final.ics"})
        return httpx.Response(200, text=GOOD_BODY)

    transport, seen = transport_for(handler)
    assert fetch_ics("https://cal.example.com/start", transport=transport).startswith("BEGIN:VCALENDAR")
    assert seen == ["https://cal.example.com/start", "https://cal.example.com/moved", "https://cdn.example.com/final.ics"]


def test_redirect_to_private_host_is_blocked(fake_dns):
    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.host == "cal.example.com":
            return httpx.Response(302, headers={"location": "https://internal.example.com/latest/meta-data/"})
        return httpx.Response(200, text=GOOD_BODY)

    transport, seen = transport_for(handler)
    with pytest.raises(IcsError, match="private or internal"):
        fetch_ics(CAL_URL, transport=transport)
    assert all("internal.example.com" not in u for u in seen)  # never connected


@pytest.mark.parametrize("location", ["http://cdn.example.com/x.ics", "https://10.0.0.5/x.ics", "file:///etc/passwd"])
def test_redirect_to_non_https_or_raw_ip_is_blocked(fake_dns, location):
    transport, seen = transport_for(lambda r: httpx.Response(302, headers={"location": location}))
    with pytest.raises(IcsError):
        fetch_ics(CAL_URL, transport=transport)
    assert len(seen) == 1


def test_too_many_redirects(fake_dns):
    def handler(r: httpx.Request) -> httpx.Response:
        n = {"cal.example.com": 1, "hop1.example.com": 2, "hop2.example.com": 3, "hop3.example.com": 4}[r.url.host]
        return httpx.Response(302, headers={"location": f"https://hop{n}.example.com/x.ics"})

    transport, seen = transport_for(handler)
    with pytest.raises(IcsError, match="redirected too many times"):
        fetch_ics(CAL_URL, transport=transport, max_redirects=3)
    assert len(seen) == 4  # the original request plus 3 followed redirects


def test_http_link_rejected_before_any_request(fake_dns):
    transport, seen = transport_for(lambda r: httpx.Response(200, text=GOOD_BODY))
    with pytest.raises(IcsError, match="https"):
        fetch_ics("http://cal.example.com/feed.ics", transport=transport)
    assert seen == []


def test_non_calendar_body_rejected(fake_dns):
    transport, _ = transport_for(lambda r: httpx.Response(200, text="<!doctype html><title>Sign in</title>"))
    with pytest.raises(IcsError, match=r"didn't return a calendar \(\.ics\) file"):
        fetch_ics(CAL_URL, transport=transport)


def test_oversize_body_rejected_with_content_length(fake_dns):
    big = GOOD_BODY + "X-FILLER:" + "x" * 5000 + "\r\n"
    transport, _ = transport_for(lambda r: httpx.Response(200, text=big))
    with pytest.raises(IcsError, match="too large"):
        fetch_ics(CAL_URL, transport=transport, max_bytes=1000)


def test_oversize_body_rejected_when_streamed_without_length(fake_dns):
    def chunks():
        yield b"BEGIN:VCALENDAR\r\n"
        for _ in range(100):
            yield b"X-FILLER:" + b"x" * 100 + b"\r\n"

    def handler(r: httpx.Request) -> httpx.Response:
        resp = httpx.Response(200, content=chunks())
        assert "content-length" not in resp.headers
        return resp

    transport, _ = transport_for(handler)
    with pytest.raises(IcsError, match="too large"):
        fetch_ics(CAL_URL, transport=transport, max_bytes=1000)


def streamed(body: bytes, **headers: str) -> httpx.MockTransport:
    """A transport whose response is streamed (like a real network response), so the
    raw bytes reach fetch_ics undecoded."""
    return httpx.MockTransport(lambda r: httpx.Response(200, content=iter([body]), headers=headers))


@pytest.mark.parametrize("encoding,wbits", [("gzip", 31), ("deflate", 15)])
def test_fetch_compressed_calendar(fake_dns, encoding, wbits):
    c = zlib.compressobj(9, zlib.DEFLATED, wbits)
    body = c.compress(GOOD_BODY.encode()) + c.flush()
    text = fetch_ics(CAL_URL, transport=streamed(body, **{"content-encoding": encoding}))
    assert [e.title for e in parse_ics(text, utc(2026, 1, 15), utc(2026, 1, 16))] == ["Fetched"]


def test_gzip_bomb_is_stopped_without_inflating_it(fake_dns):
    # ~50 KB on the wire, 50 MB once inflated. We must stop at max_bytes, not inflate it all.
    c = zlib.compressobj(9, zlib.DEFLATED, 31)
    bomb = c.compress(b"BEGIN:VCALENDAR\r\n") + b"".join(c.compress(bytes(1_000_000)) for _ in range(50)) + c.flush()
    assert len(bomb) < 100_000
    tracemalloc.start()
    try:
        with pytest.raises(IcsError, match="too large"):
            fetch_ics("https://cal.example.com/x.ics", transport=streamed(bomb, **{"content-encoding": "gzip"}))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 20_000_000


@pytest.mark.usefixtures("fake_dns")
@pytest.mark.parametrize("encoding", ["gzip, gzip", "br", "zstd"])
def test_stacked_or_unknown_encodings_rejected(encoding):
    with pytest.raises(IcsError, match="encoding"):
        fetch_ics(CAL_URL, transport=streamed(b"\x1f\x8b...", **{"content-encoding": encoding}))


def test_damaged_gzip_rejected(fake_dns):
    with pytest.raises(IcsError, match="damaged"):
        fetch_ics(CAL_URL, transport=streamed(b"not gzip at all", **{"content-encoding": "gzip"}))


@pytest.mark.parametrize(
    "url",
    [
        "https://cal.example.com:99999/x.ics?token=SECRET123",  # urlsplit raises ValueError on .port
        "https://cal.example.com:abc/x.ics?token=SECRET123",
        "https://[::1/x.ics?token=SECRET123",  # broken IPv6 literal
        "https://cal.exam\tple.com/x.ics?token=SECRET123",  # urlsplit drops the tab, httpx refuses it
        "https://cal.example.com /x.ics?token=SECRET123",  # trailing space: hosts differ
    ],
)
def test_malformed_links_raise_ics_error(fake_dns, url):
    transport, seen = transport_for(lambda r: httpx.Response(200, text=GOOD_BODY))
    with pytest.raises(IcsError) as exc:
        fetch_ics(url, transport=transport)
    assert "SECRET123" not in str(exc.value)
    assert seen == []


@pytest.mark.parametrize(
    "url", ["https://93.184.216.34/x.ics", "https://[::ffff:127.0.0.1]/x.ics", "https://[2001:db8::1]/x.ics"]
)
def test_raw_ip_hosts_blocked_even_if_dns_says_public(monkeypatch, url):
    monkeypatch.setattr(netguard, "resolve_public", lambda host: ["93.184.216.34"])
    transport, seen = transport_for(lambda r: httpx.Response(200, text=GOOD_BODY))
    with pytest.raises(IcsError, match="raw IP"):
        fetch_ics(url, transport=transport)
    assert seen == []


def test_redirect_with_invalid_location_is_an_ics_error(fake_dns):
    for location in ["https://cal.example.com:abc/x", "https://[::1/x"]:
        transport, seen = transport_for(lambda r, loc=location: httpx.Response(302, headers={"location": loc}))
        with pytest.raises(IcsError):
            fetch_ics(CAL_URL, transport=transport)
        assert len(seen) == 1


def test_non_200_names_status_and_host(fake_dns):
    transport, _ = transport_for(lambda r: httpx.Response(404, text="not found"))
    with pytest.raises(IcsError) as exc:
        fetch_ics(CAL_URL, transport=transport)
    msg = str(exc.value)
    assert "404" in msg and "cal.example.com" in msg


def _raise(error: Exception):
    def handler(r: httpx.Request) -> httpx.Response:
        raise error

    return handler


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(404, text="nope " + str(r.url)),
        lambda r: httpx.Response(500),
        lambda r: httpx.Response(200, text="<html>" + str(r.url) + "</html>"),
        lambda r: httpx.Response(200, text=GOOD_BODY + "X-FILLER:" + "x" * 5000),
        lambda r: httpx.Response(302, headers={"location": "https://internal.example.com/?token=SECRET123"}),
        lambda r: httpx.Response(302, headers={"location": "http://cal.example.com/feed/abc.ics?token=SECRET123"}),
        lambda r: httpx.Response(302),
        _raise(httpx.ConnectError(f"failed to connect to {CAL_URL}")),
        _raise(httpx.ReadTimeout(f"timed out reading {CAL_URL}")),
    ],
    ids=["404", "500", "html", "oversize", "redirect-private", "redirect-http", "redirect-empty", "connect", "timeout"],
)
def test_errors_never_contain_path_or_query(fake_dns, handler):
    transport = httpx.MockTransport(handler)
    with pytest.raises(IcsError) as exc:
        fetch_ics(CAL_URL, transport=transport, max_bytes=2000)
    text = str(exc.value) + repr(exc.value)
    assert "SECRET123" not in text
    assert "reachcalendar" not in text and "/owa/" not in text
    assert exc.value.__cause__ is None


def test_blocked_original_url_never_echoes_query(fake_dns):
    for url in ["https://internal.example.com/x.ics?token=SECRET123", "http://cal.example.com/x.ics?token=SECRET123",
                "https://user:SECRET123@cal.example.com/x.ics", "https://nowhere.example.com/x.ics?token=SECRET123"]:
        with pytest.raises(IcsError) as exc:
            fetch_ics(url, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=GOOD_BODY)))
        assert "SECRET123" not in str(exc.value)


# --------------------------------------------------------------------------- export_ics

NOW = utc(2026, 11, 27, 14, 0)


def make_item(**kw) -> Item:
    base = dict(
        id="canvas:201:5001", course_id=201, course_name="FIN 101 Imaginary Finance",
        title="Problem Set 4", kind="assignment", source="canvas_assignment",
        due_utc=utc(2026, 12, 4, 4, 59), time_known=True, points=10.0, status="open",
        url="https://canvas.example.edu/courses/201/assignments/5001",
    )
    base.update(kw)
    return Item(**base)


def vevents(text: str) -> tuple[icalendar.Calendar, list]:
    cal = icalendar.Calendar.from_ical(text)
    return cal, list(cal.walk("VEVENT"))


def test_export_round_trip_basic_fields():
    tricky = 'Case: "Acme, Inc."; part A\nsee <b>notes</b> & <script>alert(1)</script>'
    items = [make_item(title=tricky)]
    cal, evs = vevents(export_ics(items, cal_name="My deadlines", now_utc=NOW))
    assert str(cal["PRODID"]) == "-//semester-chief-of-staff//EN"
    assert str(cal["VERSION"]) == "2.0"
    assert str(cal["X-WR-CALNAME"]) == "My deadlines"
    (ev,) = evs
    assert str(ev["UID"]) == "canvas:201:5001@semester-chief-of-staff"
    assert str(ev["SUMMARY"]) == f"FIN 101 Imaginary Finance: {tricky} (due 11:59 PM)"
    assert ev["DTSTART"].dt == date(2026, 12, 3)            # all day on the NY due day (Dec 4)
    assert ev["DTEND"].dt == date(2026, 12, 4) and "DURATION" not in ev
    assert ev["DTSTAMP"].dt == NOW
    assert str(ev["URL"]) == "https://canvas.example.edu/courses/201/assignments/5001"
    desc = str(ev["DESCRIPTION"])
    assert "Kind: assignment" in desc and "Points: 10" in desc and "Status: open" in desc
    assert "https://canvas.example.edu/courses/201/assignments/5001" in desc
    assert not list(ev.walk("VALARM"))                     # a 10-point problem set: no reminder noise


def test_high_stakes_items_get_a_reminder_and_notes_travel_with_the_date():
    from chief.claims import NOTE
    items = [make_item(id="canvas:201:9", title="Team project", kind="project", points=150.0),
             make_item(id="syllabus:201:x", title="Midterm exam", kind="exam", points=None, source="syllabus",
                       evidence="Wednesday, December 9: Midterm exam in class."),
             make_item(id="canvas:201:8", title="Problem Set 6", flags=["change_claim:announcement:1"])]
    _, evs = vevents(export_ics(items, now_utc=NOW))
    by_uid = {str(e["UID"]).split("@")[0]: e for e in evs}
    for uid in ("canvas:201:9", "syllabus:201:x", "canvas:201:8"):          # project, exam, disputed date
        (alarm,) = list(by_uid[uid].walk("VALARM"))
        assert str(alarm["ACTION"]) == "DISPLAY" and alarm["TRIGGER"].dt == timedelta(days=-1)
    assert "From the syllabus (date read by code): Wednesday, December 9: Midterm exam in class." in str(
        by_uid["syllabus:201:x"]["DESCRIPTION"])
    assert str(by_uid["canvas:201:8"]["DESCRIPTION"]).startswith(f"Check this date: {NOTE}.")


def test_export_skips_done_and_undated_items():
    items = [
        make_item(id="canvas:201:1"),
        make_item(id="canvas:201:2", status="submitted"),
        make_item(id="canvas:201:3", status="graded"),
        make_item(id="canvas:201:4", status="excused"),
        make_item(id="canvas:201:5", due_utc=None),
        make_item(id="canvas:201:6", status="missing"),
    ]
    _, evs = vevents(export_ics(items, now_utc=NOW))
    assert sorted(str(e["UID"]) for e in evs) == [
        "canvas:201:1@semester-chief-of-staff",
        "canvas:201:6@semester-chief-of-staff",
    ]


def test_export_time_unknown_item_is_all_day_on_local_day():
    # 04:59Z on Dec 4 is 11:59 PM on Dec 3 in New York: the all-day event is on Dec 3.
    item = make_item(id="syllabus:201:abc", source="syllabus", time_known=False, url=None, points=None)
    _, (ev,) = vevents(export_ics([item], now_utc=NOW))
    assert ev["DTSTART"].dt == date(2026, 12, 3)
    assert not isinstance(ev["DTSTART"].dt, datetime)
    assert "DURATION" not in ev
    assert "URL" not in ev
    assert "Points" not in str(ev["DESCRIPTION"])
    # A different display zone moves the day.
    _, (paris,) = vevents(export_ics([item], tzname="Europe/Paris", now_utc=NOW))
    assert paris["DTSTART"].dt == date(2026, 12, 4)


def test_export_drops_non_http_urls():
    item = make_item(url="javascript:alert(1)")
    _, (ev,) = vevents(export_ics([item], now_utc=NOW))
    assert "URL" not in ev
    assert "javascript:" not in str(ev["DESCRIPTION"])


@pytest.mark.parametrize(
    "url",
    [
        "https://canvas.example.edu/x\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:Injected",  # icalendar raises on CR/LF
        "https://canvas.example.edu/a b",
        "https://canvas.example.edu/x\x85y",
        "https://[broken/x",  # urlsplit raises ValueError
        "https:///no-host",
    ],
)
def test_export_drops_malformed_urls_without_crashing(url):
    _, (ev,) = vevents(export_ics([make_item(url=url)], now_utc=NOW))
    assert "URL" not in ev
    assert "Link:" not in str(ev["DESCRIPTION"])


def test_export_replaces_control_characters_but_keeps_newlines():
    # RFC 5545 forbids control characters in text; U+2028 / U+0085 act as line breaks in some apps.
    item = make_item(course_name="FIN 101\x85", title="Part A X-INJECTED:1\x00\x1b\nPart B")
    text = export_ics([item], cal_name="Mine ", now_utc=NOW)
    assert text.splitlines() == text.split("\r\n")[:-1]  # no stray line breaks of any kind
    cal, (ev,) = vevents(text)
    assert str(ev["SUMMARY"]) == "FIN 101 : Part A X-INJECTED:1  \nPart B (due 11:59 PM)"
    assert "X-INJECTED" not in ev
    assert str(cal["X-WR-CALNAME"]) == "Mine "


def test_export_invalid_timezone_falls_back_to_utc():
    item = make_item(time_known=False)  # 04:59Z on Dec 4
    _, (ev,) = vevents(export_ics([item], tzname="Not/AZone", now_utc=NOW))
    assert ev["DTSTART"].dt == date(2026, 12, 4)


def test_export_reads_back_through_parse_ics():
    items = [make_item(), make_item(id="syllabus:201:x", title="Midterm", kind="exam", time_known=False)]
    text = export_ics(items, now_utc=NOW)
    events = parse_ics(text, utc(2026, 12, 1), utc(2026, 12, 8))
    assert [e.title for e in events] == [
        "FIN 101 Imaginary Finance: Midterm (due)",                # all-day Dec 3 starts at NY midnight
        "FIN 101 Imaginary Finance: Problem Set 4 (due 11:59 PM)",  # all-day Dec 3 too (04:59Z Dec 4)
    ]
    assert events[0].start_utc == utc(2026, 12, 3, 5) and events[1].start_utc == utc(2026, 12, 3, 5)


def test_deadlines_are_all_day_with_the_time_in_the_title():
    """Dec 4 classmate feedback: an 11:59 PM deadline showed as a 12 AM event."""
    items = [make_item(id="canvas:201:1"),                                   # 11:59 PM NY on Dec 3
             make_item(id="canvas:201:2", due_utc=utc(2026, 12, 4, 5, 0)),  # exactly midnight NY
             make_item(id="canvas:201:3", title="Final exam", kind="exam", due_utc=utc(2026, 12, 4, 14, 0))]
    _, evs = vevents(export_ics(items, now_utc=NOW))
    by = {str(e["UID"]).split("@")[0]: e for e in evs}
    assert by["canvas:201:1"]["DTSTART"].dt == date(2026, 12, 3) and "(due 11:59 PM)" in str(by["canvas:201:1"]["SUMMARY"])
    assert by["canvas:201:2"]["DTSTART"].dt == date(2026, 12, 3) and "(due midnight)" in str(by["canvas:201:2"]["SUMMARY"])
    assert by["canvas:201:3"]["DTSTART"].dt == utc(2026, 12, 4, 14, 0)    # an exam keeps its time
    assert str(by["canvas:201:3"]["SUMMARY"]).endswith("Final exam (due)")


def test_export_empty_is_valid_calendar():
    text = export_ics([], now_utc=NOW)
    cal, evs = vevents(text)
    assert evs == [] and text.startswith("BEGIN:VCALENDAR")
