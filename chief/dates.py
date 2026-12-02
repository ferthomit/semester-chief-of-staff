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
    try:
        dt = dt.astimezone(timezone.utc)
    except (OverflowError, ValueError):
        return None
    if not 1970 <= dt.year <= 2200:  # garbage (year 1 or 9999 overflows date math later): no date
        return None
    return dt


def to_local(dt: datetime, tzname: Optional[str]) -> datetime:
    return dt.astimezone(get_tz(tzname))


YEAR_AFTER_DAYS = 180   # a date further than this from now shows its year


def far_off(dt: datetime, now: Optional[datetime] = None) -> bool:
    """True when `dt` is more than about 6 months from `now` (default: the current time), so a
    typo'd year ('due 2027-12-04') does not read like this week's Friday."""
    return abs(dt - (now or utcnow())) > timedelta(days=YEAR_AFTER_DAYS)


def fmt_local(dt: Optional[datetime], tzname: Optional[str], time_known: bool = True,
              now: Optional[datetime] = None) -> str:
    """'Thu Dec 3, 11:59 PM' or 'Thu Dec 3 (time TBC)'; 'Fri Dec 3, 2027, 11:59 PM' when the date
    is more than about 6 months from `now`. No leading zeros (portable)."""
    if dt is None:
        return "no date"
    d = to_local(dt, tzname)
    day = f"{d.strftime('%a')} {d.strftime('%b')} {d.day}" + (f", {d.year}" if far_off(dt, now) else "")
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
# Times. The first alternative catches "noon"/"midnight" (with an optional "12" / "12:00"
# in front, so "12:00 midnight" is midnight, not noon); then "11:59 pm", "2:30 p.m.", "9am";
# then a bare "h:mm" (24-hour style, "14:30"); a bare h:mm with an hour of 1-12 is ambiguous.
RE_TIME = re.compile(
    r"(?:\b12(?::00)?\s*)?\b(noon|midday|midnight)\b"
    r"|\b(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?(?![a-z])"
    r"|\b([01]?\d|2[0-3]):([0-5]\d)\b(?!\s*[ap]\.?\s*m\b)",
    re.I,
)
RE_TIME_RANGE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:-|–|—|to)\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?(?![a-z])", re.I)
# "Dec 14-18", "December 14 – 18, 2026" (the end day right after a month-day match)
RE_DAY_RANGE_TAIL = re.compile(r"\s*(?:-|–|—|to|through|thru)\s*(\d{1,2})(?:st|nd|rd|th)?\b(?!\s*(?::\d|[ap]\.?\s*m\b|%))(?:,?\s+(\d{4})\b)?", re.I)
# Between two full dates: "Dec 1 – Dec 4", "Mon Dec 14 to Fri Dec 18"
RE_RANGE_JOIN = re.compile(r"^\s*(?:-|–|—|to|through|thru|until)\s*$", re.I)
RE_DEADLINE_WORD = re.compile(r"\b(?:due|deadline|submit(?:ted|ssion)?|turn(?:ed)?\s+in|hand(?:ed)?\s+in)\b", re.I)
RE_CLAUSE_SPLIT = re.compile(r"[;|]|,(?!\s*\d{4}\b)")
# A time-zone token right after the time ("11:59pm ET", "5 PM (Eastern)").
RE_ZONE = re.compile(
    r"^\s*\(?\s*(?:(ET|EST|EDT|CT|CST|CDT|MT|MST|MDT|PT|PST|PDT|GMT|UTC)\b|(?i:(eastern|central|mountain|pacific))\b)"
)
ZONE_TOKENS = {
    "et": "America/New_York", "est": "America/New_York", "edt": "America/New_York", "eastern": "America/New_York",
    "ct": "America/Chicago", "cst": "America/Chicago", "cdt": "America/Chicago", "central": "America/Chicago",
    "mt": "America/Denver", "mst": "America/Denver", "mdt": "America/Denver", "mountain": "America/Denver",
    "pt": "America/Los_Angeles", "pst": "America/Los_Angeles", "pdt": "America/Los_Angeles", "pacific": "America/Los_Angeles",
    "gmt": "UTC", "utc": "UTC",
}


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


@dataclass
class _TimeHit:
    t: Optional[time]          # None: a time was written but is ambiguous (no am/pm)
    end: int                   # where the time text ends (to look for a zone token after it)
    text: str
    warning: Optional[str] = None


