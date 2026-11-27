"""Dates and timezones: the part of a deadline tool that most often goes wrong.

Rules:
- Inside the code every datetime is timezone-aware UTC.
- Display always happens in the student's timezone (Canvas profile, default New York).
- "Due 11:59 PM Thursday" in Boston is stored by Canvas as Friday 04:59Z. Anything that
  groups by day (today / this week) must convert to local time first.
- The LLM never produces a date. Syllabus dates are parsed here, by code, from a quote
  the LLM copied, and the quote must exist verbatim in the syllabus.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = "America/New_York"


def get_tz(name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return ZoneInfo(DEFAULT_TZ)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(ts: Optional[str]) -> Optional[datetime]:
    """Parse a Canvas/ISO timestamp to aware UTC. Naive values are taken as UTC."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_local(dt: datetime, tzname: Optional[str]) -> datetime:
    return dt.astimezone(get_tz(tzname))


def fmt_local(dt: Optional[datetime], tzname: Optional[str], time_known: bool = True) -> str:
    """'Thu Dec 3, 11:59 PM' or 'Thu Dec 3 (time TBC)'. No leading zeros (portable)."""
    if dt is None:
        return "no date"
    d = to_local(dt, tzname)
    day = f"{d.strftime('%a')} {d.strftime('%b')} {d.day}"
    if not time_known:
        return f"{day} (time TBC)"
    hour = d.hour % 12 or 12
    return f"{day}, {hour}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"


def local_day(dt: datetime, tzname: Optional[str]) -> date:
    return to_local(dt, tzname).date()


def end_of_local_day(day: date, tzname: Optional[str]) -> datetime:
    """23:59 local on `day`, as UTC (used when a syllabus gives a day but no time)."""
    tz = get_tz(tzname)
    return datetime.combine(day, time(23, 59), tzinfo=tz).astimezone(timezone.utc)


def humanize_delta(due: datetime, now: datetime) -> str:
    """'in 3 days', 'in 5 hours', '2 days ago'."""
    secs = (due - now).total_seconds()
    past = secs < 0
    secs = abs(secs)
    if secs < 3600:
        s = f"{max(1, int(secs // 60))} min"
    elif secs < 48 * 3600:
        s = f"{int(secs // 3600)} hours"
    else:
        s = f"{int(secs // 86400)} days"
    return f"{s} ago" if past else f"in {s}"


# ---------------------------------------------------------------------------
# Deterministic date parsing for syllabus quotes
# ---------------------------------------------------------------------------

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5, "sun": 6, "sunday": 6,
}
_MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_WD = r"(mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\.?"

# "Wednesday, December 9", "Wed Dec 9th", "December 9, 2026", "Dec. 9"
RE_MONTH_DAY = re.compile(rf"(?:\b{_WD},?\s+)?\b{_MON}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", re.I)
# "9 December", "Wednesday 9 December 2026"
RE_DAY_MONTH = re.compile(rf"(?:\b{_WD},?\s+)?\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MON}\b(?:,?\s+(\d{{4}}))?", re.I)
# "12/9", "12/9/2026", "12/09/26" (US order), with optional weekday
RE_NUMERIC = re.compile(rf"(?:\b{_WD},?\s+)?\b(\d{{1,2}})/(\d{{1,2}})(?:/(\d{{2,4}}))?\b", re.I)
# "2026-12-09"
RE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
# times: "11:59 pm", "11:59pm", "2:30 p.m.", "9am", "14:30", "noon", "midnight"
RE_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?(?![a-z])|\b([01]?\d|2[0-3]):([0-5]\d)\b|\b(noon|midday|midnight)\b", re.I)


@dataclass
class ParsedDate:
    due_utc: datetime
    time_known: bool
    local_text: str            # the date text that was matched
    warnings: list[str] = field(default_factory=list)


def _pick_year(month: int, day: int, ref: date) -> Optional[date]:
    """Choose the year that puts month/day closest to the reference date."""
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            cand = date(y, month, day)
        except ValueError:
            continue
        if best is None or abs((cand - ref).days) < abs((best - ref).days):
            best = cand
    return best


RE_TIME_RANGE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:-|–|—|to)\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?(?![a-z])", re.I)


