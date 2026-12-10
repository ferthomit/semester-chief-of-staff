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

from .dates import end_of_local_day
from .models import Course, Item
from .names import _GENERIC_NUMBER, _MIT_NUMBER, _NUM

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
    # (never "Dec 14:00" or "Dec 12 PM": that number is an hour)
    (re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?![:.]\d)(?!\s*[ap]\.?\s?m\b)(?:,?\s+(\d{4})\b)?", re.I),
     ("m", "d", "y")),
    # "14 December 2026", "Wed 16 Dec"
    (re.compile(r"(?<![:.])\b(\d{1,2})(?:st|nd|rd|th)?\s+" + _MON + r"(?:,?\s+(\d{4})\b)?", re.I), ("d", "m", "y")),
    # "2026-12-14"
    (re.compile(r"(?<![\d-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\d-])"), ("y", "mn", "d")),
    # "12/14/2026", "12/14/26", "12/14"
    (re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])"), ("mn", "d", "y")),
    # "12-14-2026"
    (re.compile(r"(?<![\d-])(\d{1,2})-(\d{1,2})-(\d{4})(?![\d-])"), ("mn", "d", "y")),
)
MAX_DATES_PER_LINE = 40              # a line with more dates than this is not a schedule row
_T = r"(\d{1,2})(?:[:.]([0-5]\d)(?!\d))?\s*([ap])?\.?\s?(?:m\b\.?)?"     # "9:00", "1.30", "9am", "4:30 p.m."
_TIME_RANGE = re.compile(r"(?<![\d:/.\-])" + _T + r"\s*(?:-|to|until)\s*" + _T + r"(?![\d/])", re.I)
_TIME_ONE = re.compile(r"(?<![\d:/.\-])(\d{1,2})(?:(?::([0-5]\d)(?!\d))\s*([ap])?\.?\s?(?:m\b\.?)?|(?:\.([0-5]\d)(?!\d))?\s*([ap])\.?\s?m\b\.?)",
                       re.I)
# A subject number ("15.401", "6.1200J"), never a time written with a dot ("9.00-12.00", "1.30 PM").
_SUBJ = re.compile(r"(?<![\w.\-])(?!\d{1,2}\.[0-5]\d\s*(?:-|to\b|until\b|[AP]\.?\s?M\b))" + _NUM + r"(?=J?(?![0-9A-Za-z]))",
                   re.I)
_ROOM_MIT = re.compile(r"(?<![\w\-])((?:[NEW]{1,2}\d{1,2}[A-Z]?|\d{1,2}[A-Z]?)-\d{3}[A-Z]?)(?![\w\-])")
_ROOM_NAMED = re.compile(r"\b(Johnson (?:Athletic Center|Ice Rink|Track)|Rockwell Cage|duPont (?:Gym(?:nasium)?|Athletic Center)"
                         r"|Walker Memorial|Kresge Auditorium)\b", re.I)
_ROOM_LABEL = re.compile(r"\b(?:Room|Rm\.?|Location)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9.\-]{0,15})")
_ROOM_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-]{0,%d}$" % (MAX_ROOM - 1))
_DASHES = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2012": "-", "\u2011": "-", "\u2010": "-", "\u2212": "-",
                         "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\t": " | "})   # a tab ends a table cell
_NOON = re.compile(r"\b(?:12\s*)?noon\b", re.I)
_TBA = re.compile(r"\b(?:TBA|TBD|to be (?:announced|determined|confirmed|arranged)|not (?:yet )?scheduled|arranged|by arrangement"
                  r"|arr\.|n/a|no (?:final|exam))(?!\w)|(?:^|\|)\s*-\s*(?=\||$)", re.I)    # a "-" table cell too
# Page text, not a schedule field: a lead-in ("Questions?", "Office hours:"), a sentence, a long line.
_PROSE_LEAD = re.compile(r"^\W*(?:questions?\b|contact\b|office hours|notes?\b|please\b|for (?:more )?information"
                         r"|if you\b|all (?:final )?exams\b|(?:final )?exams? (?:are|will|must)\b|conflicts?\b"
                         r"|conflict exams?\b|copyright|\u00a9|page \d|registrar|see\b|visit\b|click\b)", re.I)
