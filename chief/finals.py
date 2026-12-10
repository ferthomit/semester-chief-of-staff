"""MIT final exams: which of your courses have one in exam week, and the dates and rooms you paste.

Code only: no AI, no network.
- Which courses have a final: the Registrar's public Subject Listing marks a subject whose final is
  held in exam week with "+final". scripts/finals_catalog.py copies those marks into
  chief/data/finals_fall2026.json once a term. A course is matched by the MIT subject numbers in its
  Canvas code or name ("15.401", "6.1200J/18.062J").
- When and where: the schedule (finalexams.mit.edu) needs the student's MIT login (Touchstone), so the
  app never fetches it. The student copies their rows from that page and pastes them, or types one
  line per course; `read_paste` finds each of their own subjects and reads the date, time and room on
  that subject's own line (a copied table row, or "15.401 Mon 12/14 9am-12pm E51-345"). The page's
  layout was not available when this was written. Reading cards or day headings meant guessing which
  nearby line belongs to which course, and four review rounds kept finding wrong dates shown without a
  warning, so the reader never takes a field from another line: such a course is reported with a
  one-line example to type instead.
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
# "9:00", "1.30", "9am", "4:30 p.m.", "8:00:00 PM" (a spreadsheet cell: the seconds are skipped)
_T = r"(\d{1,2})(?:[:.]([0-5]\d)(?::[0-5]\d)?(?!\d))?\s*([ap])?\.?\s?(?:m\b\.?)?"
_TIME_RANGE = re.compile(r"(?<![\d:/.\-])" + _T + r"\s*(?:-|to|until|through|thru)\s*" + _T + r"(?![\d/])", re.I)
_TIME_ONE = re.compile(r"(?<![\d:/.\-])(\d{1,2})(?:(?::([0-5]\d)(?::[0-5]\d)?(?!\d))\s*([ap])?\.?\s?(?:m\b\.?)?"
                       r"|(?:\.([0-5]\d)(?!\d))?\s*([ap])\.?\s?m\b\.?)", re.I)
_CELL_TIME = re.compile(r"^\s*" + _T + r"\s*$", re.I)        # a table cell holding one time ("1:30 PM")
# A subject number ("15.401", "6.1200J"), never a time written with a dot ("9.00-12.00", "1.30 PM").
# Nor an email or web address ("jane.doe@mit.edu", "web.mit.edu") or a multiplier ("1.5x time").
_SUBJ = re.compile(r"(?<![\w.\-@/])(?!\d{1,2}\.[0-5]\d\s*(?:-|to\b|until\b|[AP]\.?\s?M\b))(?!\d\.\dX\b)"
                   + _NUM + r"(?=J?(?![0-9A-Za-z]))(?![.@][A-Za-z])",
                   re.I)
_ROOM_MIT = re.compile(r"(?<![\w\-])((?:[NEW]{1,2}\d{1,2}[A-Z]?|\d{1,2}[A-Z]?)-\d{3}[A-Z]?)(?![\w\-])")
_ROOM_NAMED = re.compile(r"\b(Johnson (?:Athletic Center|Ice Rink|Track)|Rockwell Cage|duPont (?:Gym(?:nasium)?|Athletic Center)"
                         r"|Walker Memorial|Kresge Auditorium)\b", re.I)
_ROOM_LABEL = re.compile(r"\b(?:Room|Rm\.?|Location)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9.\-]{0,15})")
_ROOM_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-]{0,%d}$" % (MAX_ROOM - 1))
_DASHES = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2012": "-", "\u2011": "-", "\u2010": "-", "\u2212": "-",
                         "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\t": " | "})   # a tab ends a table cell
_NOON = re.compile(r"\b(?:12\s*)?noon\b", re.I)
_TBA_WORD = re.compile(r"\b(?:TBA|TBD|to be (?:announced|determined|confirmed|arranged)|not (?:yet )?scheduled|arranged"
                       r"|by arrangement|arr\.|n/a|no (?:final|exam))(?!\w)", re.I)
_TBA = re.compile(_TBA_WORD.pattern + r"|(?:^|\|)\s*-\s*(?=\||$)", re.I)    # a "-" table cell too
# A date that may not be the exam's: "TBA (tentatively Tue Dec 15)", "(was Tue, Dec 15)".
_HEDGE = re.compile(r"\b(?:tentative(?:ly)?|provisional(?:ly)?|maybe|possibly|probably|perhaps|likely|expected"
                    r"|estimated|proposed|pending|was|previously|originally|formerly|old|tbc)\b[^|\d]{0,20}$", re.I)
# A hedge anywhere on the row's own text: "Tue, Dec 15, 2026 (tentative)", "... E62-233 (TBC)".
_HEDGE_WORDS = (r"(?:tentative(?:ly)?|provisional(?:ly)?|tbc|unconfirmed|subject to change|to be confirmed"
                r"|not (?:yet )?(?:confirmed|final)|pending|proposed|preliminary|draft|awaiting)\b"
                r"|\bt\.\s?b\.\s?c\b\.?|\b(?:tent|prov)\.|\(\s*\?\s*\)")
_HEDGE_ROW = re.compile(r"\b" + _HEDGE_WORDS, re.I)
# A hedge about the room only ("Room subject to change"): the date and time stand, the room is left out.
_HEDGE_ROOM = re.compile(r"\b(?:rooms?|location|rm|building|place)\.?\s*(?:is\s+|are\s+|may be\s+)?[:#]?\s*(?:"
                         + _HEDGE_WORDS + r")", re.I)
# A footnote mark: "15.401*", "15.401¹", "15.401[1]", "Mon, Dec 14, 2026 (1)".
_MARK = re.compile(r"[*\u2020\u2021\u00a7\u00b6\u2016^\u00b9\u00b2\u00b3\u2074-\u2079]|\[\s*(?:\d{1,2}|[a-z])\s*\]"
                   r"|(?<=\d)\s?\(\s*\d{1,2}\s*\)", re.I)
_CANCEL = re.compile(r"\b(?:cancel(?:l)?ed|cancell?ations?|postponed)\b", re.I)
# "Some exams have been cancelled": a heading over the rows that follow, even as a sentence.
_CANCEL_HEAD = re.compile(r"\b(?:ha(?:ve|s) been|are|were|is)\s+(?:cancel|postpon)|\bcancel(?:l)?ed\s+(?:final\s+)?exams?\b"
                          r"|\bfollowing\b.*\b(?:cancel|postpon)", re.I)
# A change or a doubt in a note right under a row ("This exam has been moved to Wednesday", "now starts at
# 1:30 PM"): never general page text, and it counts even with no date, time or room in it.
_CHANGE = re.compile(r"\b(?:moved|changed|rescheduled|relocated|instead|cancel(?:l)?ed|postponed|tentative(?:ly)?"
                     r"|provisional|unconfirmed|tbc|new (?:room|time|date|location|start)"
                     r"|now (?:in|at|on|starts?|begins?|is|\d))\b", re.I)
# A cancellation policy or a negation, not a note on a row or a heading ("In case of a weather emergency,
# exams may be postponed.", "No cancellations").
_CANCEL_POLICY = re.compile(r"^\W*(?:if|in case|in the event|unless|should)\b"
                            r"|\b(?:may|might|could|would|will)\s+(?:also\s+|possibly\s+)?be\s+(?:cancel|postpon)"
                            r"|\b(?:cancel(?:l)?ed|postponed)\b.*\b(?:if|in case|in the event|unless)\b", re.I)
_THIS_EXAM = re.compile(r"\b(?:this|the|your|that)\s+(?:exam|final|class|course|subject)\b|^\W*(?:cancel|postpon)", re.I)
_CANCEL_NONE = re.compile(r"^\W*(?:there (?:are|have been|were) )?no (?:final )?(?:exams? (?:have been |were |are |is )?)?"
                          r"(?:cancel|postpon)", re.I)
# A weekly class meeting naming a course ("15.401 MW 10:00-11:30 E62-276", "office hours"): not about its final.
_MEETING = re.compile(r"\b(?:MW|MWF|TR|TTh|TuTh|MTWRF|MTWR|TRF|WF|MF|office hours?|lectures?|lec|recitations?"
                      r"|lab|meets|class(?:es)?)\b", re.I)
_EXAM_WORD = re.compile(r"\b(?:exams?|finals?)\b", re.I)
# "2 hours", "3 hrs": an exam's length next to its start.
_DURATION = re.compile(r"\b([1-5](?:\.5)?)\s*(?:hours?|hrs?\.?|h)\b", re.I)
# A time zone after a time ("1:30 PM EST - 3:30 PM EST").
_ZONE = re.compile(r"\b(?:E[SD]?T|eastern(?:\s+(?:standard|daylight))?(?:\s+time)?|boston time|local time)\b\.?", re.I)
# A label in front of a time cell ("Start: 1:30 PM", "End: 3:30 PM").
_TIME_LABEL = re.compile(r"^\s*(?:start(?:s|ing)?(?: time)?|begins?|from|end(?:s|ing)?(?: time)?|until|to)\s*[:\-]?\s*", re.I)
# A midnight time from a spreadsheet date cell ("12/16/2026 0:00", "2026-12-16 00:00:00"): no exam time.
_MIDNIGHT = re.compile(r"(?<![\d:.])(?:0{1,2}:00(?::00)?(?!\d)(?:\s*[ap]\.?\s?m\b\.?)?|12:00(?::00)?\s*a\.?\s?m\b\.?)", re.I)
# Words that are not a note in a table cell ("Mon, Dec 14", "Room 10-250", "9:00 AM - 12:00 PM").
_FIELD_WORD = re.compile(r"\b(?:room|rm|location|loc|bldg|building|time|date|day|start|end|exam|finals?|at|to|until"
                         r"|through|thru|and|on|in|from|noon|e[sd]?t|eastern|local|hrs?|hours?|mins?|minutes?)\b\.?",
                         re.I)
# Page text, not a schedule field: a lead-in ("Questions?", "Office hours:"), a sentence, a long line.
_PROSE_LEAD = re.compile(r"^\W*(?:questions?\b|contact\b|office hours|notes?\b|please\b|for (?:more )?information"
                         r"|if you\b|all (?:final )?exams\b|(?:final )?exams? (?:are|will|must)\b|conflicts?\b"
                         r"|conflict exams?\b|copyright|\u00a9|page \d|registrar|see\b|visit\b|click\b)", re.I)
_PROSE_ANY = re.compile(r"\b(?:updated|as of|printed|generated|retrieved|avenue|ave\.|street|cambridge,? ma\b|ma 0\d{4}"
                        r"|massachusetts institute|office of|services center|walk-?in)\b", re.I)    # and addresses
# General page text (a footer, an address, office hours): never about one row, even with a time or room in
# it. A "Note:", "Please note", "Conflict exam:" line or a sentence right under a row may be, so those count.
_PAGE_LEAD = re.compile(r"^\W*(?:questions?\b|contact\b|office hours|for (?:more )?information|copyright|©|page \d"
                        r"|visit\b|click\b)", re.I)
_PAGE_TEXT = re.compile(_PAGE_LEAD.pattern + r"|\b(?:avenue|ave\.|street|cambridge,? ma\b|ma 0\d{4}|massachusetts institute"
                        r"|office of|services center|walk-?in)\b", re.I)
# Page text only when it names no room and no time: "Exams will be held in 26-100 for last names M-Z" is a
# row's note.
_PAGE_SOFT = re.compile(r"^\W*(?:if you\b|all (?:final )?exams\b|(?:final )?exams? (?:are|will|must)\b|registrar|see\b)",
                        re.I)
# A footer stamp ("Last updated: 10:15 AM", "Printed 12/14/2026 8:05 AM"): the stamp word, then at most one
# date and one time and nothing else ("Updated: exam starts at 1:30 PM" is a row's note).
_STAMP = re.compile(r"^\W*(?:last\s+)?(?:updated|printed|generated|retrieved|modified|as of)\b", re.I)
_STAMP_WORD = re.compile(r"\b(?:at|on|today|e[sd]?t|eastern|local)\b", re.I)
# A line about the exam week itself ("Exam period ends Friday, December 18.").
_WEEK_TEXT = re.compile(r"\b(?:final )?(?:exams?|finals?) (?:period|week)\b", re.I)
_PERIOD_LABEL = re.compile(r"\b(?:morning|afternoon|evening|night)\b|\b[ap]\.?m\.?\s+(?:session|exams?|block)\b", re.I)
# "December 14-18", "Dec 14 through 18": a range of days, not one date ("Dec 15 - 7:00 PM" is a date and a time).
_RANGE_AFTER = re.compile(r"\s*(?:-|through|thru|until|to)\s*\d{1,2}(?![\d:])(?!\s*[ap]\.?\s?m\b)", re.I)
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_WEEKDAY_BEFORE = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*$", re.I)
_NOTE_BEFORE = re.compile(r"\b(?:posted|updated|revised|as of|since|announced|published|due|deadline|by|before|after"
                          r"|until)"
                          r"\s*(?:on\s*)?[:\-]?\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?$", re.I)
_TBA_WORDS = r"(?:TBA|TBD|TBC|to be (?:announced|determined|confirmed))\b"
_TBA_ROOM = re.compile(r"\b(?:room|location|place|where|building|rm)\.?\s*[:#]?\s*" + _TBA_WORDS, re.I)
_TBA_TIME = re.compile(r"\b(?:time|start|period)\s*[:#]?\s*" + _TBA_WORDS, re.I)
_TBA_DATE = re.compile(r"\b(?:date|day)\s*[:#]?\s*" + _TBA_WORDS, re.I)
_BETWEEN_DATES = re.compile(r"^\s*(?:-|to|through|thru|until)\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?$", re.I)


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


def _date_hits(text: str, week: ExamWeek) -> list[tuple[int, int, date, bool, bool, str, bool]]:
    """(start, end, date, an exam date within exam week +- MARGIN_DAYS, starts a range of days, weekday
    that does not match, a note's date) for every date in `text`, in order of appearance (a year-less date takes exam
    week's year). A date after "posted", "updated", "due" ... is a note, never the exam's; "Mon Dec 15"
    when Dec 15 is a Tuesday (last year's schedule?) is not taken either."""
    found: list[tuple[int, int, date, bool, bool, str, bool]] = []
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
            note = bool(_NOTE_BEFORE.search(before))
            inside = (week.first - timedelta(days=MARGIN_DAYS) <= d <= week.last + timedelta(days=MARGIN_DAYS)
                      and not bad and not note)
            found.append((m.start(), m.end(), d, inside, bool(_RANGE_AFTER.match(text, m.end())), bad, note))
    return sorted(found)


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


def _is_time_cell(cell: str) -> bool:
    m = _CELL_TIME.match(_TIME_LABEL.sub("", cell))
    return bool(m) and bool(m.group(2) or m.group(3))


def _join_time_cells(text: str) -> tuple[str, bool]:
    """(text, unclear). Start and End in two table cells ("1:30 PM | 3:30 PM", "Start: 1:30 PM | End: 3:30
    PM") read as one range. A cell with no am/pm after a start may be an End or a Duration ("1:30 PM | 2:00"
    can only be a Duration: 1:30-3:30; "1:30 PM | 3:30" could be either): when it could be both, the time is
    unclear. Two time cells that are not a start and an end ("9:00 AM | 1:30 PM", a conflict time; "1:15 PM |
    1:30 PM", doors open) leave the time unclear too."""
    if "|" not in text:
        return text, False
    out: list[str] = []
    unclear = False
    for c in re.split(r"\s*\|\s*", text):
        if out and _is_time_cell(out[-1]) and _is_time_cell(c):
            a = _CELL_TIME.match(_TIME_LABEL.sub("", out[-1])).groups()
            b = _CELL_TIME.match(_TIME_LABEL.sub("", c)).groups()
            start, end = _hour(*a), _hour(*b)
            fits = bool(start and end and timedelta(hours=1) <= _span(start, end) <= timedelta(hours=4))
            length = timedelta(hours=int(b[0]), minutes=int(b[1] or 0))
            duration = bool(start and a[2] and not b[2] and timedelta(hours=1) <= length <= timedelta(hours=4))
            if duration and fits:
                unclear = True           # "1:30 PM | 3:30": an End at 3:30, or 3.5 hours?
            elif duration:
                stop = (datetime.combine(date.min, start) + length).time()
                out[-1] = f"{start:%H:%M} - {stop:%H:%M}"   # "1:30 PM | 2:00": two hours
                continue
            elif fits:
                out[-1] = _TIME_LABEL.sub("", out[-1]).strip() + " - " + _TIME_LABEL.sub("", c).strip()
                continue
            else:
                unclear = True
        out.append(c)
    return " | ".join(out), unclear


def _times(text: str) -> tuple[Optional[time], Optional[time], bool]:
    """(start, end, several times) of the exam time in `text` (dates already blanked out). A range needs
    a colon or am/pm ("9:00-12:00", "9am-12pm"), so dates ("12-14") and rooms ("10-250") are never read as
    times. Two different exam times give none (several = True). "7:00-10:00" with no am/pm is not
    guessed (a morning or an evening exam), and a range that is not read ("9-12", "9 to 12") leaves no
    time: another number on the line ("arrive by 8:45", "1:30 review") must not stand in for it."""
    text, unclear = _join_time_cells(_ZONE.sub(" ", _MIDNIGHT.sub(" ", text)))
    if unclear:
        return None, None, True
    found: list[tuple[time, time]] = []
    spans: list[tuple[int, int]] = []
    skipped = seven = period = False
    for m in _TIME_RANGE.finditer(text):
        spans.append(m.span())
        h1, m1, a1, h2, m2, a2 = m.groups()
        if not (m1 or m2 or a1 or a2):
            skipped = True
            x, y = int(h1), int(h2)
            period |= 1 <= x <= 12 and 1 <= y <= 12 and 2 <= (y - x) % 12 <= 5    # "9-12", "11-2": an exam time
            continue
        if not (a1 or a2) and int(h1) == 7:
            seven = True
            continue
        end = _hour(h2, m2, a2)
        start = _hour(h1, m1, a1 or (a2 if a2 and int(h1) <= int(h2) else None))
        if start and end and end <= start and not a1:
            start = _hour(h1, m1, None)
        if start and end and timedelta(0) < _span(start, end) <= timedelta(hours=5) and time(7) <= start <= time(21, 30):
            if (start, end) not in found:
                found.append((start, end))
        elif start and end and not found:
            return None, None, False     # "9:00 AM - 5:00 PM" (office hours): not an exam, and not its start
    if len(found) > 1 or (found and (seven or period)):
        return None, None, True          # "9:00-12:00 ... 7:00-10:00", "9-12 ... (review Fri 2-4pm)": two exam times
    if found:
        s, e = found[0]
        for m in _TIME_ONE.finditer(text):
            if any(a <= m.start() < b for a, b in spans) or m.start() >= spans[-1][0]:
                continue                 # part of a range, or a note after it ("arrive by 8:45")
            h, mins, ap1, dot, ap2 = m.groups()
            one = _hour(h, mins or dot, ap1 or ap2)
            if one and time(7) <= one <= time(21, 30) and one != s:
                return None, None, True  # "1:30 PM E62-233 (review Tue 9-11am)": which is the exam's?
        return s, e, False
    if skipped or seven:
        return None, None, False
    singles: list[time] = []
    for m in _TIME_ONE.finditer(text):
        h, mins, ap1, dot, ap2 = m.groups()
        if not (ap1 or ap2) and int(h) == 7:
            return None, None, False     # "7:00" (morning or evening?), and not the next number either
        start = _hour(h, mins or dot, ap1 or ap2)
        if start and time(7) <= start <= time(21, 30) and start not in singles:
            singles.append(start)
    if len(singles) > 1:
        return None, None, True          # "starts 1:30 PM ends 3:30 PM", "9:00 AM (arrive by 8:45 AM)": which?
    if singles:
        d = _DURATION.search(text)       # "1:30 PM | 2 hours"
        stop = ((datetime.combine(date.min, singles[0]) + timedelta(hours=float(d.group(1)))).time() if d else None)
        return singles[0], stop, False
    return None, None, False


def _span(a: time, b: time) -> timedelta:
    return datetime.combine(date.min, b) - datetime.combine(date.min, a)


def _rooms(text: str) -> list[str]:
    """The distinct rooms named in `text`, in order ("10-250 (A-L), 26-100 (M-Z)" gives two)."""
    out: list[str] = []
    for pat in (_ROOM_MIT, _ROOM_NAMED, _ROOM_LABEL):
        for m in pat.finditer(text):
            room = " ".join(m.group(1).split()).strip(" .-")
            if pat is _ROOM_LABEL and (not re.search(r"\d", room) or _TBA.search(room)
                                       or re.search(r"\bbuilding\b", text, re.I)):
                continue                 # "Building: E51 Room: 345": not a whole room
            if pat is _ROOM_NAMED and out and text[:m.start()].rstrip().endswith("("):
                continue                 # "50-340 (Walker Memorial)": one room
            if _ROOM_SAFE.match(room) and room.upper() not in (r.upper() for r in out):
                out.append(room)
    return out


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
    subject: bool                    # names a subject (the student's or not): a row
    fields: bool                     # has a date, a time, a room or a TBA
    prose: bool                      # page text: a sentence, an address, a footer, a range of days
    period: bool                     # a group label with a time ("Afternoon (1:30 PM - 4:30 PM)")
    dated: bool                      # has a date
    chatter: bool = False            # general page text (footer, address, "Updated Dec 1"): not about a row
    change: bool = False             # a change or a doubt ("has been moved", "tentative"): a row's note
    # the row's own reading (rows of the student's courses only)
    day: Optional[date] = None
    start: Optional[time] = None
    end: Optional[time] = None
    rooms: list = field(default_factory=list)
    unsure: str = ""                 # why the row's own line can't be trusted ("" when it can)


_WEEKDAY_WORD = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:day|s|sday|nesday|r|rs|rsday|urday)?\b\.?", re.I)


def _blank(text: str, spans: list[tuple[int, int]]) -> str:
    for a, b in spans:
        text = text[:a] + " " * (b - a) + text[b:]
    return " ".join(text.split())


def _wordy(cell: str, week: ExamWeek) -> bool:
    """A table cell with words besides a date, time or room: a note ("DAS students: 5-104")."""
    t = _blank(cell, [(h[0], h[1]) for h in _date_hits(cell, week)])
    for p in (_TIME_RANGE, _TIME_ONE, _ROOM_MIT, _ROOM_NAMED, _WEEKDAY_WORD, _FIELD_WORD):
        t = p.sub(" ", t)
    t = re.sub(r"\b" + _MON, " ", t, flags=re.I)
    return bool(re.search(r"[A-Za-z]{2,}", t))


def _cancel_policy(ln: str) -> bool:
    """A cancellation policy or a negation ("In case of snow, exams may be postponed.", "No cancellations"):
    not a note on a row, and not a heading."""
    if not _CANCEL.search(ln) or _CHANGE.search(_CANCEL.sub(" ", ln)) or _THIS_EXAM.search(ln):
        return False
    return bool(_CANCEL_NONE.match(ln) or _CANCEL_POLICY.search(ln))


def _footer(ln: str, week: ExamWeek) -> bool:
    """A footer stamp: "Last updated: 10:15 AM", "Printed 12/14/2026 8:05 AM" (no other words)."""
    m = _STAMP.match(ln)
    if not m:
        return False
    rest = ln[m.end():]
    hits = _date_hits(rest, week)
    t = _blank(rest, [(h[0], h[1]) for h in hits])
    if len(hits) > 1 or _TIME_RANGE.search(t):
        return False
    for p in (_TIME_ONE, _WEEKDAY_WORD, _STAMP_WORD):
        t = p.sub(" ", t)
    t = re.sub(r"\b" + _MON, " ", t, flags=re.I)
    return not re.search(r"[A-Za-z]{2,}", t)


def _line(ln: str, pats: list, week: ExamWeek, other_subjects: set) -> _Line:
    """One line of the paste. A line of one of the student's courses is read on its own: the date, time
    and room must be on that line. In a table row (3+ cells) every cell counts; on any other line only
    what comes after the subject does (a date before it may be the previous record's)."""
    mine: list[tuple[int, str]] = []
    spans: list[tuple[int, int]] = []
    for cid, s, p in pats:
        for m in p.finditer(ln):
            spans.append(m.span())
            if all(c != cid for c, _ in mine):
                mine.append((cid, s))
    numbers = [m for m in _SUBJ.finditer(ln.upper()) if not any(a <= m.start() < b for a, b in spans)]
    for m in numbers:
        other_subjects.add(m.group(0))
    hits = _date_hits(ln, week)
    blank = _blank(ln, [(h[0], h[1]) for h in hits] + spans + [m.span() for m in numbers])
    start, end, many_times = _times(blank)
    rooms = _rooms(blank)
    tba = bool(_TBA.search(ln))
    ranged = any(h[4] for h in hits) or any(_BETWEEN_DATES.match(ln[a[1]:b[0]]) for a, b in zip(hits, hits[1:]))
    fields = bool(hits or start or many_times or rooms or tba)
    cells = ln.split(" | ")
    subject = bool(mine) or bool(numbers) or (len(cells) >= 3 and bool(_GENERIC_NUMBER.match(cells[0].strip())))
    if len(mine) >= 2 and (not fields or (ranged and not (start or many_times or rooms or tba))):
        return _Line(ln, [], False, False, True, False, False)  # "Your subjects: 15.401, 15.414 (Dec 14-18)": a list
    words = len(ln.split())
    prose = not subject and (ranged or bool(_PROSE_LEAD.match(ln)) or bool(_PROSE_ANY.search(ln)) or len(ln) > 120
                             or (words >= 6 and ln.rstrip().endswith((".", "?", "!"))))
    strong = bool(_PAGE_TEXT.search(ln))
    # A change word counts unless the line is a lead-in ("For more information on moved exams, visit ...") or a
    # policy ("In case of snow, exams may be postponed"); an address in it ("contact the Office of ...") does not hide it.
    change = (not subject and not _PAGE_LEAD.match(ln) and bool(_CHANGE.search(ln)) and not _cancel_policy(ln))
    period = (not subject and not change and not hits and not rooms and bool(start) and len(ln) <= 60
              and bool(_PERIOD_LABEL.search(ln)))
    margin = timedelta(days=MARGIN_DAYS)
    timed = bool(start or many_times)
    exam_date = any(h[3] for h in hits)                       # a date in exam week (not a note's)
    chatter = not subject and not change and (strong or (not rooms and not tba and (
        (bool(_PAGE_SOFT.match(ln)) and not timed and not exam_date)
        or _footer(ln, week)
        or (bool(_WEEK_TEXT.search(ln)) and not timed and all(h[2] in (week.first, week.last) for h in hits))
        or (ranged and not timed)
        or (bool(hits) and all(h[6] or h[4] or not week.first - margin <= h[2] <= week.last + margin for h in hits)))))
    L = _Line(ln, mine, subject, fields, prose, period, bool(hits), chatter, change)
    if not mine:
        return L
    if len(mine) >= 2:
        L.unsure = "courses"           # "15.401 Mon 12/14 ... (15.414 is TBA)": whose date is it?
        return L
    # The row's own fields.
    table = ln.count(" | ") >= 2
    first = min(a for a, _ in spans)
    if _CANCEL.search(ln):
        L.unsure = "cancelled"         # "[Cancelled] 15.401 ...", "... E51-345 (cancelled)"
        return L
    if _MARK.search(ln if table else ln[first:]) or (not table and re.search(r"[*\u2020\u2021\u00a7^]$", ln[:first])):
        L.unsure = "mark"              # "15.401*", "15.401[1]": a footnote somewhere on the page may change it
        return L
    if not table:
        before = _blank(ln[:first], [])
        if _date_hits(before, week) or any(_times(before)) or _rooms(before):
            L.unsure = "before"        # "Monday, December 14 | 15.414": the end of the card above
            return L
        own = ln[first:]
    else:
        own = ln
    keep = lambda m: " " * len(m.group(0))
    rest = _HEDGE_ROOM.sub(keep, _TBA_TIME.sub(keep, _TBA_ROOM.sub(keep, own)))   # "Room: TBA" leaves the date and time
    read = own
    if table:
        # A cell with a TBA gives nothing, and next to one a cell with words is a note ("TBA (was Tue, Dec
        # 15)", "DAS students: 5-104"): it gives no date, time or room either.
        cells = re.split(r"\s*\|\s*", own)
        tba_cells = {i for i, c in enumerate(cells) if _TBA_WORD.search(c)}
        if tba_cells:
            read = " | ".join("" if i in tba_cells or _wordy(c, week) else c for i, c in enumerate(cells))
    hits = _date_hits(read, week)
    subj = [m.span() for _, _, p in pats for m in p.finditer(read)] + [m.span() for m in _SUBJ.finditer(read.upper())]
    blank = _blank(read, [(h[0], h[1]) for h in hits] + subj)
    real = [h for h in hits if not h[6]]                       # notes ("updated Dec 1") don't count
    tba_before = not table and real and any(m.start() < real[0][0] for m in _TBA_WORD.finditer(rest))
    if _TBA_DATE.search(own) or (_TBA.search(rest) and not real) or tba_before:
        L.unsure = "tba"                                        # "15.414 TBA (tentatively Tue 12/15)"
        return L
    if len(real) > 1 or any(h[4] for h in real):
        L.unsure = "dates:" + ", ".join(_day(h[2]) for h in real[:3])
        return L
    if not real:
        return L                                                # no date on its line
    h = real[0]
    if (_HEDGE.search(read[max(0, h[0] - 40):h[0]].rsplit("|", 1)[-1]) or _HEDGE_ROW.search(rest)
            or read[h[1]:].lstrip().startswith("?")):
        L.unsure = "tentative:" + _day(h[2])                    # "(tentatively Tue Dec 15)", "Tue 12/15 (TBC)"
        return L
    if h[5]:
        L.unsure = "weekday:" + h[5]
        return L
    wd = {w.group(1).lower() for w in _WEEKDAY_WORD.finditer(_blank(read, [(h[0], h[1])]))}
    if wd and _WEEKDAYS[h[2].weekday()] not in wd:            # "Wed | Dec 14" (a Day column): last year's?
        L.unsure = "weekday:" + f"{sorted(wd)[0].title()} {h[2].month}/{h[2].day}"
        return L
    if not h[3]:
        return L                                                # outside exam week (+- MARGIN_DAYS)
    L.day = h[2]
    L.start, L.end, many = _times(blank)
    if many:
        L.unsure = "times"
    if not _TBA_ROOM.search(own) and not _HEDGE_ROOM.search(own):
        L.rooms = _rooms(blank)
    if _TBA_TIME.search(own):
        L.start = L.end = None
    return L


def read_paste(text: str, courses: dict[int, Course], week: ExamWeek, now: Optional[datetime] = None) -> Reading:
    """Read the student's finals from text copied off finalexams.mit.edu (or typed, one course per line).

    Only the student's own courses are kept: a subject number (or, off MIT, the course code) starts a
    row, and a row is read from its own line only (a copied table row, or "15.401 Mon 12/14 9am-12pm
    E51-345"). Nothing is taken from another line: no heading, period or card line ever gives a row its
    date, time or room. The page's real layout is unknown, so instead of guessing, a row is reported
    (and not kept) when its own line can't be trusted: no date on it, two dates, a weekday that does
    not match the date (last year's schedule?), a date before the subject on a line that is not a
    table row, another of the student's courses on the same line, a tentative or old date ("TBA (was
    Tue, Dec 15)", "Tue, Dec 15 (TBC)"), "cancelled" (on the row, in a heading above it or a sentence
    under it), a footnote mark ("*", "[1]", "(1)"), another line naming the course with a room, time or
    date, or a date, time, room or change on the lines right under it that would be left unread (a cell
    with a line break, "Note: room changed to 10-250", "This exam has been moved to Wednesday", a split
    room "26-100 (M-Z)"); general page text (a footer, an address, the exam-week dates) does not count. A TBA date stays empty,
    and a time that can't be told ("7:00-10:00", "9 to 12") is left out rather than replaced by another
    number on the line. Dates must fall in exam week (+-3 days). One final per course: the first dated
    row wins; another date, or several rooms or times, are reported."""
    res = Reading()
    raw = str(text or "")
    res.truncated = len(raw) > MAX_PASTE
    pats = _patterns(courses)
    lines = [" ".join(_NOON.sub("12:00 PM", ln.translate(_DASHES)).split()) for ln in raw[:MAX_PASTE].splitlines()]
    lines = [ln for ln in lines if ln.strip(" |•·*-")][:MAX_LINES]
    if not lines or not pats:
        return res
    other_subjects: set[str] = set()
    rec = [_line(ln, pats, week, other_subjects) for ln in lines]
    res.others = len(other_subjects)
    n = len(rec)

    def around(i: int) -> tuple[bool, bool]:
        """(a line right under row i, before the next row, has a date, time, room or TBA that is not general
        page text or a group label, "Note: room changed to 10-250" included; a line near row i has a date)."""
        below = near_date = False
        for j in range(i + 1, min(n, i + 5)):
            M = rec[j]
            if M.subject:
                break
            if (not M.chatter and not M.period and M.fields) or M.change:
                below = True
                near_date |= M.dated
        for j in range(i - 1, max(-1, i - 4), -1):
            M = rec[j]
            if M.subject:
                break
            near_date |= not M.prose and M.dated
        return below, near_date

    # "Cancelled" on a line of its own: a heading over the rows that follow ("The following final exams have
    # been cancelled:", "Postponed exams"), or a note on the row right above it ("This exam has been cancelled.").
    cancelled: set[int] = set()
    cancel_from = n
    last_row = None
    for j, M in enumerate(rec):
        if M.subject:
            last_row = j
            continue
        if not _CANCEL.search(M.text) or _cancel_policy(M.text):
            continue
        t = M.text.rstrip()
        heading = (t.endswith(":") or bool(re.search(r"\b(?:following|below|these)\b", t, re.I))
                   or (len(t.split()) <= 4 and not t.endswith(".")))
        if not heading and last_row is not None and j - last_row <= 4:
            cancelled.add(last_row)              # "This exam has been cancelled."
            if re.search(r"\b(?:exams|finals|all|some)\b", t, re.I):
                cancel_from = min(cancel_from, j)   # "Some exams have been cancelled.": the rows below too
        elif heading or _CANCEL_HEAD.search(t):
            cancel_from = min(cancel_from, j)

    found: dict[int, list] = {}
    for i, L in enumerate(rec):
        if not L.mine:
            continue
        below, near_date = around(i)
        why = L.unsure or ("cancelled" if i > cancel_from or i in cancelled else "")
        if not why and below and L.day is not None:
            why = "below"
        if not why and L.day is None and near_date:
            why = "elsewhere"
        for cid, s in L.mine:
            meeting = bool(_MEETING.search(L.text)) and not _EXAM_WORD.search(L.text) and not _CHANGE.search(L.text)
            found.setdefault(cid, []).append((L.day, L.start, L.end, list(L.rooms), s, why, L.fields, meeting))

    tz = ZoneInfo(MIT_TZ)
    for cid, rows in found.items():
        label = rows[0][4]
        type_it = f"type it as one line with your own date, time and room, like {label} Mon 12/14 9am-12pm E51-345"
        blocking = [r for r in rows if r[5] and r[5] != "times"]
        dated = [r for r in rows if r[0] is not None and not r[5]] + [r for r in rows if r[5] == "times"]
        if blocking:
            why = blocking[0][5]
            kind, _, detail = why.partition(":")
            res.problems.append(
                f"{label}: {detail} is not that weekday in {week.first.year}: is it last year's schedule? Check "
                f"finalexams.mit.edu" if kind == "weekday"
                else f"{label}: no exam-week date yet (TBA)" if kind == "tba"
                else f"{label}: several dates are on its line ({detail}): check it on finalexams.mit.edu" if kind == "dates"
                else f"{label}: a line right under it was not read (a second room, time or date?): check it on "
                     f"finalexams.mit.edu, or {type_it}" if kind == "below"
                else f"{label}: its date is not on its own line: {type_it}" if kind == "elsewhere"
                else f"{label}: another of your courses is on the same line: type one line per course, like "
                     f"{label} Mon 12/14 9am-12pm E51-345" if kind == "courses"
                else f"{label}: its date looks tentative or old ({detail}): check it on finalexams.mit.edu"
                if kind == "tentative"
                else f"{label}: marked cancelled or postponed: check it on finalexams.mit.edu" if kind == "cancelled"
                else f"{label}: its row has a footnote mark: check the note on finalexams.mit.edu, or {type_it}"
                if kind == "mark"
                else f"{label}: could not tell which date in the paste is its own: check it on finalexams.mit.edu, "
                     f"or {type_it}")
            continue
        if not dated:
            res.problems.append(f"{label}: no exam-week date next to it")
            continue
        if any(r[0] is None and r[6] and not r[7] for r in rows):    # "Note: 15.401 room changed to 10-250"
            res.problems.append(f"{label}: another line names it with a room, time or date that was not read: "
                                f"check it on finalexams.mit.edu, or {type_it}")
            continue
        d, s = dated[0][0], dated[0][4]
        other_days = sorted({r[0] for r in dated if r[0] != d})
        if other_days:
            res.problems.append(f"{s}: another date was also found ({', '.join(_day(x) for x in other_days)}); "
                                f"kept {_day(d)}: check it on finalexams.mit.edu")
        same = [r for r in dated if r[0] == d]
        many_times = any(r[5] == "times" for r in same)
        starts = {r[1] for r in same if r[1] is not None}
        rooms = {r.upper(): r for row in same for r in row[3]}
        start, end = next(((r[1], r[2]) for r in same if r[1] is not None), (None, None))
        room = next(iter(rooms.values())) if len(rooms) == 1 else ""
        if len(starts) > 1 or many_times:
            start = end = None
        several = " and ".join(w for w, many in (("times", len(starts) > 1 or many_times), ("rooms", len(rooms) > 1))
                               if many)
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
