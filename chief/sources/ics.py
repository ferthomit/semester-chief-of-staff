"""Personal calendars (ICS): fetch a calendar link, parse it, export deadlines.

Students paste a calendar link: an Outlook "publish calendar" ICS link, a Google
"secret address in iCal format", or the Canvas calendar feed. Our server does the
fetching, so this module is careful about three things:

- SSRF: the link, and every redirect target, goes through `chief.netguard.check_url`
  (https only, default port, host names that resolve to public IPs only), and we check
  that httpx would connect to exactly the host that was checked.
- Abuse: the body is size-capped (after decompression, which we do ourselves in bounded
  steps) and time-capped, must look like a calendar, and recurrence rules that would take
  ages to expand are dropped before expansion.
- Secrets: calendar links carry their access token in the path or query, so error
  messages name the host only, never the full link.
"""
from __future__ import annotations

import hashlib
import ipaddress
import math
import re
import sys
import time
import warnings
import zlib
from datetime import date, datetime, time as dtime, timedelta, timezone, tzinfo
from typing import Any, Optional
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx
import icalendar
import recurring_ical_events
from icalendar.timezone import tzp as _icalendar_tzp

from chief import netguard
from chief.models import CalendarEvent, Item

PRODID = "-//semester-chief-of-staff//EN"
UID_DOMAIN = "semester-chief-of-staff"

_REDIRECT_CODES = {301, 302, 303, 307, 308}
_NOT_A_CALENDAR = "That link didn't return a calendar (.ics) file."
_UNREADABLE = "Couldn't read that calendar file."
_BAD_LINK = "That doesn't look like a valid calendar link."
_USER_AGENT = "semester-chief-of-staff/1.0 (calendar import)"

# Content encodings we accept. We decompress them ourselves (see _read_capped);
# wbits 32 + 15 lets zlib accept either a gzip or a zlib header.
_ZLIB_ENCODINGS = ("gzip", "x-gzip", "deflate")
_ZLIB_WBITS = 32 + zlib.MAX_WBITS

# The window we ask the recurrence library for is widened by this much on each side.
# Floating times and all-day dates are compared by the library in a zone that may differ
# from the one we finally apply (at most ~14 hours), so we over-fetch and then filter
# exactly on the UTC times we computed ourselves.
_WINDOW_SLACK = timedelta(days=1)