_PROSE_ANY = re.compile(r"\b(?:updated|as of|printed|generated|retrieved|avenue|ave\.|street|cambridge,? ma\b|ma 0\d{4}"
                        r"|massachusetts institute|office of|services center|walk-?in)\b", re.I)    # and addresses
_PERIOD_LABEL = re.compile(r"\b(?:morning|afternoon|evening|night)\b|\b[ap]\.?m\.?\s+(?:session|exams?|block)\b", re.I)
_SPLIT = re.compile(r"\(\s*[A-Z]\s*-\s*[A-Z]\s*\)|\b[A-Z]\s*-\s*[A-Z]\s*:|last names?|surnames?", re.I)
# "December 14-18", "Dec 14 through 18": a range of days, not one date ("Dec 15 - 7:00 PM" is a date and a time).
_RANGE_AFTER = re.compile(r"\s*(?:-|through|thru|until|to)\s*\d{1,2}(?![\d:])(?!\s*[ap]\.?\s?m\b)", re.I)
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_WEEKDAY_BEFORE = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*$", re.I)
_NOTE_BEFORE = re.compile(r"\b(?:posted|updated|revised|as of|since|announced|published|due|deadline|by|before|after)"
                          r"\s*(?:on\s*)?[:\-]?\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?$", re.I)
_TBA_WORDS = r"(?:TBA|TBD|to be (?:announced|determined|confirmed))\b"
_TBA_ROOM = re.compile(r"\b(?:room|location|place|where|building|rm)\.?\s*[:#]?\s*" + _TBA_WORDS, re.I)
_TBA_TIME = re.compile(r"\b(?:time|start|period)\s*[:#]?\s*" + _TBA_WORDS, re.I)
_TBA_DATE = re.compile(r"\b(?:date|day)\s*[:#]?\s*" + _TBA_WORDS, re.I)
_BETWEEN_DATES = re.compile(r"^\s*(?:-|to|through|thru|until)\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?$", re.I)
_DATE_HEADER = re.compile(r"(?:^|\| )(?:exam )?date(?:\s*/\s*time)?\s*(?:\||$)", re.I)
_ROOM_WORD = re.compile(r"\b(?:room|location|place|where|building)\b", re.I)
_TIME_WORD = re.compile(r"\b(?:time|period|when|start)\b", re.I)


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

    def day(self) -> date:
        """The exam's day (Boston)."""
        return self.start_utc.astimezone(ZoneInfo(MIT_TZ)).date()

    def cutoff(self, tzname: Optional[str] = None) -> datetime:
        """When the final counts as started: its start, or, when its time was not read, the end of its
        day in the student's time zone (the plan keeps it all that day, as a syllabus date without a time)."""
        return self.start_utc if self.time_known else end_of_local_day(self.day(), tzname or MIT_TZ)

    def started(self, now: datetime, tzname: Optional[str] = None) -> bool:
        return self.cutoff(tzname) <= now


@dataclass
class Reading:
    finals: list[Final] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)   # "15.414: no exam-week date next to it"
    others: int = 0                                     # other subjects in the paste (not your courses)
    truncated: bool = False


