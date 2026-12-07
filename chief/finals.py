"""MIT final exams: which of your courses have one in exam week, and the dates and rooms you paste.

Code only: no AI, no network.
- Which courses have a final: the Registrar's public Subject Listing marks a subject whose final is
  held in exam week with "+final". scripts/finals_catalog.py copies those marks into
  chief/data/finals_fall2026.json once a term. A course is matched by the MIT subject numbers in its
  Canvas code or name ("15.401", "6.1200J/18.062J").
- When and where: the schedule (finalexams.mit.edu) needs the student's MIT login (Touchstone), so the
  app never fetches it. The student copies their rows from that page and pastes them; `read_paste`
  finds each of their own subjects in the text and reads the date, time and room next to it. The
  page's layout was not available when this was written, so the reader accepts a table (one row per
  line), cards (one field per line, subject first) and lists grouped under day headings.
- Nothing from the paste is kept except, per course, the subject, start, end and room read by code.
  Rooms are kept only when they match a room pattern (letters, digits, '.', '-' and spaces), so no
  pasted text reaches the page, the calendar file or the AI.

Until a date is pasted, a course with a final shows "Final exam: exam week Mon 12/14 – Fri 12/18,
date TBD" in the week's exam dates (chief/summary.py).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from .models import Course, Item
from .names import _GENERIC_NUMBER, _MIT_NUMBER

MIT_TZ = "America/New_York"
SOURCE = "registrar"                 # Item.source of a final read from the student's paste
ID_PREFIX = "registrar:"
SCHEDULE_URL = "https://finalexams.mit.edu"
MAX_PASTE = 20_000                   # characters read from a paste
MAX_LINES = 600
MAX_FINALS = 12                      # finals kept (one per course)
MAX_ROOM = 24
MARGIN_DAYS = 3                      # dates this close to exam week are read (tagged "check it")
LOOKAHEAD_DAYS = 60                  # the exam week is shown from this many days before it


@dataclass(frozen=True)
class ExamWeek:
    term: str
    first: date                      # Monday
    last: date                       # Friday
    data_file: str

    def label(self) -> str:          # "Mon 12/14 – Fri 12/18"
        return f"{_day(self.first)} – {_day(self.last)}"

    def spoken(self) -> str:         # "December 14 to 18"
        return f"{self.first.strftime('%B')} {self.first.day} to {self.last.day}"


# Registrar, Final Exam Schedule page (public): Fall 2026 finals run Mon Dec 14 – Fri Dec 18, in two
# periods, 9:00–12:00 and 1:30–4:30 (Boston time). Add a term here with its catalog file.
EXAM_WEEKS = (ExamWeek("Fall 2026", date(2026, 12, 14), date(2026, 12, 18), "finals_fall2026.json"),)
PERIODS = ((time(9, 0), time(12, 0)), (time(13, 30), time(16, 30)))
DATA_DIR = Path(__file__).resolve().parent / "data"


def _day(d: date) -> str:
    return f"{d.strftime('%a')} {d.month}/{d.day}"


def exam_week(now: datetime) -> Optional[ExamWeek]:
    """The exam week that is ahead or under way (Boston days), or None outside a known term's window."""
    today = now.astimezone(ZoneInfo(MIT_TZ)).date()
    for w in EXAM_WEEKS:
        if w.first - timedelta(days=LOOKAHEAD_DAYS) <= today <= w.last:
            return w
    return None


@lru_cache(maxsize=4)
def catalog(data_file: str) -> dict[str, frozenset]:
    """{"final", "h1_final", "no_final"} subject sets from a file in chief/data (empty if unreadable)."""
    try:
        raw = json.loads((DATA_DIR / Path(data_file).name).read_text())
        return {k: frozenset(str(s).upper() for s in raw.get(k, []) if isinstance(s, str))
                for k in ("final", "h1_final", "no_final")}
    except (OSError, ValueError, AttributeError):
        return {"final": frozenset(), "h1_final": frozenset(), "no_final": frozenset()}


def subjects(course: Course) -> list[str]:
    """The MIT subject numbers in a course's Canvas code and name, in order: "15.401_FA26" -> ["15.401"],
    "6.1200J/18.062J Mathematics for CS" -> ["6.1200", "18.062"]."""
    out: list[str] = []
    for text in (course.code or "", course.name or ""):
        for m in _MIT_NUMBER.finditer(str(text)[:300].upper()):
            s = _unjoint(m.group(0))
            if s not in out:
                out.append(s)
    return out