def _find_time(text: str) -> Optional[_TimeHit]:
    """The first time written in `text`, or None if there is none."""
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
            return _TimeHit(time(h1_24, m1), r.end(), r.group(0))
    if not m:
        return None
    if m.group(1):
        word = m.group(1).lower()
        # "midnight" on a due date means the end of that day.
        return _TimeHit(time(12, 0) if word in ("noon", "midday") else time(23, 59), m.end(), m.group(0))
    if m.group(4):
        h = int(m.group(2))
        mi = int(m.group(3) or 0)
        if not (1 <= h <= 12 and 0 <= mi <= 59):
            return None
        h = (h % 12) + (12 if m.group(4).lower() == "p" else 0)
        return _TimeHit(time(h, mi), m.end(), m.group(0))
    h, mi = int(m.group(5)), int(m.group(6))
    if h >= 13 or h == 0:
        return _TimeHit(time(h, mi), m.end(), m.group(0))
    # "7:30", "11:59", "1:30": morning or evening? Do not guess.
    return _TimeHit(None, m.end(), m.group(0),
                    f"time '{m.group(0)}' has no am/pm; treated as time not given (check the syllabus)")


def _zone_after(text: str) -> tuple[Optional[str], str]:
    """(IANA zone, token as written) for a zone token at the start of `text`."""
    z = RE_ZONE.match(text)
    if not z:
        return None, ""
    token = z.group(1) or z.group(2) or ""
    return ZONE_TOKENS.get(token.lower()), token