def _date_hits(text: str, week: ExamWeek) -> list[tuple[int, int, date, bool, bool, str]]:
    """(start, end, date, an exam date within exam week +- MARGIN_DAYS, starts a range of days, weekday
    that does not match) for every date in `text`, in order of appearance (a year-less date takes exam
    week's year). A date after "posted", "updated", "due" ... is a note, never the exam's; "Mon Dec 15"
    when Dec 15 is a Tuesday (last year's schedule?) is not taken either."""
    found: list[tuple[int, int, date, bool, bool, str]] = []
    for pat, order in _DATE_PATTERNS:
        for m in pat.finditer(text):
            if len(found) >= MAX_DATES_PER_LINE:
                break
            if any(a < m.end() and m.start() < b for a, b, *_ in found):
                continue
            parts = dict(zip(order, m.groups()))
            try:
                month = _MONTHS[parts["m"][:3].lower()] if "m" in parts else int(parts["mn"])
                year = int(parts["y"]) if parts.get("y") else week.first.year
                year += 2000 if year < 100 else 0
                d = date(year, month, int(parts["d"]))
            except (ValueError, KeyError, TypeError):
                continue
            before = text[max(0, m.start() - 40):m.start()]
            wd = _WEEKDAY_BEFORE.search(before)
            bad = (f"{wd.group(1).title()} {d.month}/{d.day}"
                   if wd and _WEEKDAYS.index(wd.group(1).lower()) != d.weekday() else "")
            inside = (week.first - timedelta(days=MARGIN_DAYS) <= d <= week.last + timedelta(days=MARGIN_DAYS)
                      and not bad and not _NOTE_BEFORE.search(before))
            found.append((m.start(), m.end(), d, inside, bool(_RANGE_AFTER.match(text, m.end())), bad))
    return sorted(found)


def _dates(text: str, week: ExamWeek) -> list[date]:
    """Single dates in `text` within exam week +- MARGIN_DAYS, in order of appearance."""
    return [d for _, _, d, inside, rng, _bad in _date_hits(text, week) if inside and not rng]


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
    """(start, end) of the first exam time in `text` (dates already blanked out). A range needs a colon
    or am/pm ("9:00-12:00", "9am-12pm"), so dates ("12-14") and rooms ("10-250") are never read as times."""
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
        if start and end:
            return None, None            # "9:00 AM - 5:00 PM" (office hours): not an exam, and not its start
    for m in _TIME_ONE.finditer(text):
        h, mins, ap1, dot, ap2 = m.groups()
        start = _hour(h, mins or dot, ap1 or ap2)
        if start and time(7) <= start <= time(21, 30):
            return start, None
    return None, None


def _span(a: time, b: time) -> timedelta:
    return datetime.combine(date.min, b) - datetime.combine(date.min, a)


def _rooms(text: str) -> list[str]:
    """The distinct rooms named in `text`, in order ("10-250 (A-L), 26-100 (M-Z)" gives two)."""
    out: list[str] = []
    for pat in (_ROOM_MIT, _ROOM_NAMED, _ROOM_LABEL):
        for m in pat.finditer(text):
            room = " ".join(m.group(1).split()).strip(" .-")
            if pat is _ROOM_LABEL and (not re.search(r"\d", room) or _TBA.search(room)):
                continue
            if pat is _ROOM_NAMED and out and text[:m.start()].rstrip().endswith("("):
                continue                 # "50-340 (Walker Memorial)": one room
            if _ROOM_SAFE.match(room) and room.upper() not in (r.upper() for r in out):
                out.append(room)
    return out


def _room(text: str) -> str:
    rooms = _rooms(text)
    return rooms[0] if len(rooms) == 1 else ""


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


@dataclass
class _Line:
    text: str
    mine: list                       # (course id, subject) of the student's courses on the line
    subject: bool                    # a row: names a subject (the student's or not)
    dates: list                      # single exam dates within exam week (+-3 days)
    n_dates: int                     # every date on the line, in the window or not, ranges included
    ranged: bool
    start: Optional[time]
    end: Optional[time]
    rooms: list
    tba: bool                        # "TBA" that is not only the room's or the time's
    tba_room: bool                   # "Room TBA"
    tba_time: bool                   # "Time: TBA"
    tba_date: bool                   # "Date: TBA"
    bad_day: str                     # "Mon 12/15" when Dec 15 is not a Monday
    prose: bool                      # page text: never a heading or a field (a range of days counts as page text)
    table: bool                      # copied table cells (tabs): an empty cell stays empty
    period: bool                     # "Morning exams", "Afternoon: 1:30 PM - 4:30 PM"

    @property
    def fields(self) -> bool:
        return bool(self.n_dates or self.start or self.rooms or self.tba or self.tba_room or self.tba_time)

    def heading(self) -> bool:
        """A day heading ("Monday, December 14"), or the details of a record ("Tue, Dec 15, 9:00 AM -
        12:00 PM, E51-345") that sit above or below their subject."""
        return (not self.subject and not self.prose and not self.tba and self.n_dates == 1
                and len(self.dates) == 1 and not self.ranged)

    def bare(self) -> bool:
        """A date with no room: a day heading, or a card's date line."""
        return self.heading() and not self.rooms

    def tba_only(self) -> bool:
        return (self.tba or self.tba_room or self.tba_time) and not self.n_dates and not self.start and not self.rooms