# Recurrence-expansion budget. dateutil walks a rule from its DTSTART, one step at a
# time (~2 microseconds per step), so "FREQ=MINUTELY since 2020" or "FREQ=DAILY since
# 1600" can pin the server's CPU for minutes. Each occurrence that lands in the window is
# built as a full component (~35 microseconds and a few KB of memory), so a rule with
# thousands of occurrences per day is just as bad; we charge 100 steps per occurrence,
# which caps a calendar at roughly 20,000 occurrences in the window. We estimate the cost
# per series, in steps, and drop series that are too expensive. Real calendars stay far
# below these numbers.
_STEPS_PER_YEAR = {"YEARLY": 1, "MONTHLY": 12, "WEEKLY": 53, "DAILY": 366}
_DAY_LEVEL_RULES = ("BYDAY", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO")
_COST_PER_OCCURRENCE = 100
_MAX_SERIES_COST = 100_000
_MAX_TOTAL_COST = 2_000_000
_YEAR_SECONDS = 365.25 * 86400

# parse_ics also reads calendars that did not come through fetch_ics (demo data that
# anyone can edit), so it has its own size cap. 2 MB parses in about 2 seconds.
_MAX_TEXT_CHARS = 5_000_000

_UTC = ZoneInfo("UTC")
_EVENT_FIELDS = set(getattr(CalendarEvent, "__dataclass_fields__", {}))

# Time zones a calendar defines itself (VTIMEZONE). For a TZID that is not a known zone
# name, icalendar builds a zone from the file's own rules (pure-Python dateutil, walked
# from 1601 on every lookup) and keeps it for the whole process under that TZID. So the
# first calendar to name a TZID would decide the times of every later visitor's calendar
# with that TZID, a crafted DST rule (MINUTELY, or one that never matches) costs minutes
# of CPU and memory that is never freed, and Outlook calendars ("Eastern Standard Time")
# read about 10x slower. We never build them: Outlook names resolve through icalendar's
# Windows-to-IANA table, other known names through zoneinfo, a zone the calendar defines
# under an unknown name is matched by its rules for this calendar only (_apply_custom_zones),
# and anything else reads as floating time (X-WR-TIMEZONE, else the student's zone).
_icalendar_tzp.cache_timezone_component = lambda _component: None
# A "/vendor/Zone" TZID (Evolution, Lightning) is guessed with a warning whose text differs
# per TZID: each one would stay in the warnings registry forever and go to the server log.
try:
    from icalendar.error import GloballyUniqueTZIDGuessed as _GuessedTZID
    warnings.filterwarnings("ignore", category=_GuessedTZID)
except ImportError:  # older icalendar: no such warning
    pass

# Checked on the raw text, before icalendar reads it. For a TZID that starts with "/",
# icalendar tries every "/" suffix as a zone name, and each failed try imports a package
# as deep as the suffix: a TZID of 150 parts costs ~40 ms per property, minutes per file
# (before the CPU limit below starts). icalendar's own cache keeps every resolved TZID for
# the life of the process. And millions of tiny lines cost seconds and hundreds of MB.
# Real calendars stay far below these numbers ("/freeassociation.sourceforge.net/Tzfile/
# America/Argentina/Buenos_Aires" has 6 slashes and 72 characters; a 2 MB Outlook export
# has ~60,000 lines and a handful of zones).
_UNFOLD = re.compile(r"\r?\n[ \t]")
_TZID_PARAM = re.compile(r';TZID=("[^"]*"|[^;:\r\n]*)', re.IGNORECASE)          # DTSTART;TZID=...:
_TZID_PROP = re.compile(r'^TZID(?:;[^:\r\n]*)?:([^\r\n]*)', re.IGNORECASE | re.MULTILINE)  # TZID:... (VTIMEZONE)
_MAX_TZID_CHARS = 120
_MAX_TZID_SLASHES = 8
_MAX_DISTINCT_TZIDS = 100
_MAX_LINES = 200_000


def _precheck(text: Any) -> None:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if not isinstance(text, str):
        return
    flat = _UNFOLD.sub("", text)
    if flat.count("\n") > _MAX_LINES:
        raise IcsError(_TOO_COMPLEX)
    seen: set[str] = set()
    for m in [*_TZID_PARAM.finditer(flat), *_TZID_PROP.finditer(flat)]:
        tzid = m.group(1).strip().strip('"')
        if len(tzid) > _MAX_TZID_CHARS or tzid.count("/") > _MAX_TZID_SLASHES:
            raise IcsError(_TOO_COMPLEX)
        seen.add(tzid)
        if len(seen) > _MAX_DISTINCT_TZIDS:
            raise IcsError(_TOO_COMPLEX)


# A zone a calendar defines under a name no library knows (Outlook's "Customized Time
# Zone" for invites from other systems, "tzone://Microsoft/Utc", "UTC+11") is matched,
# for this calendar only, to a real zone by its offsets and daylight-saving rules: a
# fixed offset, or the US / EU / Australian / New Zealand rules below. Other rules: the
# student's zone if the offsets match it, else the zone's standard offset.
_DST_ZONES: dict[tuple[int, int, int, int], dict[tuple[int, int], str]] = {
    # (daylight month, nth Sunday, standard month, nth Sunday): {(standard, daylight) minutes: zone}
    (3, 2, 11, 1): {(-300, -240): "America/New_York", (-360, -300): "America/Chicago",
                    (-420, -360): "America/Denver", (-480, -420): "America/Los_Angeles",
                    (-540, -480): "America/Anchorage", (-240, -180): "America/Halifax",
                    (-210, -150): "America/St_Johns"},
    (3, -1, 10, -1): {(0, 60): "Europe/London", (60, 120): "Europe/Paris", (120, 180): "Europe/Helsinki"},
    (10, 1, 4, 1): {(600, 660): "Australia/Sydney", (570, 630): "Australia/Adelaide"},
    (9, -1, 4, 1): {(720, 780): "Pacific/Auckland"},
}
_NTH = re.compile(r"^([+-]?[1-5])?SU$")


def _nth_sunday(rule: Any) -> Optional[tuple[int, int]]:
    """(month, nth) of a yearly 'nth Sunday of month' rule, nth -1 = last; None otherwise."""
    try:
        months = [int(m) for m in (rule.get("BYMONTH") or [])]
        days = [str(d).upper() for d in (rule.get("BYDAY") or [])]
        if len(months) != 1 or len(days) != 1:
            return None
        m = _NTH.match(days[0])
        if not m:
            return None
        if m.group(1):
            return months[0], int(m.group(1))
        setpos = [int(x) for x in (rule.get("BYSETPOS") or [])]
        if len(setpos) == 1:
            return months[0], setpos[0]
        monthdays = sorted(int(x) for x in (rule.get("BYMONTHDAY") or []))
        if len(monthdays) == 7 and monthdays[-1] - monthdays[0] == 6:   # Apple: BYMONTHDAY=8,...,14
            return months[0], -1 if monthdays[0] >= 25 else (monthdays[0] + 6) // 7
    except Exception:
        return None
    return None


def _custom_zone(vtz: Any, local_tz: tzinfo) -> Optional[tzinfo]:
    """A tzinfo for a VTIMEZONE whose TZID is not a known name (see above), or None."""
    latest: dict[str, Any] = {}
    for part in getattr(vtz, "subcomponents", []):
        name = getattr(part, "name", "")
        if name not in ("STANDARD", "DAYLIGHT"):
            continue
        try:
            start = part.get("DTSTART").dt
            offset = part.get("TZOFFSETTO").td
        except Exception:
            continue
        key = start if isinstance(start, datetime) else datetime.min
        if name not in latest or key >= latest[name][0]:
            latest[name] = (key, offset, part.get("RRULE"))
    if not latest:
        return None
    offsets = {round(v[1].total_seconds() / 60) for v in latest.values()}
    if any(abs(o) > 18 * 60 for o in offsets):
        return None
    std = latest.get("STANDARD") or latest.get("DAYLIGHT")
    std_min = round(std[1].total_seconds() / 60)
    if len(offsets) == 1:
        return timezone(timedelta(minutes=std_min))
    dst = latest["DAYLIGHT"]
    dst_min = round(dst[1].total_seconds() / 60)
    rule_key = (_nth_sunday(dst[2]) or (0, 0)) + (_nth_sunday(std[2]) or (0, 0))
    name = _DST_ZONES.get(rule_key, {}).get((std_min, dst_min))
    if name:
        return ZoneInfo(name)
    year = datetime.now().year
    local = {round((local_tz.utcoffset(datetime(year, m, 15)) or timedelta(0)).total_seconds() / 60) for m in (1, 7)}
    if local == {std_min, dst_min}:
        return local_tz
    return timezone(timedelta(minutes=std_min))


_ZONED_PROPS = ("DTSTART", "DTEND", "DUE", "RECURRENCE-ID", "EXDATE", "RDATE")


def _apply_custom_zones(cal: icalendar.Calendar, local_tz: tzinfo) -> None:
    """Give naive times whose TZID names a calendar-defined zone that zone (per parse)."""
    zones: dict[str, tzinfo] = {}
    for vtz in cal.walk("VTIMEZONE"):
        tzid = str(vtz.get("TZID") or "")
        if not tzid or tzid in zones or _icalendar_tzp.timezone(tzid) is not None:
            continue
        zone = _custom_zone(vtz, local_tz)
        if zone is not None:
            zones[tzid] = zone
    if not zones:
        return

    def fix(value: Any, tzid: Optional[str]) -> None:
        zone = zones.get(tzid or "")
        if zone is None:
            return
        dt = getattr(value, "dt", None)
        if isinstance(dt, datetime) and dt.tzinfo is None:
            value.dt = dt.replace(tzinfo=zone)
        elif isinstance(dt, tuple):  # RDATE period: (start, end or duration)
            value.dt = tuple(d.replace(tzinfo=zone) if isinstance(d, datetime) and d.tzinfo is None else d for d in dt)

    for comp in cal.walk("VEVENT"):
        for key in _ZONED_PROPS:
            props = comp.get(key)
            for prop in props if isinstance(props, list) else [props] if props is not None else []:
                tzid = str((getattr(prop, "params", None) or {}).get("TZID") or "") or None
                if hasattr(prop, "dts"):
                    for item in prop.dts:
                        fix(item, tzid or str((getattr(item, "params", None) or {}).get("TZID") or "") or None)
                else:
                    fix(prop, tzid)


# A rule that never matches ("FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30": every February 30th)
# has no occurrence in the window, so the budget above lets it through, but dateutil keeps
# looking for its next date until the year 9999: about 2 seconds of CPU per series, and
# hundreds fit in the demo data anyone can edit. So expansion also gets a CPU-time limit
# (this thread's CPU, so a busy server does not cut off a normal calendar), checked by a
# trace function: dateutil is pure Python, so it runs on every step. The exception it
# raises can leave a dateutil rule's lock held; that is safe only because every object it
# can interrupt belongs to this one parse (zones are zoneinfo, see above, never shared
# dateutil zones). A calendar that hit the limit is remembered by its hash and refused at
# once on the next rerun.
_EXPAND_CPU_SECONDS = 3.0
_TOO_COMPLEX = "That calendar is too complex to read."
_too_complex_digests: dict[str, None] = {}   # insertion-ordered; the oldest go first
_MAX_REMEMBERED = 256


class _ExpansionTimeout(BaseException):
    """Raised by the trace function. BaseException, so a library's `except Exception`
    (recurring_ical_events skips bad series that way) cannot swallow it."""


def _digest(text: Any, cpu_seconds: float) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8", "surrogatepass")
    if not isinstance(text, bytes):
        return ""
    return f"{hashlib.sha256(text).hexdigest()}:{cpu_seconds}"


def _remember_too_complex(digest: str) -> None:
    if not digest:
        return
    _too_complex_digests[digest] = None
    while len(_too_complex_digests) > _MAX_REMEMBERED:
        try:
            _too_complex_digests.pop(next(iter(_too_complex_digests)), None)
        except (StopIteration, RuntimeError):  # another session changed it meanwhile
            break


def _between_with_limit(query: Any, lo: datetime, hi: datetime, seconds: float) -> list:
    deadline = time.thread_time() + seconds
    calls = 0

    def tracer(frame: Any, event: str, arg: Any) -> None:
        nonlocal calls
        calls += 1
        if not calls & 255 and time.thread_time() > deadline:
            raise _ExpansionTimeout
        return None  # no per-line tracing: only calls (and generator resumes) are counted

    previous = sys.gettrace()
    sys.settrace(tracer)
    try:
        return query.between(lo, hi)
    finally:
        sys.settrace(previous)


class IcsError(Exception):
    """Fetching or reading a calendar failed. The message is safe to show to the user:
    it names at most the host, never the path or query of a calendar link."""


# --------------------------------------------------------------------------- fetch


def _host(url: str) -> str:
    """Host name only, for error messages (calendar links are secret-ish)."""
    try:
        return (urlsplit(url).hostname or "unknown host").lower()
    except ValueError:
        return "unknown host"


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _check(url: str) -> str:
    """netguard.check_url, with its (already host-only) message re-raised as IcsError,
    plus checks on what httpx will actually connect to."""
    try:
        checked = netguard.check_url(url)
    except netguard.BlockedURL as e:
        raise IcsError(str(e)) from None
    except Exception:  # e.g. ValueError from urlsplit on "https://host:99999/" or "https://[::1/"
        raise IcsError(_BAD_LINK) from None
    try:
        target = httpx.URL(checked)
        checked_host = (urlsplit(checked).hostname or "").lower().rstrip(".")
        # httpx shows IDN hosts decoded ("bücher") and keeps the punycode in raw_host.
        httpx_hosts = {target.host.lower().rstrip("."), target.raw_host.decode("ascii", "replace").lower().rstrip(".")}
    except Exception:  # httpx.InvalidURL, e.g. a tab inside the host that urlsplit silently drops
        raise IcsError(_BAD_LINK) from None
    # The host netguard resolved must be the host httpx connects to: no parser differences.
    if target.scheme != "https" or checked_host not in httpx_hosts or target.port not in (None, 443) or target.userinfo:
        raise IcsError(_BAD_LINK)
    if _is_ip_literal(target.host):
        raise IcsError("Use a host name, not a raw IP address.")
    return checked


def _size_label(n_bytes: int) -> str:
    return f"{n_bytes / 1_000_000:g} MB"


def _read_capped(resp: httpx.Response, max_bytes: int, deadline: float, host: str) -> bytes:
    """Read the body, refusing more than `max_bytes` (after decompression) or reading
    past `deadline`.

    We read the raw bytes and decompress them ourselves, a bounded amount at a time:
    httpx's own decoder inflates a whole network chunk in one go, and a tiny response
    sent as "Content-Encoding: gzip, gzip" can expand to gigabytes in memory.
    The httpx timeout is per network read, so the deadline also stops a server that
    drips one byte every few seconds."""
    too_large = IcsError(
        f"That calendar is too large (over {_size_label(max_bytes)}). "
        "Try publishing a shorter date range."
    )
    declared = resp.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise too_large
    if resp.is_stream_consumed:
        # The transport already read (and decoded) the body. Real network transports
        # stream; this happens with in-memory transports such as httpx.MockTransport.
        if len(resp.content) > max_bytes:
            raise too_large
        return resp.content

    encodings = [e.strip().lower() for e in resp.headers.get_list("content-encoding", split_commas=True)]
    encodings = [e for e in encodings if e and e != "identity"]
    if len(encodings) > 1 or (encodings and encodings[0] not in _ZLIB_ENCODINGS):
        raise IcsError(f"The calendar server ({host}) sent the file in an encoding we can't read.")
    inflater = zlib.decompressobj(_ZLIB_WBITS) if encodings else None

    body = bytearray()
    try:
        for raw in resp.iter_raw():
            if inflater is None:
                body += raw
            else:
                # Ask for at most one byte more than we accept: reaching it means too large.
                body += inflater.decompress(raw, max_bytes + 1 - len(body))
            if len(body) > max_bytes:
                raise too_large
            if time.monotonic() > deadline:
                raise IcsError(f"Timed out fetching the calendar from {host}.")
        if inflater is not None:
            body += inflater.flush()
    except zlib.error:
        raise IcsError(f"The calendar server ({host}) sent a damaged file.") from None
    if len(body) > max_bytes:
        raise too_large
    return bytes(body)


def fetch_ics(
    url: str,
    *,
    timeout: float = 10.0,
    max_bytes: int = 2_000_000,
    max_redirects: int = 3,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Download a calendar link and return its VCALENDAR text.

    `timeout` applies to each network operation; the whole download (all redirects
    included) must also finish within 3 x `timeout`. Raises IcsError with a message
    that is safe to show (host only)."""
    current = _check(url)  # also turns webcal:// into https://
    deadline = time.monotonic() + 3 * timeout
    headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/calendar, text/plain;q=0.9, */*;q=0.5",
        # Explicit, so installing brotli/zstd later doesn't make servers send encodings
        # that _read_capped refuses.
        "Accept-Encoding": "gzip, deflate",
    }
    redirects = 0

    with httpx.Client(transport=transport, timeout=timeout, follow_redirects=False, headers=headers, trust_env=False) as client:
        while True:
            host = _host(current)
            if time.monotonic() > deadline:
                raise IcsError(f"Timed out fetching the calendar from {host}.")
            try:
                with client.stream("GET", current) as resp:
                    if resp.status_code in _REDIRECT_CODES:
                        location = resp.headers.get("location", "").strip()
                        if not location:
                            raise IcsError(f"The calendar server ({host}) sent a redirect without a target.")
                        redirects += 1
                        if redirects > max_redirects:
                            raise IcsError(f"That calendar link redirected too many times (more than {max_redirects}).")
                        # Relative Locations resolve against the current URL; the target is
                        # checked exactly like the original link (https, public IPs only).
                        current = _check(urljoin(current, location))
                        continue
                    if resp.status_code != 200:
                        hint = ""
                        if resp.status_code in (401, 403, 404, 410):
                            hint = " Check that the calendar is still published and the link is complete."
                        raise IcsError(f"The calendar server ({host}) answered with HTTP {resp.status_code}.{hint}")
                    body = _read_capped(resp, max_bytes, deadline, host)
            except IcsError:
                raise
            except httpx.TimeoutException:
                # `from None`: httpx messages can contain the full URL; keep it out of logs too.
                raise IcsError(f"Timed out fetching the calendar from {host}.") from None
            except Exception:  # httpx.HTTPError, httpx.InvalidURL, ...: same reason for `from None`
                raise IcsError(f"Couldn't fetch the calendar from {host} (network error).") from None
            break

    text = body.decode("utf-8", errors="replace").lstrip("﻿ \t\r\n")
    if text[:15].upper() != "BEGIN:VCALENDAR":
        raise IcsError(_NOT_A_CALENDAR)
    return text


# --------------------------------------------------------------------------- parse


class _TolerantQuery(recurring_ical_events.CalendarQuery):
    """With skip_bad_series=True, also skip a series whose dates overflow Python's range
    (e.g. DTEND in year 9999) or that holds values the library can't use, instead of
    failing the whole calendar."""

    suppressed_errors = [
        *recurring_ical_events.CalendarQuery.suppressed_errors,
        OverflowError,
        ValueError,
        TypeError,
    ]


def _as_utc(dt: datetime) -> datetime:
    """Window bounds: naive datetimes are taken to be UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _calendar_tz(cal: icalendar.Calendar, default_tz: str) -> ZoneInfo:
    """The zone for floating times and all-day dates: X-WR-TIMEZONE if valid, else default_tz.

    An invalid X-WR-TIMEZONE is removed from `cal`, because recurring_ical_events applies
    X-WR-TIMEZONE itself and would crash on an unknown zone."""
    raw = cal.get("X-WR-TIMEZONE")
    if raw is not None:
        try:
            return ZoneInfo(str(raw).strip())
        except Exception:  # ZoneInfoNotFoundError, ValueError (bad key), a list of values...
            del cal["X-WR-TIMEZONE"]
    try:
        return ZoneInfo(default_tz)
    except Exception:
        return _UTC


def _to_utc(prop: Any, local_tz: tzinfo) -> Optional[datetime]:
    """DTSTART/DTEND property -> tz-aware UTC datetime. Floating times and all-day dates
    are read in `local_tz` (all-day = local midnight). None if missing or unreadable."""
    if prop is None:
        return None
    try:
        value = prop.dt
    except Exception:  # icalendar raises on broken values ("DTSTART:notadate")
        return None
    return _value_to_utc(value, local_tz)


def _value_to_utc(value: Any, local_tz: tzinfo) -> Optional[datetime]:
    """date/datetime -> tz-aware UTC (naive = `local_tz`, date = local midnight)."""
    try:
        if isinstance(value, datetime):
            if value.tzinfo is None:
                value = value.replace(tzinfo=local_tz)
            return value.astimezone(timezone.utc)
        if isinstance(value, date):
            return datetime.combine(value, dtime.min, tzinfo=local_tz).astimezone(timezone.utc)
    except (OverflowError, ValueError):  # e.g. 0001-01-01 in a zone ahead of UTC
        return None
    return None


def _one_line(value: Any, limit: int) -> str:
    """Property text on one line (collapsed whitespace), truncated to `limit` chars."""
    if isinstance(value, list):  # the property appeared more than once
        value = value[0] if value else ""
    text = "" if value is None else str(value)
    return " ".join(text.split())[:limit]


def _strip_nested_events(cal: icalendar.Calendar) -> None:
    """Remove VEVENTs that are not direct children of the VCALENDAR.

    They are invalid anyway, and recurring_ical_events walks the whole tree, so a VEVENT
    hidden inside another component would get past the expansion budget below.
    Iterative, because the nesting depth is chosen by whoever wrote the file."""
    stack = list(cal.subcomponents)
    while stack:
        comp = stack.pop()
        if comp.subcomponents:
            comp.subcomponents[:] = [c for c in comp.subcomponents if getattr(c, "name", "") != "VEVENT"]
            stack.extend(comp.subcomponents)


def _series_cost(comp: Any, window_start: datetime, window_end: datetime) -> float:
    """Rough cost, in dateutil steps, of expanding this VEVENT over the window: walking
    the rule from DTSTART to the window's end, plus building every occurrence inside the
    window (_COST_PER_OCCURRENCE steps each). 0 for a one-off event; inf for a series we
    refuse to expand (or a broken DTSTART)."""
    start = _to_utc(comp.get("DTSTART"), _UTC)
    if start is None:
        return math.inf  # no readable start: unusable, and the library would raise on it
    # Explicit extra dates (RDATE) are expanded one by one: count them, with or without a rule.
    rdates = comp.get("RDATE")
    n_rdates = 0
    for rd in (rdates if isinstance(rdates, list) else [rdates] if rdates is not None else []):
        n_rdates += len(getattr(rd, "dts", None) or [rd])
    rules = comp.get("RRULE")
    if rules is None:
        return _COST_PER_OCCURRENCE * n_rdates
    if not isinstance(rules, list):
        rules = [rules]
    cost = _COST_PER_OCCURRENCE * n_rdates
    for rule in rules:
        try:
            freq = str((rule.get("FREQ") or [""])[0]).upper()
            interval = max(int((rule.get("INTERVAL") or [1])[0]), 1)
            # A series that ended (UNTIL) is only walked up to its end.
            rule_until = rule.get("UNTIL")
            last = min(window_end, _value_to_utc(rule_until[0], _UTC) or window_end) if rule_until else window_end
        except Exception:
            return math.inf
        if freq not in _STEPS_PER_YEAR:
            return math.inf  # SECONDLY / MINUTELY / HOURLY: never in a real personal calendar
        if any(rule.get(k) for k in _DAY_LEVEL_RULES):
            per_year: float = 366  # day-level rules make dateutil look at every day
        else:
            per_year = _STEPS_PER_YEAR[freq]
            if freq == "YEARLY":
                per_year *= max(1, len(rule.get("BYMONTH") or []))
        per_step = math.prod(max(1, len(rule.get(k) or [])) for k in ("BYHOUR", "BYMINUTE", "BYSECOND"))
        # Steps per year; each step yields at most one occurrence, so this also bounds
        # the number of occurrences per year.
        rate = per_year * per_step / interval
        walked_years = max((last - start).total_seconds() / _YEAR_SECONDS, 1 / 52)
        window_years = max((last - max(start, window_start)).total_seconds(), 0.0) / _YEAR_SECONDS
        cost += rate * (walked_years + _COST_PER_OCCURRENCE * window_years)
    return cost


def _drop_expensive_series(cal: icalendar.Calendar, window_start: datetime, window_end: datetime) -> None:
    """Remove VEVENTs that are unreadable or too expensive to expand (see the budget above).
    When the total budget runs out, the costliest series go first, so ordinary events stay."""
    costs = {
        id(c): _series_cost(c, window_start, window_end)
        for c in cal.subcomponents
        if getattr(c, "name", "") == "VEVENT"
    }
    keep: set[int] = set()
    total = 0.0
    for key, cost in sorted(costs.items(), key=lambda kv: kv[1]):
        if cost > _MAX_SERIES_COST or total + cost > _MAX_TOTAL_COST:
            break  # sorted ascending: everything after this is at least as expensive
        keep.add(key)
        total += cost
    cal.subcomponents[:] = [c for c in cal.subcomponents if id(c) not in costs or id(c) in keep]


def _to_event(occ: Any, local_tz: ZoneInfo) -> Optional[CalendarEvent]:
    """One expanded occurrence -> CalendarEvent (None if cancelled or unusable)."""
    if _one_line(occ.get("STATUS"), 50).upper() == "CANCELLED":
        return None
    start = _to_utc(occ.get("DTSTART"), local_tz)
    if start is None:
        return None
    end = _to_utc(occ.get("DTEND"), local_tz)
    if end is None and occ.get("DURATION") is not None:
        try:
            end = start + occ.get("DURATION").dt
        except Exception:
            end = None
    if end is not None and end <= start:
        end = None  # zero-length (or inverted) events: treat as a point in time
    title = _one_line(occ.get("SUMMARY"), 200) or "(no title)"
    uid = _one_line(occ.get("UID"), 1000) or title
    digest = hashlib.sha256(f"{uid}|{start.isoformat()}".encode("utf-8")).hexdigest()[:12]
    extra: dict[str, Any] = {}
    if "all_day" in _EVENT_FIELDS:
        try:
            value = occ.get("DTSTART").dt
            extra["all_day"] = isinstance(value, date) and not isinstance(value, datetime)
        except Exception:
            pass
    return CalendarEvent(
        id=f"ics:{digest}",
        title=title,
        start_utc=start,
        end_utc=end,
        location=_one_line(occ.get("LOCATION"), 200),
        source="ics",
        **extra,
    )


def parse_ics(
    text: str,
    start_utc: datetime,
    end_utc: datetime,
    *,
    default_tz: str = "America/New_York",
    max_events: int = 500,
    cpu_seconds: float = _EXPAND_CPU_SECONDS,
) -> list[CalendarEvent]:
    """Events (recurrences expanded) that overlap [start_utc, end_utc), sorted by start,
    at most `max_events`. Raises IcsError("Couldn't read that calendar file.") on
    malformed text. Individual broken events are skipped rather than failing the file.
    Expanding the recurrences may take at most `cpu_seconds` of CPU, else
    IcsError("That calendar is too complex to read.")."""
    if isinstance(text, (str, bytes)) and len(text) > _MAX_TEXT_CHARS:
        raise IcsError(f"That calendar is too large (over {_size_label(_MAX_TEXT_CHARS)}).")
    digest = _digest(text, cpu_seconds)
    if digest and digest in _too_complex_digests:
        raise IcsError(_TOO_COMPLEX)
    _precheck(text)
    try:
        cal = icalendar.Calendar.from_ical(text)
    except Exception:
        raise IcsError(_UNREADABLE) from None
    if getattr(cal, "name", "") != "VCALENDAR":
        raise IcsError(_UNREADABLE)

    start_utc, end_utc = _as_utc(start_utc), _as_utc(end_utc)
    if end_utc <= start_utc or max_events <= 0:
        return []

    if "CALSCALE" in cal and _one_line(cal.get("CALSCALE"), 50).upper() == "GREGORIAN":
        cal["CALSCALE"] = "GREGORIAN"  # the library compares case-sensitively
    local_tz = _calendar_tz(cal, default_tz)
    _strip_nested_events(cal)
    try:
        _apply_custom_zones(cal, local_tz)
    except Exception:  # an odd zone definition must not cost the whole calendar
        pass
    lo, hi = start_utc - _WINDOW_SLACK, end_utc + _WINDOW_SLACK
    _drop_expensive_series(cal, lo, hi)
    try:
        query = recurring_ical_events.of(cal, skip_bad_series=True, calendar_query=_TolerantQuery)
        occurrences = _between_with_limit(query, lo, hi, cpu_seconds)
    except _ExpansionTimeout:
        _remember_too_complex(digest)
        raise IcsError(_TOO_COMPLEX) from None
    except Exception:
        raise IcsError(_UNREADABLE) from None

    events: list[CalendarEvent] = []
    for occ in occurrences:
        ev = _to_event(occ, local_tz)
        if ev is None or ev.start_utc >= end_utc:
            continue
        # Keep events that start in the window, or started earlier and are still going.
        if ev.start_utc < start_utc and (ev.end_utc is None or ev.end_utc <= start_utc):
            continue
        events.append(ev)
    events.sort(key=lambda e: (e.start_utc, e.title, e.id))
    return events[:max_events]


# --------------------------------------------------------------------------- export

# RFC 5545 forbids control characters (other than tab) in text values, and some calendar
# apps treat U+0085 / U+2028 / U+2029 as line breaks. Newlines are kept: icalendar
# escapes them as "\n".
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f  ]")


def _clean(value: Any) -> str:
    """Text for an exported property, with control characters replaced by spaces."""
    text = "" if value is None else str(value)
    return _CONTROL_CHARS.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n"))


def _safe_link(url: Optional[str]) -> Optional[str]:
    """Only plain http(s) links go into the calendar (calendar apps make URL clickable).
    Links with spaces or control characters are dropped: icalendar refuses CR/LF in a URI."""
    if not url:
        return None
    url = str(url).strip()
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:  # e.g. "https://[broken/"
        return None
    if parts.scheme.lower() in ("http", "https") and parts.netloc:
        return url
    return None


def _high_stakes(item: Item) -> bool:
    """Exams, projects, 50+ points, or anything another source disagrees about."""
    from ..claims import has_claim
    from ..summary import is_major
    return is_major(item) or has_claim(item)


def _sequence(stamp: datetime) -> int:
    """Minutes since 2026-01-01 UTC: grows with each download, so the later file wins."""
    return max(0, int((stamp - datetime(2026, 1, 1, tzinfo=timezone.utc)).total_seconds() // 60))


def export_ics(
    items: list[Item],
    *,
    cal_name: str = "Semester deadlines",
    tzname: str = "America/New_York",
    now_utc: datetime | None = None,
) -> str:
    """A VCALENDAR with one VEVENT per open, dated item (done, undated and duplicate-flagged
    items skipped; an id that appears twice is exported once).

    Deadlines are all-day events on the local due day in `tzname` (UTC if `tzname` is not a
    valid zone), the time in the title: "(due 11:59 PM)" (Dec 4, classmate feedback: a 15-minute
    event at 11:59 PM showed as a 12 AM event). Due exactly at midnight: the day before, "(due
    midnight)". Exams with a known time keep a timed event (the student must be there). High-stakes items (exams, projects, 50+ points, or a date another source
    disputes) get a DISPLAY alarm one day before. The description carries the syllabus quote a
    date was read from and any "check this date" note. icalendar does all the escaping; we only
    remove control characters."""
    try:
        tz = ZoneInfo(tzname)
    except Exception:  # unknown or malformed zone name: same fallback as parse_ics
        tz = _UTC
    stamp = _as_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)

    cal = icalendar.Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", "2.0")
    cal.add("calscale", "GREGORIAN")
    cal.add("x-wr-calname", _clean(cal_name).replace("\n", " "))

    seen: set[str] = set()
    for item in items:
        if item.due_utc is None or item.done or item.id in seen:
            continue
        if any(str(f).startswith("duplicate_of:") for f in (item.flags or [])):
            continue  # the item it duplicates is exported instead
        try:
            due = _as_utc(item.due_utc)
            local = due.astimezone(tz)
            day = local.date()
            at_midnight = item.time_known and (local.hour, local.minute) == (0, 0)
            if at_midnight:
                day -= timedelta(days=1)       # due at 12:00 AM = the end of the day before
            day_after = day + timedelta(days=1)
        except (OverflowError, ValueError):  # e.g. year 9999 in a zone ahead of UTC
            continue
        seen.add(item.id)
        only_syllabus = item.source == "syllabus"     # not posted in Canvas: said in the title and first line
        registrar = item.source == "registrar"        # a final pasted from MIT's schedule: its real length and room
        off_week = registrar and bool(_flag(item, "final_note") or _flag(item, "final_check")
                                      or _flag(item, "final_from") or _flag(item, "final_recheck"))   # outside exam week, or not from the schedule: check it
        timed = item.time_known and item.kind == "exam"
        when = ("due midnight" if at_midnight else f"due {local.hour % 12 or 12}:{local.minute:02d} "
                f"{'AM' if local.hour < 12 else 'PM'}") if item.time_known and not timed else "due"
        summary = _clean(f"{item.course_name}: {item.title} "
                         + (f"({when}, syllabus date: may be wrong)" if only_syllabus
                            else f"({when}, check date)" if off_week else f"({when})"))
        link = _safe_link(item.url)

        uid = _clean(item.id).replace("\n", " ")

        ev = icalendar.Event()
        ev.add("uid", f"{uid}@{UID_DOMAIN}")   # the same for an item in every download
        ev.add("dtstamp", stamp)
        # A later download is a newer version of the same event: calendars that match UIDs on
        # import (Google) update it instead of adding a copy (Dec 3).
        ev.add("sequence", _sequence(stamp))
        ev.add("last-modified", stamp)
        if timed:
            ev.add("dtstart", due)
            ev.add("duration", _exam_length(item) if registrar else timedelta(minutes=15))
            room = _flag(item, "room") if registrar else ""
            if room:
                ev.add("location", _clean(room)[:200])   # up to 6 rooms (finals.rooms_ok): never cut inside one
        else:
            ev.add("dtstart", day)  # a date value -> DTSTART;VALUE=DATE (all-day)
            ev.add("dtend", day_after)
        ev.add("summary", summary)

        from ..claims import NOTE, has_claim          # late import: claims imports normalize
        lines = [f"Kind: {_clean(item.kind)}"]
        if has_claim(item):
            lines.insert(0, f"Check this date: {NOTE}.")
        if only_syllabus:
            lines.insert(0, "Only in the syllabus, not posted in Canvas: this date may be wrong. "
                            "Check Canvas or ask the instructor.")
        if registrar:
            announced, check = _flag(item, "final_from"), _flag(item, "final_check")
            head = [f"From a course announcement posted {announced}, not the MIT final exam schedule: check it on "
                    "finalexams.mit.edu." if announced else "From the MIT final exam schedule you pasted (finalexams.mit.edu)."]
            if check:
                head.append(f"Check this date: {check}. Check with the teaching team.")
            if _flag(item, "final_note"):
                head.append("Outside exam week: check this date on finalexams.mit.edu.")
            if _flag(item, "final_recheck"):
                head.append("A later paste could not be read for it: check this date on finalexams.mit.edu.")
            rooms = _flag(item, "room")
            if ", " in rooms:
                head.append(f"Rooms: {rooms} (yours is one of them).")
            lines[0:0] = [_clean(x) for x in head]
        if item.evidence:
            lines.append(_clean(f"From the syllabus (date read by code): {item.evidence}")[:600])
        if item.points is not None:
            lines.append(f"Points: {item.points:g}")
        lines.append(f"Status: {_clean(item.status)}")
        if link:
            lines.append(f"Link: {link}")
        ev.add("description", "\n".join(lines))
        if link:
            ev.add("url", link)

        if _high_stakes(item):            # a reminder for every reading would be noise
            alarm = icalendar.Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("trigger", timedelta(days=-1))
            alarm.add("description", summary)  # DISPLAY alarms require a DESCRIPTION
            ev.add_component(alarm)

        cal.add_component(ev)

    return cal.to_ical().decode("utf-8")


def _flag(item: Item, name: str) -> str:
    for f in item.flags or []:
        if str(f).startswith(name + ":"):
            return str(f)[len(name) + 1:]
    return ""


def _exam_length(item: Item) -> timedelta:
    """A pasted final lasts until its end time (3 hours for the Registrar's periods), else 3 hours."""
    try:
        end = datetime.fromisoformat(_flag(item, "ends"))
        span = end - item.due_utc
        if timedelta(0) < span <= timedelta(hours=6):
            return span
    except (TypeError, ValueError):
        pass
    return timedelta(hours=3)