def _unjoint(s: str) -> str:
    """"6.1200J" -> "6.1200": a trailing J marks a joint subject; the catalog lists the bare number."""
    return s[:-1] if s.endswith("J") and len(s.split(".", 1)[-1]) > 2 else s


def _generic_code(course: Course) -> str:
    """A non-MIT course code such as "FIN 556" (the demo student's courses), or ""."""
    code = " ".join(str(course.code or "").split())[:20]
    return code if _GENERIC_NUMBER.match(code) else ""


def final_status(course: Course, week: ExamWeek) -> str:
    """"final" (in exam week), "h1" (first-half subject: final in its last week of class), "none" (listed
    without a final), or "unknown" (no MIT subject number, or not in that term's catalog)."""
    cat = catalog(week.data_file)
    subs = subjects(course)
    if any(s in cat["final"] for s in subs):
        return "final"
    if any(s in cat["h1_final"] for s in subs):
        return "h1"
    if any(s in cat["no_final"] for s in subs):
        return "none"
    return "unknown"


# ---------------------------------------------------------------------------
# Reading a pasted schedule
# ---------------------------------------------------------------------------
_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep",
                                            "oct", "nov", "dec"))}
_MON = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
        r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?")
_DATE_PATTERNS = (
    # "Mon, Dec 14, 2026", "Monday, December 14th", "Dec. 14"
    (re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(\d{4})\b)?", re.I), ("m", "d", "y")),
    # "14 December 2026"
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + r"(?:,?\s+(\d{4})\b)?", re.I), ("d", "m", "y")),
    # "2026-12-14"
    (re.compile(r"(?<![\d-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d-])"), ("y", "mn", "d")),
    # "12/14/2026", "12/14/26", "12/14"
    (re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])"), ("mn", "d", "y")),
)
_T = r"(\d{1,2})(?::([0-5]\d))?\s*([ap])?\.?\s?(?:m\b\.?)?"
_TIME_RANGE = re.compile(r"(?<![\d:/.\-])" + _T + r"\s*(?:-|to|until)\s*" + _T + r"(?![\d/])", re.I)
_TIME_ONE = re.compile(r"(?<![\d:/.\-])(\d{1,2})(?:(?::([0-5]\d))\s*([ap])?\.?\s?(?:m\b\.?)?|\s*([ap])\.?\s?m\b\.?)", re.I)
_ROOM_MIT = re.compile(r"(?<![\w\-])((?:[NEW]{1,2}\d{1,2}[A-Z]?|\d{1,2}[A-Z]?)-\d{3}[A-Z]?)(?![\w\-])")
_ROOM_NAMED = re.compile(r"\b(Johnson (?:Athletic Center|Ice Rink|Track)|Rockwell Cage|duPont (?:Gym(?:nasium)?|Athletic Center)"
                         r"|Walker Memorial|Kresge Auditorium)\b", re.I)
_ROOM_LABEL = re.compile(r"\b(?:Room|Rm\.?|Location)\s*[:#]?\s*((?:[A-Za-z0-9][A-Za-z0-9.\-]{0,11})(?: [A-Za-z0-9][A-Za-z0-9.\-]{0,11}){0,2})")
_ROOM_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-]{0,%d}$" % (MAX_ROOM - 1))
_DASHES = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2012": "-", "\u2011": "-", "\u2010": "-", "\u2212": "-",
                         "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\t": " "})


@dataclass
class Final:
    """One final read from the student's paste."""
    course_id: int
    subject: str                     # "15.401" (as found)
    start_utc: datetime
    end_utc: Optional[datetime]
    time_known: bool
    room: str = ""
    note: str = ""                   # "outside exam week: check it"

    def to_row(self) -> list:
        """Compact, for the session and the remembered connection: [course, subject, start, end, time
        known, room, outside exam week] (start and end as Unix seconds, end 0 when unknown)."""
        return [self.course_id, self.subject, int(self.start_utc.timestamp()),
                int(self.end_utc.timestamp()) if self.end_utc else 0, int(self.time_known), self.room,
                int(bool(self.note))]


@dataclass
class Reading:
    finals: list[Final] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)   # "15.414: no exam-week date next to it"
    others: int = 0                                     # other subjects in the paste (not your courses)
    truncated: bool = False