def _split_cards(ln: str, pats: list) -> list[str]:
    """Cards side by side copy as one line, the end of a card and the start of the next joined by a tab
    ("E51-345 | 15.414"): split before a cell that starts with a subject. A table row (3+ cells) stays."""
    if ln.count(" | ") >= 2 or " | " not in ln:
        return [ln]
    cells = ln.split(" | ")
    out = [cells[0]]
    for cell in cells[1:]:
        c = cell.strip()
        starts = bool(_SUBJ.match(c.upper())) or any(p.match(c) for _, _, p in pats)
        if starts and out[-1].strip():
            out.append(cell)
        else:
            out[-1] += " | " + cell
    return out


def _line(ln: str, pats: list, week: ExamWeek, other_subjects: set) -> _Line:
    mine: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for cid, s, p in pats:
        m = p.search(ln)
        if m:
            spans.append(m.span())
            if all(c != cid for c, _ in mine):
                mine.append((cid, s))
    numbers = list(_SUBJ.finditer(ln.upper()))
    for m in numbers:
        if not any(a <= m.start() < b for a, b in spans):
            other_subjects.add(m.group(0))
    hits = _date_hits(ln, week)
    blank = ln
    # Dates and subject numbers are blanked before times and rooms are read ("Tue, Dec 15 - 7:00 PM":
    # the day is not an hour; "18.06" is not 6:06pm), then spaces are collapsed (no slow regex runs).
    for a, b in [(h[0], h[1]) for h in hits] + spans + [m.span() for m in numbers]:
        blank = blank[:a] + " " * (b - a) + blank[b:]
    blank = " ".join(blank.split())
    start, end = _times(blank)
    tba_room, tba_time, tba_date = bool(_TBA_ROOM.search(ln)), bool(_TBA_TIME.search(ln)), bool(_TBA_DATE.search(ln))
    rooms, tba = _rooms(blank), bool(_TBA.search(_TBA_TIME.sub(" ", _TBA_ROOM.sub(" ", ln))))
    ranged = any(h[4] for h in hits) or any(_BETWEEN_DATES.match(ln[a[1]:b[0]]) for a, b in zip(hits, hits[1:]))
    bad_day = next((h[5] for h in hits if h[5]), "")
    subject = bool(mine) or bool(numbers)
    if len(mine) >= 2 and not (hits or start or rooms or tba or tba_room or tba_time):
        mine, subject = [], False    # "Your subjects: 15.401, 15.414": a list, not a row
        prose = True
    else:
        words = len(ln.split())
        prose = not subject and (ranged or bool(_PROSE_LEAD.match(ln)) or bool(_PROSE_ANY.search(ln)) or len(ln) > 120
                                 or (words >= 6 and ln.rstrip().endswith((".", "?", "!"))))
    period = (not subject and not hits and not prose and len(ln) <= 60 and bool(_PERIOD_LABEL.search(ln)))
    return _Line(ln, mine, subject, [h[2] for h in hits if h[3] and not h[4]], len(hits), ranged, start, end, rooms,
                 tba, tba_room, tba_time, tba_date, bad_day, prose, ln.count(" | ") >= 2, period)