def parse_date_in_text(text: str, ref: date, tzname: Optional[str], title: str = "") -> Optional[ParsedDate]:
    """Find the deadline date in `text` and return it as a UTC instant.

    - The first date in the quote is used, unless several dates are given and the clause
      of a later one says "due" / "submit" / "deadline" ("released Dec 1, due Dec 8": Dec 8);
      if several clauses say so, the one that names `title` wins. A warning says which.
    - A range ("Dec 14-18", "Dec 1 – Dec 4") gives its LATER date (the deadline is the end
      of the window), with a warning.
    - A date without a year gets the year that puts it closest to `ref` ("today").
    - The time is looked for only between this date and the next date in the quote (a
      time is never borrowed from another date), or before the date if it is the first.
    - "11:59pm ET": a zone written after the time is used instead of `tzname` (warning
      if it differs). A bare "7:30" (no am/pm, hour 1-12) is not guessed: time unknown.
    - No time: 23:59 local that day, time_known False. Returns None if no date is found.
    """
    if not text:
        return None
    text = " ".join(str(text).split())
    # (start, end, date, weekday word, matched text, range-end date or None)
    found: list[list] = []
    spans: list[tuple[int, int]] = []

    def add(m: re.Match, d: date, wd: Optional[str], year_given: bool, month: Optional[int]) -> None:
        end, text_end, d_end = m.end(), m.group(0), None
        if month is not None:
            tail = RE_DAY_RANGE_TAIL.match(text, m.end())
            if tail:
                y = int(tail.group(2)) if tail.group(2) else d.year
                cand = _safe_date(y, month, int(tail.group(1)))
                if cand and cand > d and (cand - d).days <= 31:
                    d_end, end = cand, tail.end()
                    if tail.group(2) and not year_given:
                        d = _safe_date(y, d.month, d.day) or d
                    text_end = text[m.start():end]
        found.append([m.start(), end, d, wd, text_end, d_end])

    # US order first ("December 9"); a "3 December" reading of "Problem Set 3 December 9"
    # overlaps it and is dropped below.
    for m in RE_MONTH_DAY.finditer(text):
        wd, mon, day, year = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        month = MONTHS.get(mon.lower().rstrip("."))
        if not month:
            continue
        d = _safe_date(int(year), month, day) if year else _pick_year(month, day, ref)
        if d:
            add(m, d, wd, bool(year), None if year else month)
            spans.append((m.start(2), found[-1][1]))
    for m in RE_DAY_MONTH.finditer(text):
        if any(m.start(2) < e and s < m.end(3) for s, e in spans):
            continue
        wd, day, mon, year = m.group(1), int(m.group(2)), m.group(3), m.group(4)
        month = MONTHS.get(mon.lower().rstrip("."))
        if not month:
            continue
        d = _safe_date(int(year), month, day) if year else _pick_year(month, day, ref)
        if d:
            found.append([m.start(), m.end(), d, wd, m.group(0), None])
            spans.append((m.start(), m.end()))
    for m in RE_ISO.finditer(text):
        d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if d:
            found.append([m.start(), m.end(), d, None, m.group(0), None])
            spans.append((m.start(), m.end()))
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
            found.append([m.start(), m.end(), d, wd, m.group(0), None])

    if not found:
        return None
    found.sort(key=lambda f: f[0])
    warnings: list[str] = []

    def joins(i: int) -> bool:   # found[i] and found[i + 1] form a range "Dec 1 – Dec 4"
        return (i + 1 < len(found) and found[i][5] is None and found[i + 1][2] > found[i][2]
                and bool(RE_RANGE_JOIN.match(text[found[i][1]:found[i + 1][0]])))

    # Which date: the first one (or first range), unless a later clause says "due".
    bounds = [0] + [m.end() for m in RE_CLAUSE_SPLIT.finditer(text)] + [len(text) + 1]

    def clause_start(pos: int) -> int:
        return max(b for b in bounds if b <= pos)

    starts = [i for i in range(len(found)) if not (i > 0 and joins(i - 1))]
    i0, picked_by = starts[0], ""
    if len({found[i][2] for i in starts}) > 1:

        def clause(i: int) -> str:   # from the clause start before the date to the first split after it
            return text[clause_start(found[i][0]):min(b for b in bounds if b > found[i][1])]
        due = [i for i in starts if RE_DEADLINE_WORD.search(clause(i))]
        words = {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2 or w.isdigit()}
        overlap = {i: len(words & set(re.findall(r"[a-z0-9]+", clause(i).lower()))) for i in due}
        best = max(overlap.values(), default=0)
        named = [i for i in due if best and overlap[i] == best]
        pick = (named or due or [starts[0]])[0]
        if pick != starts[0]:
            i0, picked_by = pick, "the one marked due"

    first = found[i0]
    start_pos, end_pos, d, matched = first[0], first[1], first[2], first[4]
    nxt = i0 + 1
    if first[5] is not None:
        warnings.append(f"the quote gives a date range ({matched}); used the end date {first[5].strftime('%a %b')} {first[5].day}")
        d = first[5]
    elif joins(i0):
        second = found[i0 + 1]
        matched = text[first[0]:second[1]]
        warnings.append(f"the quote gives a date range ({matched}); used the end date {second[2].strftime('%a %b')} {second[2].day}")
        d, end_pos, nxt = second[2], second[1], i0 + 2
        _check_weekday(second, warnings)
    _check_weekday(first, warnings)
    if len({f[2] for f in found} - {d, first[2]}) > 0:
        warnings.append(f"several dates in the quote; used {matched} ({picked_by})" if picked_by
                        else "several dates in the quote; used the first one")

    # Time: only between this date and the next one (or between the previous date and
    # this one): a time is never borrowed from another date.
    seg_end = found[nxt][0] if nxt < len(found) else len(text)
    seg = text[end_pos:seg_end]
    hit = _find_time(seg)
    zone_text = seg[hit.end:] if hit else ""
    if hit is None:   # the first date: anything before it; a later one: its own clause only
        before = text[:start_pos] if i0 == 0 else text[max(found[i0 - 1][1], clause_start(start_pos)):start_pos]
        hit = _find_time(before)
        zone_text = before[hit.end:] if hit else ""
    zone, zone_token = _zone_after(zone_text) if hit else (None, "")
    use_tz = zone or tzname
    if hit and hit.warning:
        warnings.append(hit.warning)
    if hit is None or hit.t is None:
        return ParsedDate(end_of_local_day(d, use_tz), False, matched, warnings)
    due = datetime.combine(d, hit.t, tzinfo=get_tz(use_tz)).astimezone(timezone.utc)
    if zone:
        as_student = datetime.combine(d, hit.t, tzinfo=get_tz(tzname)).astimezone(timezone.utc)
        if as_student != due:
            warnings.append(f"the quote gives the time in {zone_token} ({zone}); converted to {tzname or DEFAULT_TZ}")
    return ParsedDate(due, True, matched, warnings)


def _check_weekday(f: list, warnings: list[str]) -> None:
    """'Friday, December 10' when Dec 10 is a Thursday: report it (the weekday belongs to
    the first date written, even for a range)."""
    wd, d = f[3], f[2]
    if not wd:
        return
    wd_num = WEEKDAYS.get(wd.lower().rstrip("."))
    if wd_num is not None and wd_num != d.weekday():
        warnings.append(f"the quote says {wd} but {d.isoformat()} is a {d.strftime('%A')}")


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None