def _parse_time(text: str) -> Optional[time]:
    # "2:30-4:00 pm": the start shares the end's am/pm unless that would put it after the end.
    r = RE_TIME_RANGE.search(text)
    m = RE_TIME.search(text)
    if r and (not m or r.start() <= m.start()):
        h1, m1, h2 = int(r.group(1)), int(r.group(2) or 0), int(r.group(3))
        if 1 <= h1 <= 12 and 1 <= h2 <= 12 and 0 <= m1 <= 59:
            pm = r.group(5).lower() == "p"
            h1_24 = (h1 % 12) + (12 if pm else 0)
            h2_24 = (h2 % 12) + (12 if pm else 0)
            if h1_24 > h2_24:      # "11-1 pm" -> 11 am
                h1_24 -= 12
            return time(h1_24, m1)
    if not m:
        return None
    if m.group(6):
        word = m.group(6).lower()
        return time(12, 0) if word in ("noon", "midday") else time(23, 59)
    if m.group(3):
        h = int(m.group(1))
        mi = int(m.group(2) or 0)
        if not (1 <= h <= 12 and 0 <= mi <= 59):
            return None
        ap = m.group(3).lower()
        h = (h % 12) + (12 if ap == "p" else 0)
        return time(h, mi)
    return time(int(m.group(4)), int(m.group(5)))


def parse_date_in_text(text: str, ref: date, tzname: Optional[str]) -> Optional[ParsedDate]:
    """Find the first calendar date in `text` and return it as a UTC deadline.

    `ref` is "today" for the student; a date without a year gets the year that puts it
    closest to `ref`. If no time is found, the deadline is 23:59 local and time_known is
    False. Returns None if no date is found.
    """
    if not text:
        return None
    text = " ".join(str(text).split())
    found: list[tuple[int, date, Optional[str], str]] = []  # (pos, date, weekday word, matched text)
    spans: list[tuple[int, int]] = []

    # US order first ("December 9"); a "3 December" reading of "Problem Set 3 December 9"
    # overlaps it and is dropped below.
    for m in RE_MONTH_DAY.finditer(text):
        wd, mon, day, year = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        month = MONTHS.get(mon.lower().rstrip("."))
        if not month:
            continue
        d = _safe_date(int(year), month, day) if year else _pick_year(month, day, ref)
        if d:
            found.append((m.start(), d, wd, m.group(0)))
            spans.append((m.start(2), m.end()))
    for m in RE_DAY_MONTH.finditer(text):
        if any(m.start(3) < e and s < m.end(3) for s, e in spans):
            continue
        wd, day, mon, year = m.group(1), int(m.group(2)), m.group(3), m.group(4)
        month = MONTHS.get(mon.lower().rstrip("."))
        if not month:
            continue
        d = _safe_date(int(year), month, day) if year else _pick_year(month, day, ref)
        if d:
            found.append((m.start(), d, wd, m.group(0)))
    for m in RE_ISO.finditer(text):
        d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if d:
            found.append((m.start(), d, None, m.group(0)))
    # Numeric dates ("12/9") are ambiguous with fractions ("3/4 of the grade"): only used
    # when nothing better was found.
    for m in ([] if found else RE_NUMERIC.finditer(text)):
        wd, mo, dy, yr = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        if not (1 <= mo <= 12 and 1 <= dy <= 31):
            continue
        if yr:
            y = int(yr) + (2000 if len(yr) == 2 else 0)
            d = _safe_date(y, mo, dy)
        else:
            d = _pick_year(mo, dy, ref)
        if d:
            found.append((m.start(), d, wd, m.group(0)))

    if not found:
        return None
    found.sort(key=lambda f: f[0])
    pos, d, wd, matched = found[0]
    warnings = []
    distinct = {f[1] for f in found}
    if len(distinct) > 1:
        warnings.append("several dates in the quote; used the first one")
    if wd:
        wd_num = WEEKDAYS.get(wd.lower().rstrip("."))
        if wd_num is not None and wd_num != d.weekday():
            warnings.append(f"the quote says {wd} but {d.isoformat()} is a {d.strftime('%A')}")
    # Look for a time in the rest of the quote, after the date.
    t = _parse_time(text[pos + len(matched):]) or _parse_time(text[:pos])
    tz = get_tz(tzname)
    if t is None:
        return ParsedDate(end_of_local_day(d, tzname), False, matched, warnings)
    local = datetime.combine(d, t, tzinfo=tz)
    return ParsedDate(local.astimezone(timezone.utc), True, matched, warnings)


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None