def _tba_blocks(M: _Line, date_missing: bool, start) -> str:
    """What a "TBA" line in a record leaves empty: "room", "time" or "date"."""
    if M.tba_room or (_ROOM_WORD.search(M.text) and not M.tba_date):
        return "room"
    if M.tba_time or (_TIME_WORD.search(M.text) and not M.tba_date):
        return "time"
    if M.tba_date or date_missing:
        return "date"
    return "time" if start is None else "room"


def _more_cells(rec: list[_Line], i: int, start, end) -> tuple[list, tuple, set]:
    """What continues a table row on the next lines: a cell with a line break ("10-250 (A-L)" then
    "26-100 (M-Z)"; "Mon, Dec 14" then "9:00 AM - 12:00 PM | E51-345"), or a row with empty first cells
    ("\\t\\t\\t\\tE51-325 (overflow)"). Every room is kept (two give "several rooms"); a time only if the row
    has none. Stops at a subject, a date or page text."""
    rooms: list[str] = []
    used: set[int] = set()
    for j in range(i + 1, min(len(rec), i + 4)):
        M = rec[j]
        if M.subject or M.n_dates or M.prose or not (M.rooms or M.start or M.tba_only()):
            break
        rooms += [r for r in M.rooms if r not in rooms]
        if start is None and M.start:
            start, end = M.start, M.end
        used.add(j)
    return rooms, (start, end), used


def _as_card(rec: list[_Line], i: int, nxt: int):
    """Row i read as a card: its own fields, then the lines after it, up to the next subject. A date
    line right above the next row is that row's heading when this row has its own time or room.
    Returns ((date, start, end, rooms), lines used, date left empty on purpose)."""
    L = rec[i]
    d = L.dates[0] if L.dates else None
    start, end, rooms, used = L.start, L.end, list(L.rooms), set()
    if L.table:                                        # table cells: as they are (an empty cell stays empty)
        more, (start, end), used = _more_cells(rec, i, start, end)
        return (d, start, end, rooms + [r for r in more if r not in rooms]), used, d is None
    if (d is None and (L.tba or L.n_dates)) or L.tba:
        return (d, start, end, rooms), used, d is None  # TBA, or outside exam week
    time_blocked, room_blocked = L.tba_time, L.tba_room
    for j in range(i + 1, min(nxt, i + 8)):
        M = rec[j]
        if M.prose:
            if M.fields:
                break                                  # page text with a date, time or room: the record ended
            continue
        if ((L.start or L.rooms) and j + 1 == nxt and nxt < len(rec) and not M.start and not M.rooms
                and (M.n_dates or (M.tba_only() and not _ROOM_WORD.search(M.text) and not _TIME_WORD.search(M.text)))):
            break                                      # a day heading (or "To be announced") right above the next row
        if d is not None and (start is not None or time_blocked) and (rooms or room_blocked):
            if M.rooms and not M.n_dates and not M.start and _SPLIT.search(M.text):
                rooms += [r for r in M.rooms if r not in rooms]       # "26-100 (M-Z)" on its own line
                used.add(j)
                continue
            break
        if M.n_dates:
            if d is not None or not M.dates:
                if d is None:                          # its date is outside exam week: the record is read
                    used.add(j)
                    return (None, start, end, rooms), used, True
                break                                  # the next record's date
            d = M.dates[0]
            used.add(j)
        if M.tba_only():
            what = _tba_blocks(M, d is None, start)
            used.add(j)
            if what == "date":                         # "Date: TBA": the rest of the record is TBA too
                for k in range(j + 1, min(nxt, j + 4)):
                    if not rec[k].tba_only():
                        break
                    used.add(k)
                return (None, None, None, []), used, True
            time_blocked |= what == "time"
            room_blocked |= what == "room"
            continue
        if start is None and not time_blocked and M.start:
            start, end = M.start, M.end
            used.add(j)
        if not room_blocked and M.rooms:
            rooms += [r for r in M.rooms if r not in rooms]
            used.add(j)
    return (d, start, end, rooms), used, False