def _dates(text: str, week: ExamWeek) -> list[date]:
    """Dates in `text` within exam week +- MARGIN_DAYS, in order of appearance (a year-less date takes
    exam week's year)."""
    found: list[tuple[int, date]] = []
    taken: list[tuple[int, int]] = []
    for pat, order in _DATE_PATTERNS:
        for m in pat.finditer(text):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            parts = dict(zip(order, m.groups()))
            try:
                month = _MONTHS[parts["m"][:3].lower()] if "m" in parts else int(parts["mn"])
                year = int(parts["y"]) if parts.get("y") else week.first.year
                year += 2000 if year < 100 else 0
                d = date(year, month, int(parts["d"]))
            except (ValueError, KeyError, TypeError):
                continue
            if week.first - timedelta(days=MARGIN_DAYS) <= d <= week.last + timedelta(days=MARGIN_DAYS):
                found.append((m.start(), d))
                taken.append((m.start(), m.end()))
    return [d for _, d in sorted(found)]


def _hour(h: str, mins: Optional[str], ap: Optional[str]) -> Optional[time]:
    hour, minute = int(h), int(mins or 0)
    if ap:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ap.lower() == "p" else 0)
    elif hour <= 6:
        hour += 12                   # "1:30-4:30": no exam starts at 1:30 in the morning
    if not 0 <= hour <= 23:
        return None
    return time(hour, minute)


def _times(text: str) -> tuple[Optional[time], Optional[time]]:
    """(start, end) of the first exam time in `text`. A range needs a colon or am/pm ("9:00-12:00",
    "9am-12pm"), so dates ("12-14") and rooms ("10-250") are never read as times."""
    for m in _TIME_RANGE.finditer(text):
        h1, m1, a1, h2, m2, a2 = m.groups()
        if not (m1 or m2 or a1 or a2):
            continue
        end = _hour(h2, m2, a2)
        start = _hour(h1, m1, a1 or (a2 if a2 and int(h1) <= int(h2) else None))
        if start and end and end <= start and not a1:
            start = _hour(h1, m1, None)
        if start and end and timedelta(0) < _span(start, end) <= timedelta(hours=5) and time(7) <= start <= time(21, 30):
            return start, end
    for m in _TIME_ONE.finditer(text):
        h, mins, ap1, ap2 = m.groups()
        start = _hour(h, mins, ap1 or ap2)
        if start and time(7) <= start <= time(21, 30):
            return start, None
    return None, None


def _span(a: time, b: time) -> timedelta:
    return datetime.combine(date.min, b) - datetime.combine(date.min, a)


def _room(text: str) -> str:
    for pat in (_ROOM_MIT, _ROOM_NAMED, _ROOM_LABEL):
        for m in pat.finditer(text):
            room = " ".join(m.group(1).split()).strip(" .-")
            if pat is _ROOM_LABEL and (not re.search(r"\d", room) or re.search(r"\b(TBA|TBD)\b", room, re.I)):
                continue
            if _ROOM_SAFE.match(room):
                return room
    return ""


def _patterns(courses: dict[int, Course]) -> list[tuple[int, str, re.Pattern]]:
    out = []
    for cid, c in courses.items():
        for s in subjects(c):
            out.append((cid, s, re.compile(r"(?<![\w.])" + re.escape(s) + r"(?=J?(?![0-9A-Za-z]))", re.I)))
        gen = _generic_code(c)
        if gen:
            letters, digits = re.match(r"([A-Z]+)[\s\-]?(\d+[A-Z]?)", gen).groups()
            out.append((cid, gen, re.compile(r"(?<![\w])" + letters + r"[\s\-]?" + digits + r"(?![0-9A-Za-z])")))
    return out