def _as_headings(rec: list[_Line], periods: bool):
    """Every row read under day headings: the last heading's date, the last period's time, and its
    own room (or the room on the line below it). A table row takes no heading date when the table
    has a date column. Returns ({row: (date, start, end, rooms)}, lines used, {rows TBA on purpose})."""
    out: dict[int, tuple] = {}
    used: set[int] = set()
    on_purpose: set[int] = set()
    taken: set[int] = set()                            # lines read as a row's own time or room
    table_dates = any(L.table and (L.n_dates or _DATE_HEADER.search(L.text)) for L in rec)
    head: Optional[date] = None
    head_t: tuple = (None, None)
    head_room, head_src, period_src = "", None, None
    head_off = False                                   # the last heading was off the week or TBA: rows under it have no date
    n = len(rec)
    for i, L in enumerate(rec):
        if i in taken:
            continue
        if not L.subject:
            if L.prose:
                if L.fields:
                    head, head_t, head_room, head_src, period_src = None, (None, None), "", None, None
                    head_off = False
            elif L.heading():
                head, head_t, head_src, head_off = L.dates[0], (L.start, L.end), i, False
                head_room = L.rooms[0] if len(L.rooms) == 1 else ""
                period_src = i if L.start else None
            elif L.n_dates or (L.tba and L.tba_only() and not _ROOM_WORD.search(L.text)
                               and not _TIME_WORD.search(L.text)):
                head, head_t, head_room, head_src, period_src = None, (None, None), "", None, None   # TBA, off the week
                head_off = not L.ranged and not (L.n_dates and L.dates)
                if any(rec[k].subject for k in range(i + 1, min(n, i + 3))):
                    used.add(i)                        # a group heading ("To be announced") over rows
            elif L.period or (periods and L.start and not L.rooms):
                head_t, period_src = (L.start, L.end), i
            continue
        d = L.dates[0] if L.dates else None
        start, end, rooms = L.start, L.end, list(L.rooms)
        own_start = start is not None
        if d is None and (L.tba or L.n_dates):
            on_purpose.add(i)
        elif d is None and head is None and head_off and not L.table:
            on_purpose.add(i)                          # under "To be announced" or an off-week day
        elif d is None and not (L.table and table_dates):
            d = head
            if head is not None:
                used.add(head_src)
            if start is None and head_t[0] is not None:
                start, end = head_t
                used.add(period_src if period_src is not None else head_src)
            if not rooms and head_room and not L.tba_room:
                rooms = [head_room]
        if L.table:
            more, (start, end), cont = _more_cells(rec, i, start, end)
            rooms += [r for r in more if r not in rooms]
            used |= cont
            taken |= cont
        elif not L.tba:
            time_blocked, room_blocked = L.tba_time, L.tba_room
            for j in range(i + 1, min(n, i + 6)):
                M = rec[j]
                if M.subject:
                    break
                if M.prose:
                    if M.fields:
                        break
                    continue
                if M.n_dates or M.period or (periods and M.start):
                    break                              # the next heading or period
                complete = (start is not None or time_blocked) and (rooms or room_blocked)
                if complete and not (M.rooms and not M.start and _SPLIT.search(M.text)):
                    break
                if M.tba_only():
                    what = _tba_blocks(M, j == i + 1 and not own_start and not L.rooms, start)
                    used.add(j)
                    taken.add(j)
                    if what == "date":                 # "Date: TBA" under the row: no date from the heading
                        d, start, end, rooms = None, None, None, []
                        on_purpose.add(i)
                        for k in range(j + 1, min(n, j + 4)):
                            if not rec[k].tba_only():
                                break
                            used.add(k)
                            taken.add(k)
                        break
                    time_blocked |= what == "time"
                    room_blocked |= what == "room"
                    continue
                if start is None and not time_blocked and M.start:
                    start, end = M.start, M.end
                    used.add(j)
                    taken.add(j)
                if not room_blocked and M.rooms:
                    rooms += [r for r in M.rooms if r not in rooms]
                    used.add(j)
                    taken.add(j)
        out[i] = (d, start, end, rooms)
    return out, used, on_purpose


def read_paste(text: str, courses: dict[int, Course], week: ExamWeek, now: Optional[datetime] = None) -> Reading:
    """Read the student's finals from text copied off finalexams.mit.edu (or any list of the same rows).

    Only the student's own courses are kept: a subject number (or, off MIT, the course code) on a line
    starts a row. A row's own date, time and room always win; table cells (tabs) are kept as they are.
    For a row without its own date the paste is read two ways: as cards (the fields below each
    subject) and as day headings (a date, and maybe a period time, above the rows; or each record's
    details above its subject). Each reading is scored by the date, time and room lines it leaves
    unread plus the rows it leaves without a date. A reading that is clearly better wins; otherwise a
    row keeps only what both readings agree on, and a date they disagree on is reported, never guessed.
    A line next to a row that the chosen reading did not read makes that row reported too.
    A field that says TBA stays empty, and a row whose own line says TBA takes no date from elsewhere.
    Page text (sentences, office hours, an address, a range like "December 14-18") is never a heading
    or a field. Dates must fall in exam week (+-3 days). One final per course: the first row with a
    date wins; another date, or several rooms or times on that day, are reported."""
    res = Reading()
    raw = str(text or "")
    res.truncated = len(raw) > MAX_PASTE
    pats = _patterns(courses)
    lines = []
    for ln in raw[:MAX_PASTE].splitlines():
        ln = " ".join(_NOON.sub("12:00 PM", ln.translate(_DASHES)).split())
        lines += [c for c in _split_cards(ln, pats) if c.strip(" |•·*-")]
    lines = [" ".join(ln.split()) for ln in lines][:MAX_LINES]
    if not lines or not pats:
        return res
    other_subjects: set[str] = set()
    rec = [_line(ln, pats, week, other_subjects) for ln in lines]
    res.others = len(other_subjects)
    n = len(rec)
    rows = [i for i, L in enumerate(rec) if L.subject]
    if not any(rec[i].mine for i in rows):
        return res
    # Period lines head the rows below them: a "Morning"/"Afternoon" label, or a time right under a heading.
    periods = any(L.period for L in rec) or any(
        L.start and not L.subject and not L.n_dates and not L.rooms and i and (rec[i - 1].heading() or rec[i - 1].period)
        for i, L in enumerate(rec))
    nxt = {i: (rows[k + 1] if k + 1 < len(rows) else n) for k, i in enumerate(rows)}
    cards: dict[int, tuple] = {}
    used_c: set[int] = set()
    purpose_c: set[int] = set()
    for i in rows:
        cards[i], used, tba = _as_card(rec, i, nxt[i])
        used_c |= used
        if tba:
            purpose_c.add(i)
    heads, used_h, purpose_h = _as_headings(rec, periods)

    def unread(used: set) -> set:
        return {j for j, L in enumerate(rec) if not L.subject and not L.prose and L.fields and j not in used}

    def score(reading: dict, used: set, purpose: set) -> int:
        """Dates, times, rooms and TBAs left unread (a whole record's details line counts 3, a page header's
        lone date 1), plus rows left without a date for no reason."""
        return (sum(bool(rec[j].n_dates) + bool(rec[j].start) + bool(rec[j].rooms)
                    + bool(rec[j].tba or rec[j].tba_room or rec[j].tba_time) for j in unread(used))
                + sum(1 for i, r in reading.items() if r[0] is None and i not in purpose))

    sc, sh = score(cards, used_c, purpose_c), score(heads, used_h, purpose_h)
    if sh - sc >= 2:
        pick, left = "cards", unread(used_c)
    elif sc - sh >= 2:
        pick, left = "headings", unread(used_h)
    else:
        pick, left = "", unread(used_c) & unread(used_h)
    found: dict[int, list[tuple]] = {}
    for i in rows:
        if not rec[i].mine:
            continue
        a, b = cards[i], heads[i]
        if pick:
            r, unsure = (a if pick == "cards" else b), False
        else:                                          # neither reading is clearly better: keep what they agree on
            same_t = a[1:3] == b[1:3]
            r = (a[0] if a[0] == b[0] else None, a[1] if same_t else None, a[2] if same_t else None,
                 a[3] if a[3] == b[3] else [])
            unsure = a[0] != b[0]
        if r[0] is not None and not rec[i].dates and any(i < j < nxt[i] for j in left):
            r, unsure = (None, None, None, []), True   # a line next to it was not read: say so, don't guess
        for cid, s in rec[i].mine:
            found.setdefault(cid, []).append((*r, s, unsure, rec[i].bad_day))

    tz = ZoneInfo(MIT_TZ)
    for cid, rows_ in found.items():
        dated = [r for r in rows_ if r[0] is not None]
        label = rows_[0][4]
        if not dated:
            bad = next((r[6] for r in rows_ if r[6]), "")
            res.problems.append(
                f"{label}: {bad} is not that weekday in {week.first.year}: is it last year's schedule? Check "
                f"finalexams.mit.edu" if bad
                else f"{label}: could not tell which date in the paste is its own: check it on finalexams.mit.edu, "
                     f"or type it as one line, like {label} Mon 12/14 9am-12pm E51-345" if any(r[5] for r in rows_)
                else f"{label}: no exam-week date next to it")
            continue
        d, s = dated[0][0], dated[0][4]
        other_days = sorted({r[0] for r in dated if r[0] != d})
        if other_days:
            res.problems.append(f"{s}: another date was also found ({', '.join(_day(x) for x in other_days)}); "
                                f"kept {_day(d)}: check it on finalexams.mit.edu")
        same = [r for r in dated if r[0] == d]
        starts = {r[1] for r in same if r[1] is not None}
        rooms = {r.upper(): r for row in same for r in row[3]}
        start, end = next(((r[1], r[2]) for r in same if r[1] is not None), (None, None))
        room = next(iter(rooms.values())) if len(rooms) == 1 else ""
        if len(starts) > 1:
            start = end = None
        several = " and ".join(w for w, many in (("times", len(starts) > 1), ("rooms", len(rooms) > 1)) if many)
        if several:
            res.problems.append(f"{s}: several {several} are listed for it ({_day(d)}): check yours on "
                                f"finalexams.mit.edu")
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