def read_paste(text: str, courses: dict[int, Course], week: ExamWeek, now: Optional[datetime] = None) -> Reading:
    """Read the student's finals from text copied off finalexams.mit.edu (or any list of the same rows).

    Only the student's own courses are kept: a subject number (or, off MIT, the course code) on a line
    starts a row; the date, time and room are read from that line, else from the lines that follow it
    up to the next subject ("cards"), else, when dates come before the subjects ("Monday, December 14"
    headings), from the last heading above it. Dates must fall in exam week (+-3 days). One final per
    course: the first row with a date wins; another date for the same course is reported."""
    res = Reading()
    raw = str(text or "")
    res.truncated = len(raw) > MAX_PASTE
    lines = [" ".join(ln.translate(_DASHES).split()) for ln in raw[:MAX_PASTE].splitlines()]
    lines = [ln for ln in lines if ln][:MAX_LINES]
    pats = _patterns(courses)
    if not lines or not pats:
        return res
    hits: list[list[tuple[int, str]]] = []              # per line: (course id, subject) of the student's courses
    any_subject: list[bool] = []
    other_subjects: set[str] = set()
    for ln in lines:
        mine: list[tuple[int, str]] = []
        spans: list[tuple[int, int]] = []
        for cid, s, p in pats:
            m = p.search(ln)
            if m:
                spans.append(m.span())
                if all(c != cid for c, _ in mine):
                    mine.append((cid, s))
        for m in _MIT_NUMBER.finditer(ln.upper()):
            if not any(a <= m.start() < b for a, b in spans):
                other_subjects.add(m.group(0))
        hits.append(mine)
        any_subject.append(bool(mine) or bool(_MIT_NUMBER.search(ln.upper())))
    res.others = len(other_subjects)
    dates = [_dates(ln, week) for ln in lines]
    first_subject = next((i for i, a in enumerate(any_subject) if a), len(lines))
    first_date = next((i for i, d in enumerate(dates) if d and not any_subject[i]), len(lines))
    headings_first = first_date < first_subject           # "Monday, December 14" above the first row

    def heading(j: int) -> bool:
        """A date line that introduces the next rows (the line after it names a subject)."""
        return bool(dates[j]) and not any_subject[j] and j + 1 < len(lines) and any_subject[j + 1]

    found: dict[int, list[tuple[Optional[date], Optional[time], Optional[time], str, str]]] = {}
    head_date: Optional[date] = None
    head_start = head_end = None
    for i, ln in enumerate(lines):
        if not hits[i]:
            if dates[i] and not any_subject[i]:
                head_date, (head_start, head_end) = dates[i][-1], _times(ln)
            elif not any_subject[i]:
                t = _times(ln)                        # "Morning: 9:00 AM - 12:00 PM" under a day heading
                if t[0]:
                    head_start, head_end = t
            continue
        d = dates[i][0] if dates[i] else None
        start, end = _times(ln)
        room = _room(ln)
        j = i + 1                                     # the lines that follow, up to the next subject
        while j < len(lines) and j <= i + 6 and not any_subject[j] and not heading(j):
            d = d or (dates[j][0] if dates[j] else None)
            if not start:
                start, end = _times(lines[j])
            room = room or _room(lines[j])
            j += 1
        if headings_first and d is None:
            d = head_date
            if not start:
                start, end = head_start, head_end
        for cid, s in hits[i]:
            found.setdefault(cid, []).append((d, start, end, room, s))

    tz = ZoneInfo(MIT_TZ)
    for cid, rows in found.items():
        dated = [r for r in rows if r[0] is not None]
        label = rows[0][4]
        if not dated:
            res.problems.append(f"{label}: no exam-week date next to it")
            continue
        d, start, end, room, s = dated[0]
        other_days = sorted({r[0] for r in dated if r[0] != d})
        if other_days:
            res.problems.append(f"{s}: another date was also found ({', '.join(_day(x) for x in other_days)}); "
                                f"kept {_day(d)}: check it on finalexams.mit.edu")
        if start is not None and end is None:
            end = next((b for a, b in PERIODS if a == start), None)
        start_local = datetime.combine(d, start or PERIODS[0][0], tz)   # no time read: the first period
        end_utc = (datetime.combine(d, end, tz).astimezone(timezone.utc) if start is not None and end is not None
                   else None)
        note = "" if week.first <= d <= week.last else "outside exam week: check it"
        res.finals.append(Final(cid, s, start_local.astimezone(timezone.utc), end_utc, start is not None,
                                room[:MAX_ROOM], note))
    res.finals.sort(key=lambda f: f.start_utc)
    res.finals = res.finals[:MAX_FINALS]
    return res