def item_for(f: Final, course: Course, tzname: Optional[str] = None) -> Item:
    """The final as a plan item: an exam with the Registrar's time, ranked and exported like any exam.
    With no time read, it is due at the end of its day in the student's time zone (`tzname`), so every
    view and the calendar file show that day."""
    flags = [f"day:{f.day().isoformat()}"] + ([f"room:{f.room}"] if f.room else [])
    if f.end_utc:
        flags.append(f"ends:{f.end_utc.isoformat()}")
    if f.note:
        flags.append("final_note:" + f.note)
    return Item(
        id=f"{ID_PREFIX}{course.id}", course_id=course.id, course_name=course.name,
        title="Final exam" + (f" ({f.room})" if f.room else ""), kind="exam", source=SOURCE,
        due_utc=f.cutoff(tzname),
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


def tbd_courses(courses: Iterable[Course], week: Optional[ExamWeek], pasted: Iterable[int],
                items: Iterable[Item] = ()) -> dict[int, tuple[str, str]]:
    """{course id: ("Mon 12/14 – Fri 12/18", "December 14 to 18")} for courses with an exam-week final,
    no pasted date and no final exam of their own dated from exam week on (a Canvas "Final Exam")."""
    if week is None:
        return {}
    from .normalize import is_duplicate, is_plain_final     # late import: normalize is heavier
    have = set(pasted)
    since = week.first - timedelta(days=MARGIN_DAYS)       # a past placeholder date does not count
    have |= {it.course_id for it in items
             if it.kind == "exam" and it.due_utc is not None and not is_final_item(it)
             and it.due_utc.astimezone(ZoneInfo(MIT_TZ)).date() >= since
             and not is_duplicate(it) and is_plain_final(it.title or "")}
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