def from_rows(rows: object, courses: Optional[dict[int, Course]], week: Optional[ExamWeek]) -> list[Final]:
    """Finals kept in the session or the remembered connection, checked again: a malformed row, a date
    off exam week (+-3 days), a room that is not a room, a course not connected, a second row for one
    course: dropped."""
    out: list[Final] = []
    if not isinstance(rows, list) or week is None:
        return out
    seen: set[int] = set()
    for r in rows[:MAX_FINALS]:
        try:
            cid, subject, t, e, known, room, note = r
            if isinstance(cid, bool) or not isinstance(cid, int) or not isinstance(t, int) or not isinstance(e, int):
                continue
            start = datetime.fromtimestamp(t, timezone.utc)
            end = datetime.fromtimestamp(e, timezone.utc) if e else None
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        room, subject = str(room or ""), str(subject or "")[:20]
        if end is not None and not timedelta(0) < end - start <= timedelta(hours=6):
            continue
        day = start.astimezone(ZoneInfo(MIT_TZ)).date()
        if not (week.first - timedelta(days=MARGIN_DAYS) <= day <= week.last + timedelta(days=MARGIN_DAYS)):
            continue
        if (room and not _ROOM_SAFE.match(room)) or cid in seen or (courses is not None and cid not in courses):
            continue
        seen.add(cid)
        out.append(Final(cid, subject, start, end, bool(known), room, "outside exam week: check it" if note else ""))
    return out


def when_text(f: Final) -> str:
    """"Mon 12/14, 9am–12pm" (Boston time), or "Mon 12/14 (time not found)"."""
    tz = ZoneInfo(MIT_TZ)
    s = f.start_utc.astimezone(tz)
    if not f.time_known:
        return f"{_day(s.date())} (time not found)"
    out = f"{_day(s.date())}, {_clock(s)}"
    return out + (f"–{_clock(f.end_utc.astimezone(tz))}" if f.end_utc else "")


def _clock(d: datetime) -> str:
    h = d.hour % 12 or 12
    return f"{h}{'' if d.minute == 0 else f':{d.minute:02d}'}{'am' if d.hour < 12 else 'pm'}"


def item_for(f: Final, course: Course) -> Item:
    """The final as a plan item: an exam with the Registrar's time, ranked and exported like any exam."""
    flags = [f"room:{f.room}"] if f.room else []
    if f.end_utc:
        flags.append(f"ends:{f.end_utc.isoformat()}")
    if f.note:
        flags.append("final_note:" + f.note)
    return Item(
        id=f"{ID_PREFIX}{course.id}", course_id=course.id, course_name=course.name,
        title="Final exam" + (f" ({f.room})" if f.room else ""), kind="exam", source=SOURCE,
        due_utc=f.start_utc,
        time_known=f.time_known, points=None, status="open", url=None,
        description=f"From your MIT final exam schedule (finalexams.mit.edu), as you pasted it: {when_text(f)}"
                    + (f", room {f.room}" if f.room else "") + ".",
        flags=flags)


def is_final_item(it: Item) -> bool:
    return getattr(it, "source", "") == SOURCE


def flag_value(it: Item, name: str) -> str:
    """The value of a "name:value" flag ("room", "ends"), or ""."""
    for f in getattr(it, "flags", None) or []:
        if str(f).startswith(name + ":"):
            return str(f)[len(name) + 1:]
    return ""


def tbd_courses(courses: Iterable[Course], week: Optional[ExamWeek], pasted: Iterable[int]) -> dict[int, tuple[str, str]]:
    """{course id: ("Mon 12/14 – Fri 12/18", "December 14 to 18")} for courses with an exam-week final
    and no pasted date."""
    if week is None:
        return {}
    have = set(pasted)
    return {c.id: (week.label(), week.spoken()) for c in courses
            if c.id not in have and final_status(c, week) == "final"}


def sample_text(courses: dict[int, Course], week: ExamWeek) -> str:
    """A made-up schedule in the shape of a copied table, for the demo student's courses (the first
    course whose syllabus grades a final, plus a subject that is not theirs)."""
    rows = ["Subject\tTitle\tDate\tTime\tLocation"]
    picks = [c for c in courses.values() if _generic_code(c)][:8]
    first = next((c for c in picks if c.code.startswith("FIN 533")), picks[0] if picks else None)
    if first is not None:
        rows.append(f"{first.code}\t{first.name[:40]}\t{week.first.strftime('%a, %b')} {week.first.day}, "
                    f"{week.first.year}\t9:00 AM - 12:00 PM\t10-250")
    wed = week.first + timedelta(days=2)
    rows.append(f"FIN 540\tCorporate Finance\t{wed.strftime('%a, %b')} {wed.day}, {wed.year}\t1:30 PM - 4:30 PM\t26-100")
    return "\n".join(rows)
