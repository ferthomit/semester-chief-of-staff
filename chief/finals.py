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

Dec 10 (Thom's real page, seen at last): finalexams.mit.edu is a table, Subject | Title | Location |
Date | Time ("15.401 | Managerial Finance | E51-315, E51-325 | Wed 12/16/2026 | 9:00 AM–12:00 PM"),
with a Download CSV button. A copied row reads in full, the Location cell's rooms included (a big
class sits in several rooms: all are kept, the student's is one of them); a copy that puts each cell on
its own line is put back into rows under the page's own column header (`_regroup_cells`), and the CSV
file reads the same way (`csv_text`).
- A course's own announcements can date its final too (`from_announcements`, code only): the newest
  announcement about the final exam, if it names exactly one exam-week date. It fills a course with no
  pasted row, and is shown next to a pasted row that disagrees with it ("check with the teaching team").

Until a date is pasted or announced, a course with a final shows "Final exam: exam week Mon 12/14 –
Fri 12/18, date not added yet" in the week's exam dates (chief/summary.py).
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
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
MAX_ROOMS = 6                        # rooms kept for one final (a big class listed in several rooms)
MAX_CSV_BYTES = 200_000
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
_TIME_RANGE = re.compile(r"(?<![\d:/.\-])" + _T + r"\s*(?:-|to|until|through|thru)\s*" + _T + r"(?![\d/:])", re.I)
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
# The page's shorthand for a big class's rooms: "E99-101/102/103/104" is E99-101, E99-102, E99-103, E99-104.
_SLASH_ROOMS = re.compile(r"(?<![\w\-/])((?:[NEW]{1,2}\d{1,2}[A-Z]?|\d{1,2}[A-Z]?)-)(\d{3}[A-Z]?)((?:\s?/\s?\d{3}[A-Z]?)+)"
                          r"(?![\w\-/])")


def _expand_rooms(ln: str) -> str:
    return _SLASH_ROOMS.sub(lambda m: ", ".join(m.group(1) + n.strip() for n in [m.group(2)] + m.group(3).split("/")
                                                if n.strip()), ln)


_ROOM_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .\-]{0,%d}$" % (MAX_ROOM - 1))
_DASHES = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2012": "-", "\u2011": "-", "\u2010": "-", "\u2212": "-",
                         "\u00a0": " ", "\u202f": " ", "\u2009": " ", "\t": " | ",
                         "\u2019": "'", "\u2018": "'",
                         "\u0096": "-", "\u0097": "-"})   # en/em dash of a cp1252 file read as latin-1   # a tab ends a table cell
_NOON = re.compile(r"\b(?:12\s*)?noon\b", re.I)
_TBA_WORD = re.compile(r"\b(?:TBA|TBD|to be (?:announced|determined|confirmed|arranged)|not (?:yet )?scheduled|arranged"
                       r"|by arrangement|arr\.|n/a|no (?:final|exam))(?!\w)", re.I)
_TBA = re.compile(_TBA_WORD.pattern + r"|(?:^|\|)\s*-\s*(?=\||$)", re.I)    # a "-" table cell too
# A date that may not be the exam's: "TBA (tentatively Tue Dec 15)", "(was Tue, Dec 15)".
_HEDGE = re.compile(r"\b(?:tentative(?:ly)?|provisional(?:ly)?|maybe|possibly|probably|perhaps|likely|expected"
                    r"|estimated|proposed|pending|was|previously|originally|formerly|old|tbc|not|no\s+longer)\b[^|\d]{0,20}$", re.I)
# A length after "approx." ("approx. 3 hours", "approx. three hours", "approx. 2½ hours"): not a hedge.
_LEN_NUM = r"(?:\d+(?:[.,]\d+)?\s*\u00bd?|\u00bd|one|two|three|four|five|six|half(?:\s+an?)?|an?)"
# A hedge anywhere on the row's own text: "Tue, Dec 15, 2026 (tentative)", "... E62-233 (TBC)".
_HEDGE_WORDS = (r"(?:tentative(?:ly)?|provisional(?:ly)?|tbc|unconfirmed|subject to change|to be confirmed"
                r"|probably|likely|maybe|possibly|perhaps"
                r"|(?:estimated|approx(?:imately|\.)?)(?!\.?\s*(?:length|duration|" + _LEN_NUM + r"(?:\s*(?:-|to|or|and\s+a\s+half)\s*"
                + _LEN_NUM + r")?(?:\s+and\s+a\s+half)?\s*-?\s*(?:hours?|hrs?|h\b|minutes?|mins?)))"
                r"|expected(?!\s+(?:length|duration|\d|to\s+(?:last|take|run)))"
                r"|not (?:yet )?(?:confirmed|final)|pending|proposed|preliminary|draft|awaiting|anymore|any\s+more|no\s+longer)\b"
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
_CHANGE = re.compile(r"\b(?:moved|changed|rescheduled|relocated|instead(?!\s+of\s+(?:the\s+|a\s+)?(?:csv|page|table|file"
                     r"|screenshot|upload))|cancel(?:l)?ed|postponed|tentative(?:ly)?"
                     r"|swapped|switched|delayed|pushed\s+(?:back|forward|to)"
                     r"|(?:room|location|time|date|venue)\s+(?:change|update)s?(?!\s+(?:(?:for|of|to)\s+(?:\w+\s+){0,3})?(?:will|are"
                     r"|would|may|can|must|should|requests?|forms?|polic\w+)\b)|change\s+of\s+(?:room|location|time|date|venue)"
                     r"|provisional|unconfirmed|tbc|new (?:room|time|date|location|start)"
                     r"|now (?:in|at|on(?!\s+(?:my|your|the)\s+list)|starts?|begins?|is|\d|(?:mon|tue|wed|thu|fri|sat|sun)\w*))\b", re.I)
# A cancellation policy or a negation, not a note on a row or a heading ("In case of a weather emergency,
# exams may be postponed.", "No cancellations").
_CANCEL_POLICY = re.compile(r"^\W*(?:if|in case|in the event|unless|should)\b"
                            r"|\b(?:may|might|could|would|will)\s+(?:also\s+|possibly\s+)?be\s+(?:cancel|postpon)"
                            r"|\b(?:cancel(?:l)?ed|postponed)\b.*\b(?:if|in case|in the event|unless)\b", re.I)
_THIS_EXAM = re.compile(r"\b(?:this|the|your|that)\s+(?:exam|final|class|course|subject)\b|^\W*(?:cancel|postpon)", re.I)
_CANCEL_NONE = re.compile(r"^\W*(?:there (?:are|have been|were) )?no (?:final )?(?:exams? (?:have been |were |are |is )?)?"
                          r"(?:cancel|postpon)", re.I)
# A weekly class meeting naming a course ("15.401 MW 10:00-11:30 E99-276", "office hours"): not about its final.
_MEETING = re.compile(r"\b(?:MW|MWF|TR|TTh|TuTh|MTWRF|MTWR|TRF|WF|MF|office hours?|lectures?|lec|recitations?"
                      r"|lab|meets|class(?:es)?)\b", re.I)
_EXAM_WORD = re.compile(r"\b(?:exams?|finals?)\b", re.I)
# "2 hours", "3 hrs": an exam's length next to its start.
_DURATION = re.compile(r"(?<![\d.,])\b([1-5](?:\.5)?)\s*(?:hours?|hrs?\.?|h)\b", re.I)
_MINUTES = re.compile(r"(?<![\d.,])\b(\d{2,3})[\s-]*min(?:ute)?s?\b", re.I)
_COMPOUND = re.compile(r"(?<![\d.,])\b([1-5])\s*(?:hours?|hrs?\.?|h)\s*(?:and\s*)?(\d{1,2})\s*(?:min(?:ute)?s?|m)\b",
                       re.I)


_NUM_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6"}


def _spelled_hours(text: str) -> str:
    """"three hours" -> "3 hours", "two and a half hours" -> "2.5 hours" (announcements only)."""
    text = re.sub(r"\b(one|two|three|four|five)\s+and\s+a\s+half\s+(hours?)\b",
                  lambda m: _NUM_WORDS[m.group(1).lower()] + ".5 " + m.group(2), text, flags=re.I)
    return re.sub(r"\b(one|two|three|four|five|six)(?=[\s-]+(?:hours?|hrs?)\b)",
                  lambda m: _NUM_WORDS[m.group(1).lower()], text, flags=re.I)


def _length(text: str) -> Optional[int]:
    """The exam's length in minutes ("2 hours", "150 minutes", "2 hours 30 minutes", "2.5 h"), or None
    when there is none or two different ones ("2 hours plus 15 minutes reading time")."""
    found = list(_COMPOUND.finditer(text))
    rest = text
    for m in found:
        rest = rest.replace(m.group(0), " ")
    if re.search(r"\d\s*(?:hours?|hrs?\.?|h)\s*\d", rest, re.I):
        return None                  # "2 h 30": not read
    left = _DURATION.sub(" ", re.sub(r"\boffice[\s-]+hours?\b", " ", rest, flags=re.I))
    if re.search(r"\b(?:hours?|hrs?)\b|\d\s*-\s*(?:hour|hr)", left, re.I):
        return None                  # "two hours and 30 minutes", "3-hour exam plus 30 minutes": not read
    vals = ({int(m.group(1)) * 60 + int(m.group(2)) for m in found}
            | {int(float(m.group(1)) * 60) for m in _DURATION.finditer(rest)}
            | {int(m.group(1)) for m in _MINUTES.finditer(rest)})
    return vals.pop() if len(vals) == 1 else None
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
_SHORT_OK = (r"(?<![\w.\-])(?<!\bsec\s)(?<!\bsec\.\s)(?<!section\s)(?<!\blec\s)(?<!lecture\s)(?<!cohort\s)"
             r"(?<!group\s)(?<!\bpart\s)(?<!\bpt\s)(?<!\bpt\.\s)(?<!\brec\s)(?<!recitation\s)(?<!\bteam\s)")
_WEEKDAY_BEFORE = re.compile(r"(\b(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*|" + _SHORT_OK + r"(?:m|tu|w|th|r|f|sa|su)(?![a-z]))"
                             r"\.?,?\s*$", re.I)
_SHORT_WD = {"m": "mon", "tu": "tue", "w": "wed", "th": "thu", "r": "thu", "f": "fri", "sa": "sat", "su": "sun"}
_WEEKDAY_AFTER = re.compile(r"\s*,?\s*\(?\s*((?:mon|tue|wed|thu|fri|sat|sun)(?:day|s|sday|nesday|r|rs|rsday|urday)?"
                            r"|(?<![\d])(?:m|tu|w|th|r|f|sa|su))\b\.?", re.I)


def _wd(tok: str) -> str:
    t = tok.lower()
    return _SHORT_WD.get(t, t[:3])
_NOTE_BEFORE = re.compile(r"\b(?:posted|updated|revised|as of|since|announced|published|due|deadline|by|before|after"
                          r"|until)"
                          r"\s*(?:on\s*)?[:\-]?\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s*)?$", re.I)
_TBA_WORDS = r"(?:TBA|TBD|TBC|to be (?:announced|determined|confirmed))\b"
_TBA_ROOM = re.compile(r"\b(?:room|location|place|where|building|rm)\.?\s*[:#]?\s*" + _TBA_WORDS, re.I)
_TBA_TIME = re.compile(r"\b(?:time|start|period)\s*[:#]?\s*" + _TBA_WORDS, re.I)
_TBA_DATE = re.compile(r"\b(?:date|day)\s*[:#]?\s*" + _TBA_WORDS, re.I)
_JOIN_FIELD = r"(?:date|day|time|room|location|place|venue|building)s?"
_JOINED = (r"\b(" + _JOIN_FIELD + r"(?:\s*(?:,|and|&|/|\+)\s*" + _JOIN_FIELD + r"){1,3})\s*(?:is\s+|are\s+|both\s+)?"
           r"[:#\-]?\s*")
_JOINED_TBA = re.compile(_JOINED + r"(?:" + _TBA_WORDS + r"|" + _TBA_WORD.pattern + r")", re.I)
_JOINED_HEDGE = re.compile(_JOINED + r"(?:" + _HEDGE_WORDS + r")", re.I)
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
    recheck: bool = False            # a later paste named the course but could not be read: check it

    def to_row(self) -> list:
        """Compact, for the session and the remembered connection: [course, subject, start, end, time
        known, room, checks] (start and end as Unix seconds, end 0 when unknown; checks: 1 outside exam
        week, 2 a later paste named it but could not be read, RECHECK_BIT)."""
        return [self.course_id, self.subject, int(self.start_utc.timestamp()),
                int(self.end_utc.timestamp()) if self.end_utc else 0, int(self.time_known), self.room,
                int(bool(self.note)) | (RECHECK_BIT if self.recheck else 0)]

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
    mentioned: set = field(default_factory=set)         # course ids the paste names (read or not)
    doubted: set = field(default_factory=set)           # ...and gives no date for, for a reason that doubts an older one
    near: dict = field(default_factory=dict)            # course id: dates next to a line the reader could not use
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
                   if wd and _WEEKDAYS.index(_wd(wd.group(1))) != d.weekday() else "")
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


_ISO_ZONE = re.compile(r"\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s*(?:Z|[+-]\d{2}:?\d{2})\b(?![:\d])|T\d{2}:\d{2}(?::\d{2})?\s*(?:Z|[+-]\d{2}:?\d{2})\b"
                       r"|\d{1,2}:\d{2}\s*Z\b|\b(?:GMT|UTC)\s*[+-]\s*\d", re.I)
_CUT_END = re.compile(r"\d\s*(?:[ap]\.?m\.?)?\s*-\s*\d{1,2}:\d?\s*(?:\||$)"
                      r"|\d\s*(?:[ap]\.?m\.?)?\s*(?:-|\bto\b|\buntil\b|\btill\b|\bthrough\b)\s*(?:\||$)", re.I)


def _times(text: str) -> tuple[Optional[time], Optional[time], bool]:
    """(start, end, several times) of the exam time in `text` (dates already blanked out). A range needs
    a colon or am/pm ("9:00-12:00", "9am-12pm"), so dates ("12-14") and rooms ("10-250") are never read as
    times. Two different exam times give none (several = True). "7:00-10:00" with no am/pm is not
    guessed (a morning or an evening exam), and a range that is not read ("9-12", "9 to 12") leaves no
    time: another number on the line ("arrive by 8:45", "1:30 review") must not stand in for it."""
    text, unclear = _join_time_cells(_ZONE.sub(" ", _MIDNIGHT.sub(" ", text)))
    if unclear:
        return None, None, True
    if _ANN_OTHER_ZONE.search(text) or _ISO_ZONE.search(text):
        return None, None, False         # "9:00 AM PST", "18:30 UTC", "T18:30:00Z": not a Boston time
    if _CUT_END.search(text):
        return None, None, False         # "1:30 PM–4:", "1:30 PM–4:3": a selection that stopped inside the cell
    found: list[tuple[time, time]] = []
    spans: list[tuple[int, int]] = []
    skipped = seven = period = False
    for m in _TIME_RANGE.finditer(text):
        spans.append(m.span())
        h1, m1, a1, h2, m2, a2 = m.groups()
        if m1 and a1 and not (m2 or a2):
            skipped = True               # "9:00 AM–1": a cut end (a selection that stopped inside the cell)
            continue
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
        n = _length(text)                # "1:30 PM | 2 hours", "1:30 PM | 2 hours 30 minutes"
        stop = ((datetime.combine(date.min, singles[0]) + timedelta(minutes=n)).time()
                if n and 30 <= n <= 360 else None)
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
    room_note: bool = False          # a room change on the row: no room is kept
    listed: list = field(default_factory=list)   # "15.401 and 15.414 finals cancelled": courses a list line doubts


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


_SECOND_DAY_AFTER = re.compile(r"\s*,?\s*(?:or|and|&|/|\+)\s*\d{1,2}(?:st|nd|rd|th)?\b(?![-:./\d])"
                               r"(?!\s*(?:[ap]\.?\s?m\b|am\b|pm\b|-|to\b|until\b|till\b|through\b))", re.I)
_SECOND_DAY_BEFORE = re.compile(r"(?<![\d/.:\-])\b\d{1,2}(?:st|nd|rd|th)?\s*(?:or|and|&|/|\+)\s*$", re.I)
# A room change on the row ("Room changed", "moved from E99-315", "Rooms may change"): the date stands, no room.
_ROOM_CHANGE = re.compile(r"\b(?:rooms?|locations?|venue)\s+(?:has\s+been\s+|have\s+been\s+|was\s+|were\s+|is\s+|are\s+)?"
                          r"(?:changed|changes?|moved|updated|relocated|switched)\b|\b(?:change\s+of|new)\s+(?:rooms?"
                          r"|location|venue)\b|\brelocated\b|\b(?:moved|changed|switched)\s+(?:from|out\s+of)\b"
                          r"|\brooms?\s+(?:may|might|could|will)\s+(?:change|be\s+changed)\b", re.I)
# A note under several rows about all of them ("Both exams above have been postponed").
_UP_NOTE = re.compile(r"\b(?:above|both|all\s+(?:of\s+)?(?:these|those|the|your|my)|these|those|each\s+of)\b", re.I)


_NOT_CHANGED = re.compile(r"\b(?:not|never|cannot|can't|won't|wasn't|weren't|haven't|hasn't|isn't|aren't)\s+(?:been\s+|be\s+)?"
                          r"(?:moved|rescheduled|changed|cancel\w*|postponed|relocated)\b"
                          r"|\b(?:moved|rescheduled|changed|cancel\w*|postponed)\s+exams?\s+(?:are|is|will\s+be)\s+"
                          r"(?:marked|shown|listed|highlighted|flagged|in)\b|\bquestions?\s+about\b|\bnothing\s+(?:has\s+)?(?:changed|moved)\b", re.I)


# A typed note on a course line with no date ("15.401 see email", "15.401 exam is off", "15.401 now online"):
# the earlier date may be stale, so it is not kept.
_TYPED_NOTE = re.compile(r"\b(?:no\s+longer|not\s+(?:on|at|in)|online|remote|virtual|zoom|take-?home|none|n/a|dropped|off"
                         r"|replac\w*|waived|scrapped|removed|cancel\w*|no\s+(?:final|exam)s?|new\s+(?:date|time|room|slot)s?"
                         r"|see\s+(?:the\s+|my\s+|your\s+)?(?:e-?mails?|announcements?|canvas|instructor|professor|prof|syllabus"
                         r"|note|post|below|message)|check\s+(?:your\s+|the\s+)?(?:e-?mails?|canvas|announcements?)"
                         r"|tb[adc]|updated?|updates|changes?)\b", re.I)


_NOT_FINAL_LINE = re.compile(r"\b(?:review|office\s+hours?|problem\s+sets?|p-?sets?|ps\s*\d+|lectures?|notes|recitations?"
                             r"|slides|homework|hw\s*\d*|practice|formula\s+sheet|sessions?|recordings?|readings?)\b", re.I)
# ... unless it says something about the final itself ("no in-person final, take-home handed out in recitation").
_FINAL_ITSELF = re.compile(r"(?<!practice\s)(?<!sample\s)(?<!mock\s)\b(?:final(?!\s+(?:review|project|paper|report"
                           r"|presentation|grades?)\b)|exam)\b|\btake-?home\b|\bin-?person\b", re.I)


def _changed(text: str) -> bool:
    """A line saying a final moved or was cancelled ("15.401 and 15.414 finals cancelled", "15.401 rescheduled"),
    not a policy ("exams may be postponed in case of snow"), a negation or a legend."""
    return bool(_CANCEL.search(text) or _CHANGE.search(text)) and not _cancel_policy(text) \
        and not _NOT_CHANGED.search(text)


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
        L = _Line(ln, [], False, False, True, False, False)  # "Your subjects: 15.401, 15.414 (Dec 14-18)": a list
        if _changed(ln):
            L.listed = list(mine)    # "15.401 and 15.414 finals cancelled", "... have been rescheduled"
        return L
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
        # "15.401 Mon 12/14 ... (15.414 is TBA)": whose date is it? "The finals for 15.401 and 15.414 have been
        # moved to Thursday": both changed.
        L.unsure = "listed" if _changed(ln) else "tba" if _TBA_WORD.search(ln) else "courses"   # "15.401 and 15.414: TBA"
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
    # "Date and time TBC", "Date & location tentative", "time & room TBA": every field named is unsure.
    joined: dict[str, str] = {}                                # field: "tba" or "hedge"
    for rx, how in ((_JOINED_TBA, "tba"), (_JOINED_HEDGE, "hedge")):
        for m in rx.finditer(own):
            for w in re.findall(r"[a-z]+", m.group(1).lower()):
                w = {"day": "date", "location": "room", "place": "room", "venue": "room", "building": "room"}.get(
                    w.rstrip("s"), w.rstrip("s"))
                if w in ("date", "time", "room"):
                    joined.setdefault(w, how)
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
    if _TBA_DATE.search(own) or joined.get("date") == "tba" or (_TBA.search(rest) and not real) or tba_before:
        L.unsure = "tba"                                        # "15.414 TBA (tentatively Tue 12/15)"
        return L
    if len(real) > 1 or any(h[4] for h in real):
        L.unsure = "dates:" + ", ".join(_day(h[2]) for h in real[:3])
        return L
    if not real:
        if _changed(own) or (_TYPED_NOTE.search(blank)
                                and not (_NOT_FINAL_LINE.search(blank) and not _FINAL_ITSELF.search(blank))):
            L.unsure = "listed"                                 # "15.401 rescheduled", "15.401 - moved, see email"
        return L                                                # no date on its line
    h = real[0]
    if _SECOND_DAY_AFTER.match(read, h[1]) or _SECOND_DAY_BEFORE.search(read[:h[0]]):
        L.unsure = "dates:" + _day(h[2]) + " or another day"   # "Dec 15 or 16", "15/16 Dec"
        return L
    if (_HEDGE.search(read[max(0, h[0] - 40):h[0]].rsplit("|", 1)[-1]) or _HEDGE_ROW.search(rest)
            or read[h[1]:].lstrip().startswith("?") or _date_change(rest)      # "... E51-345 (moved to Thu)"
            or joined.get("date") == "hedge"):
        L.unsure = "tentative:" + _day(h[2])                    # "(tentatively Tue Dec 15)", "Tue 12/15 (TBC)"
        return L
    if h[5]:
        L.unsure = "weekday:" + h[5]
        return L
    wd = {w.group(1).lower() for w in _WEEKDAY_WORD.finditer(_blank(read, [(h[0], h[1])]))}
    after = _WEEKDAY_AFTER.match(read, h[1])
    if after:
        wd.add(_wd(after.group(1)))                             # "12/16 Th", "Dec 16 (Th)"
    if wd and _WEEKDAYS[h[2].weekday()] not in wd:            # "Wed | Dec 14" (a Day column): last year's?
        L.unsure = "weekday:" + f"{sorted(wd)[0].title()} {h[2].month}/{h[2].day}"
        return L
    if wd - {_WEEKDAYS[h[2].weekday()]}:                      # "Tue 12/15/2026 (Wednesday)": moved?
        L.unsure = "tentative:" + _day(h[2])
        return L
    if not h[3]:
        return L                                                # outside exam week (+- MARGIN_DAYS)
    L.day = h[2]
    L.start, L.end, many = _times(blank)
    if many:
        L.unsure = "times"
    if _ROOM_CHANGE.search(own) or _HEDGE_ROOM.search(own) or joined.get("room") == "hedge":
        L.room_note = True           # "Room changed", "moved from E99-315", "Room subject to change": say so, keep none
    elif not _TBA_ROOM.search(own) and "room" not in joined:
        L.rooms = _rooms(blank)
    if _TBA_TIME.search(own) or "time" in joined:
        L.start = L.end = None
    return L


_HEADER_CELL = re.compile(r"^(?:subject|course|number|title|name|location|rooms?|date|day|time|times)$", re.I)
_SUBJECT_COLS = ("subject", "course", "number")
_DATE_COLS = ("date", "day")


_ROOM_LIST_CELL = re.compile(r"^\s*(?:" + _ROOM_MIT.pattern + r")(?:(?:\s*[,;/]\s*|\s+)(?:" + _ROOM_MIT.pattern
                             + r"))+\s*$")


def _room_list(text: str, rooms: list[str]) -> bool:
    """The row is a table row whose rooms all sit in one cell that holds nothing but those rooms and
    commas ("E51-315, E51-325, E51-335"), as the page lists a big class's rooms. A label, a note, an old
    or DAS room ("E51-345 (was E51-315)", "(DAS: 5-104)") or a room the reader does not know gives False."""
    if " | " not in text:
        return False
    cells = [c for c in text.split(" | ") if any(r in c for r in rooms)]
    if len(cells) != 1 or not _ROOM_LIST_CELL.match(cells[0]):
        return False
    return len(_ROOM_MIT.findall(cells[0])) == len(rooms)


_ROOMISH = re.compile(r"(?<![\w\-])[NEW]{0,2}\d{1,2}[A-Z]?-[A-Z]{0,2}\d{2,4}[A-Z]?(?![\w\-])")


_CHANGE_TARGET = re.compile(
    r"^.{0,40}?(?:\b(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\b|\b\d{1,2}/\d{1,2}\b|\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\b"
    r"|\b\d{1,2}:\d{2}\b|\b(?:morning|afternoon|evening|noon|day|date|time|week|earlier|later)\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d)", re.I)


def _date_change(text: str) -> bool:
    """A change note on the row's own line that may move its date or time ("(moved to Thursday)", "now at
    1:30 PM", "new time: 1:30pm"). A room change ("room changed from E51-315 to E51-345", "moved from
    E51-315") leaves the date: the reader then keeps no room."""
    for m in _CHANGE.finditer(text):
        w = m.group(0).lower()
        if _CHANGE_TARGET.match(text[m.end():].split(" | ")[0]):
            return True              # "relocated to Thursday", "moved to E51-345 on Wednesday", "New room and day:"
        if w in ("relocated", "new room", "new location", "now in"):
            continue
        if re.search(r"\b(?:room|rooms|location)\s*$", text[max(0, m.start() - 12):m.start()], re.I):
            continue
        if _ROOMISH.match(re.sub(r"^\s*(?:from|to|into)\s+", "", text[m.end():m.end() + 30], flags=re.I).lstrip()):
            continue
        return True
    return False


_ROOM_JOIN = re.compile(r"\s*(?:[,+&/;]|\band\b|\bor\b|\()\s*", re.I)
_ROOM_JOIN_BEFORE = re.compile(r"(\S+)\s*(?:[,+&/;]|\band|\bor)\s*$", re.I)
_MONTH_WORD = re.compile(r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?$", re.I)


def _benign(tok: str, rooms: list[str]) -> bool:
    """A word next to a room that is not another room: a room the reader knows, a day, a date, a time, a
    lowercase word ("(expected 3 hours)"). A name ("Kresge", "Walker", "Lobby"), a number or a group of
    names ("A-L") is not."""
    t = tok.strip("()[]{},;:.!?\"'")
    if re.fullmatch(r"[A-Za-z]{1,2}\s*-\s*[A-Za-z]{1,2}", t):
        return False                 # "(A-L)": a split by last name
    return (not t or bool(re.fullmatch(r"[a-z][a-z'\-]*|(?:[ap]\.?m\.?|noon|midnight|tba|tbd)", t, re.I) and
                          (t[0].islower() or re.fullmatch(r"[ap]\.?m\.?|noon|midnight|tba|tbd", t, re.I)))
            or t.upper() in (r.upper() for r in rooms) or bool(_ROOM_MIT.fullmatch(t))
            or bool(_WEEKDAY_WORD.fullmatch(t)) or bool(_MONTH_WORD.match(t)) or bool(re.match(r"\d{1,2}[/:.]\d", t))
            or bool(_TIME_ONE.fullmatch(t)) or bool(_SUBJ.fullmatch(t.upper())) or bool(_FIELD_WORD.fullmatch(t)))


def _unknown_room(text: str, rooms: list[str], week: Optional[ExamWeek] = None) -> bool:
    """The room comes with something the reader does not know: in a table row, its cell holds more than
    rooms ("32-123, 32-G449", "E51-345 (A-L), Walker (M-Z)", "10-250, Kresge", "E51-345, Lobby 7"); on a
    typed line, a word joined to it that is not a room, day, date or time ("10-250 and Kresge")."""
    if any(re.search(re.escape(r) + r"\s*\?", text) for r in rooms):
        return True                  # "10-250?"
    if " | " not in text:
        for r in rooms:
            for m in re.finditer(re.escape(r), text):
                after = text[m.end():]
                j = _ROOM_JOIN.match(after)
                if j and after[j.end():].split() and not _benign(after[j.end():].split()[0], rooms):
                    return True
                b = _ROOM_JOIN_BEFORE.search(text[:m.start()])
                if b and not _benign(b.group(1), rooms):
                    return True
        return False
    for c in text.split(" | "):
        if any(r in c for r in rooms):
            rest = c
            if week is not None:
                rest = _blank(rest, [(h[0], h[1]) for h in _date_hits(rest, week)])
            for r in sorted(rooms, key=len, reverse=True):
                rest = re.sub(re.escape(r), " ", rest, flags=re.I)
            for pat in (_ROOM_NAMED, _TIME_RANGE, _TIME_ONE, _WEEKDAY_WORD, _ZONE, _FIELD_WORD):
                rest = pat.sub(" ", rest)
            if re.search(r"[A-Za-z0-9]", rest):
                return True
    return False


def _subject_cell(cell: str) -> bool:
    """A table cell holding one subject number and nothing else ("15.401", "6.1200J/18.062J")."""
    c = cell.strip()
    m = _SUBJ.match(c)
    return bool(m) and len(c) <= 24 and bool(re.fullmatch(r"J?(?:/\S+)?", c[m.end():]))


def _has_date(cell: str) -> bool:
    return any(pat.search(cell) for pat, _ in _DATE_PATTERNS)


def _regroup_cells(lines: list[str]) -> list[str]:
    """finalexams.mit.edu copied with each table cell on its own line: under the page's column header, one
    name per line ("Subject", "Title", "Location", "Date", "Time"), each run of that many lines becomes one
    table row (cells joined by " | ", as a copied tab would be), as long as the run starts with a subject number, has a date in the date column and
    no other subject number. The first run that does not fit (a missing or split cell) ends it, and the
    lines from there are read as they are (nothing is guessed)."""
    out: list[str] = []
    i, n = 0, len(lines)
    while i < n:
        j = i
        while j < n and j - i < 7 and _HEADER_CELL.match(lines[j]):
            j += 1
        cols = [c.strip().lower() for c in lines[i:j]]
        if not (3 <= len(cols) <= 6 and any(c in _SUBJECT_COLS for c in cols) and any(c in _DATE_COLS for c in cols)):
            out.extend(lines[i:max(j, i + 1)])
            i = max(j, i + 1)
            continue
        k = len(cols)
        si = next(x for x, c in enumerate(cols) if c in _SUBJECT_COLS)
        di = next(x for x, c in enumerate(cols) if c in _DATE_COLS)
        ti = next((x for x, c in enumerate(cols) if c in ("time", "times")), None)
        li = next((x for x, c in enumerate(cols) if c in ("location", "room", "rooms")), None)
        out.append(" | ".join(lines[i:j]))
        i = j
        while i + k <= n:
            cells = lines[i:i + k]
            if (any("|" in c or _HEADER_CELL.match(c) for c in cells) or not _subject_cell(cells[si])
                    or not (_has_date(cells[di]) or _TBA.search(cells[di]))
                    or any(_subject_cell(c) for x, c in enumerate(cells) if x != si)
                    or (ti is not None and not (_TIME_RANGE.search(cells[ti]) or _CELL_TIME.match(cells[ti])
                                                or _TBA.search(cells[ti])))
                    or (ti is not None and _has_date(cells[ti]))
                    or (li is not None and not (_rooms(cells[li]) or _TBA.search(cells[li])))):
                break                    # a missing cell: the next line ("Last updated 4:15 PM") is not its time
            out.append(" | ".join(cells))
            i += k
    return out


def csv_text(data: bytes) -> str:
    return csv_rows(data)[0]


def csv_rows(data: bytes) -> tuple[str, bool]:
    """The CSV file from the page's Download CSV button, as tab-separated rows for `read_paste` (a cell's
    line breaks become spaces). UTF-8 (with or without BOM), else cp1252 (an Excel re-save); a file over
    MAX_CSV_BYTES is cut at its last whole line, and rows stop before MAX_PASTE characters (never a cut row).
    A record whose cell count is not the table's (an unbalanced quote that swallowed the next rows) keeps
    only its first cell, so its course is reported instead of read. Unparsable data gives ""."""
    raw = bytes(data or b"")
    cut = len(raw) > MAX_CSV_BYTES
    if cut:
        raw = raw[:MAX_CSV_BYTES].rsplit(b"\n", 1)[0]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        try:
            dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        records = []
        sep = getattr(dialect, "delimiter", ",")
        for row in csv.reader(io.StringIO(text), dialect):
            if any(c.strip() for c in row):
                if len(records) >= MAX_LINES:
                    cut = True               # a record past the limit (a file of exactly MAX_LINES is whole)
                    break
                # a cell holding a line break and a separator swallowed the next row (an unbalanced quote)
                merged = any("\n" in c and sep in c for c in row)
                records.append([" ".join(c.split()) for c in row] + ([""] if merged else []))
    except (csv.Error, ValueError):
        return "", False
    widths = Counter(len(r) for r in records if len(r) > 1)
    width = widths.most_common(1)[0][0] if widths else 1        # the table's width (a title line has one cell)
    rows: list[str] = []
    size = 0
    for r in records:
        line = r[0] if len(r) == 1 else "\t".join(r) if len(r) == width else r[0] + "\t(unreadable row)"
        size += len(line) + 1
        if size > MAX_PASTE:
            cut = True
            break
        rows.append(line)
    return "\n".join(rows), cut


_BARE_NUMBER_CELL = re.compile(r"(?:^|\|)\s*\d{1,3}(?:[.,]\d+)?\s*(?=\||$)")
_END_WORD = re.compile(r"\b(?:end(?:s|ing)?|until|till|through|duration|length|lasts?|lasting)\b", re.I)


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
    cut = raw[:MAX_PASTE]
    if res.truncated and "\n" in cut:
        cut = cut.rsplit("\n", 1)[0]        # never a cut row ("1:30 PM–4:" would read as 1:30pm–4pm)
    lines = [" ".join(_expand_rooms(_NOON.sub("12:00 PM", ln.translate(_DASHES))).split()) for ln in cut.splitlines()]
    lines = _regroup_cells([ln for ln in lines if ln.strip(" |•·*-")][:MAX_LINES])
    if not lines or not pats:
        return res
    other_subjects: set[str] = set()
    rec = [_line(ln, pats, week, other_subjects) for ln in lines]
    res.others = len(other_subjects)
    n = len(rec)

    def starts_row(M: _Line) -> bool:
        first = M.text.split(" | ")[0].strip(" •·*-")
        return bool(_SUBJ.match(first.upper()) or any(p.match(first) for _, _, p in pats)
                    or _GENERIC_NUMBER.match(first))

    def around(i: int) -> tuple[bool, bool]:
        """(a line right under row i, before the next row, has a date, time, room or TBA that is not general
        page text or a group label, "Note: room changed to 10-250" included; a line near row i has a date)."""
        below = near_date = False
        for j in range(i + 1, min(n, i + 5)):
            M = rec[j]
            if M.subject and (starts_row(M) or not _CHANGE.search(M.text) or _cancel_policy(M.text)):
                break                    # the next row (a note naming another subject still counts as a note)
            if M.subject:
                below = True             # "This exam has been moved to 10-250, together with 15.402."
                continue
            if (not M.chatter and not M.period and M.fields) or M.change:
                below = True
                near_date |= M.dated
        for j in range(i - 1, max(-1, i - 4), -1):
            M = rec[j]
            if M.subject:
                break
            near_date |= not M.prose and M.dated
        return below, near_date

    def near_days(i: int) -> set:
        """The dates on row i's line and the lines around it (not page text): an unread layout that gives
        a course another date than the one kept must not keep the old one."""
        out = {h[2] for h in _date_hits(rec[i].text, week) if not h[6]}
        for span in (range(i + 1, min(n, i + 5)), range(i - 1, max(-1, i - 4), -1)):
            for j in span:
                M = rec[j]
                if M.subject and (j < i or starts_row(M)):
                    break                # the next or the previous row
                if not M.prose and not M.chatter:
                    out |= {h[2] for h in _date_hits(M.text, week) if not h[6] and not h[4]}
        return out

    # "Cancelled" on a line of its own: a heading over the rows that follow ("The following final exams have
    # been cancelled:", "Postponed exams"), or a note on the row right above it ("This exam has been cancelled.").
    cancelled: set[int] = set()
    noted_up: set[int] = set()           # rows a change note further down points back at
    cancel_from = n
    last_row = None
    for j, M in enumerate(rec):
        if M.subject:
            last_row = j
            continue
        if (_UP_NOTE.search(M.text) and (_CANCEL.search(M.text) or _CHANGE.search(M.text))
                and not _cancel_policy(M.text) and not M.text.rstrip().endswith(":")):
            for i in range(j):           # "Both exams above have been postponed", "The exams listed above moved"
                if rec[i].subject:
                    (cancelled if _CANCEL.search(M.text) else noted_up).add(i)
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
        for cid, s in L.listed:
            found.setdefault(cid, []).append((None, None, None, [], s, "listed", False, False, L.text, False))
        if not L.mine:
            continue
        below, near_date = around(i)
        why = L.unsure or ("cancelled" if i > cancel_from or i in cancelled else "")
        if not why and ((below and L.day is not None) or i in noted_up):
            why = "below"
        if not why and L.day is None and near_date:
            why = "elsewhere"
        for cid, s in L.mine:
            meeting = bool(_MEETING.search(L.text)) and not _EXAM_WORD.search(L.text) and not _CHANGE.search(L.text)
            found.setdefault(cid, []).append((L.day, L.start, L.end, list(L.rooms), s, why, L.fields, meeting, L.text,
                                              L.room_note, i))

    tz = ZoneInfo(MIT_TZ)
    res.mentioned = set(found)
    for cid, rows in found.items():
        label = rows[0][4]
        type_it = f"type it as one line with your own date, time and room, like {label} Mon 12/14 9am-12pm E51-345"
        blocking = [r for r in rows if r[5] and r[5] != "times"]
        dated = [r for r in rows if r[0] is not None and not r[5]] + [r for r in rows if r[5] == "times"]
        if blocking:
            if (any(r[5].partition(":")[0] not in ("elsewhere", "courses", "before") for r in blocking)
                    or any(_tba_under(rec, r[10]) for r in blocking if len(r) > 10)):
                res.doubted.add(cid)     # TBA, tentative, moved, cancelled, two dates, another weekday
            else:                        # a layout the reader can't use: the dates next to it, to compare
                res.near[cid] = set().union(*(near_days(r[10]) for r in blocking if len(r) > 10))
            why = blocking[0][5]
            kind, _, detail = why.partition(":")
            res.problems.append(
                f"{label}: {detail} is not that weekday in {week.first.year}: is it last year's schedule? Check "
                f"finalexams.mit.edu" if kind == "weekday"
                else f"{label}: no exam-week date yet (TBA)" if kind == "tba"
                else f"{label}: several dates are on its line ({detail}): check it on finalexams.mit.edu" if kind == "dates"
                else f"{label}: a line right under it was not read (a second room, time or date?): check it on "
                     f"finalexams.mit.edu, or {type_it}" if kind == "below"
                else f"{label}: its date is not on its own line: upload the page's CSV (Download CSV), or {type_it}"
                if kind == "elsewhere"
                else f"{label}: another of your courses is on the same line: type one line per course, like "
                     f"{label} Mon 12/14 9am-12pm E51-345" if kind == "courses"
                else f"{label}: its date looks tentative or old ({detail}): check it on finalexams.mit.edu"
                if kind == "tentative"
                else f"{label}: marked cancelled or postponed: check it on finalexams.mit.edu" if kind == "cancelled"
                else f"{label}: a line says it was cancelled or moved: check it on finalexams.mit.edu" if kind == "listed"
                else f"{label}: its row has a footnote mark: check the note on finalexams.mit.edu, or {type_it}"
                if kind == "mark"
                else f"{label}: could not tell which date in the paste is its own: check it on finalexams.mit.edu, "
                     f"or {type_it}")
            continue
        if not dated:
            if (any(_date_hits(r[8], week) for r in rows) or any(_tba_under(rec, r[10]) for r in rows if len(r) > 10)
                    or any(r[8].count(" | ") >= 2 or "(unreadable row)" in r[8] for r in rows)
                    or any(_when_words(r[8]) for r in rows)):
                # a date off exam week ("Tue 1/12/2027"), "TBA" under its row, a page or CSV row with an empty
                # Date cell or one the CSV reader could not use, or a typed weekday or time with no date
                # ("15.401 Thu 9am-12pm"): moved?
                res.doubted.add(cid)
            res.problems.append(f"{label}: no exam-week date next to it")
            continue
        if any(r[0] is None and r[6] and not r[7] for r in rows):    # "Note: 15.401 room changed to 10-250"
            res.doubted.add(cid)
            res.problems.append(f"{label}: another line names it with a room, time or date that was not read: "
                                f"check it on finalexams.mit.edu, or {type_it}")
            continue
        d, s = dated[0][0], dated[0][4]
        other_days = sorted({r[0] for r in dated if r[0] != d})
        if other_days:
            res.doubted.add(cid)
            res.problems.append(f"{s}: two dates found ({', '.join(_day(x) for x in [d] + other_days)}): check "
                                f"yours on finalexams.mit.edu, or {type_it}")
            continue
        same = [r for r in dated if r[0] == d]
        many_times = any(r[5] == "times" for r in same)
        starts = {r[1] for r in same if r[1] is not None}
        rooms = {r.upper(): r for row in same for r in row[3]}
        start, end = next(((r[1], r[2]) for r in same if r[1] is not None), (None, None))
        # Several rooms on the row's own line ("E51-315, E51-325, E51-335"): the page lists every room of a
        # big class; all are kept (the student's is one of them). Rooms from different lines: reported.
        listed = len(same) == 1 and 1 < len(rooms) <= MAX_ROOMS and _room_list(same[0][8], same[0][3])
        unknown = any(_unknown_room(r[8], r[3], week) for r in same if r[3])   # "32-123, 32-G449", "10-250, Kresge"
        room = ", ".join(rooms.values()) if not unknown and (len(rooms) == 1 or listed) else ""
        if len(starts) > 1 or many_times:
            start = end = None
        several = " and ".join(w for w, many in (("times", len(starts) > 1 or many_times),
                                                 ("rooms", (len(rooms) > 1 and not listed) or unknown)) if many)
        if several:
            res.problems.append(f"{s}: several {several} are listed for it ({_day(d)}): check yours on "
                                f"finalexams.mit.edu")
        elif any(r[9] for r in same):
            room = ""
            res.problems.append(f"{s}: its room changed or may change ({_day(d)}): check yours on finalexams.mit.edu")
        if start is not None and end is None and not any(_ANN_LENGTH_WORD.search(_OFFICE_HOURS.sub(" ", r[8]))
                                                         or _BARE_NUMBER_CELL.search(r[8]) or _END_WORD.search(r[8])
                                                         for r in same):
            end = next((b for a, b in PERIODS if a == start), None)   # no length on the row ("two hours" is one)
        start_local = datetime.combine(d, start or PERIODS[0][0], tz)   # no time read: the first period
        end_utc = (datetime.combine(d, end, tz).astimezone(timezone.utc) if start is not None and end is not None
                   else None)
        note = "" if week.first <= d <= week.last else "outside exam week: check it"
        res.finals.append(Final(cid, s, start_local.astimezone(timezone.utc), end_utc, start is not None,
                                room, note))
    res.finals.sort(key=lambda f: f.start_utc)
    res.finals = res.finals[:MAX_FINALS]
    return res


def _when_words(text: str) -> bool:
    """A weekday or a time on a line with no date ("15.401 Thu 9am-12pm", "15.401 is Thursday now")."""
    t = re.sub(r"(?<![\w.])\d{1,2}\.\d{2,4}[A-Z]?J?\b", " ", text)
    return bool(_WEEKDAY_WORD.search(t)) or _times(t)[0] is not None


def _tba_under(rec: list, i: int) -> bool:
    """A TBA, cancel or change line within the few lines under row `i`, before the next row."""
    for L in rec[i + 1:i + 5]:
        if L.subject:
            return False
        if _TBA_WORD.search(L.text) or _changed(L.text):
            return True
    return False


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
        if (room and not rooms_ok(room)) or cid in seen or (courses is not None and cid not in courses):
            continue
        seen.add(cid)
        bits = int(note) if isinstance(note, (int, bool)) else int(bool(note))
        out.append(Final(cid, subject, start, end, bool(known), room, "outside exam week: check it" if bits & 1 else "",
                         bool(bits & RECHECK_BIT)))
    return out


def disagree(a: Final, b: Final) -> bool:
    """Two finals of one course on different days, or starting at different times when both are known
    (an end is not compared: one source may give only the start, the other fills the Registrar's period)."""
    if a.day() != b.day():
        return True
    return a.time_known and b.time_known and a.start_utc != b.start_utc


def rooms_ok(room: str) -> bool:
    """A kept room: one room ("E51-345"), or up to MAX_ROOMS rooms listed as "E51-315, E51-325"."""
    parts = str(room).split(", ")
    return len(parts) <= MAX_ROOMS and all(_ROOM_SAFE.match(p) for p in parts)


def room_text(room: str) -> str:
    """"room E51-345", or "rooms E51-315, E51-325 (yours is one of them)"."""
    if ", " in room:
        return f"rooms {room} (yours is one of them)"
    return f"room {room}" if room else ""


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


def item_for(f: Final, course: Course, tzname: Optional[str] = None, announced: str = "") -> Item:
    """The final as a plan item: an exam with the Registrar's time, ranked and exported like any exam.
    With no time read, it is due at the end of its day in the student's time zone (`tzname`), so every
    view and the calendar file show that day. `announced` ("Wed 12/9"): read from a course announcement
    posted that day, not from the student's paste."""
    flags = [f"day:{f.day().isoformat()}"] + ([f"room:{f.room}"] if f.room else [])
    if announced:
        flags.append("final_from:" + announced)
    if f.end_utc:
        flags.append(f"ends:{f.end_utc.isoformat()}")
    if f.note:
        flags.append("final_note:" + f.note)
    if f.recheck:
        flags.append("final_recheck:" + RECHECK_TEXT)
    return Item(
        id=f"{ID_PREFIX}{course.id}", course_id=course.id, course_name=course.name,
        title="Final exam" + (f" ({f.room.count(', ') + 1} rooms)" if ", " in f.room else f" ({f.room})" if f.room
                              else ""), kind="exam", source=SOURCE,
        due_utc=f.cutoff(tzname),
        time_known=f.time_known, points=None, status="open", url=None,
        description=(f"From a course announcement posted {announced}: {when_text(f)}. Not from the MIT final exam "
                     f"schedule: check it on finalexams.mit.edu." if announced
                     else f"From your MIT final exam schedule (finalexams.mit.edu), as you pasted it: {when_text(f)}"
                     + (f", {room_text(f.room)}" if f.room else "") + "."),
        flags=flags)


RECHECK_BIT = 2
RECHECK_TEXT = "your later paste named it but could not be read"


def is_final_item(it: Item) -> bool:
    return getattr(it, "source", "") == SOURCE


def flag_value(it: Item, name: str) -> str:
    """The value of a "name:value" flag ("room", "ends"), or ""."""
    for f in getattr(it, "flags", None) or []:
        if str(f).startswith(name + ":"):
            return str(f)[len(name) + 1:]
    return ""


_ANN_FINAL = re.compile(r"\bfinal\s+exam(?:ination)?s?\b", re.I)
# A post about something else than the final itself ("Final Exam Review Session", "Make-up final exam").
_ANN_OTHER_WORDS = (r"(?:review|practice|mock|sample|past|previous|make-?up|conflict|das|alternate|alternative"
                    r"|accommodations?|prep\w*|study|q\s*&\s*a|help|office hours?|tutorials?|recitations?)")
_ANN_OTHER_TITLE = re.compile(r"\bfinal\s+exam\w*\s+(?:\w+\s+)?" + _ANN_OTHER_WORDS + r"\b|\b" + _ANN_OTHER_WORDS
                              + r"\s+(?:\w+\s+)?(?:for\s+(?:the\s+)?)?final\s+exam", re.I)
# A sentence about something else than the final's own date: a review, a practice exam, homework, a due
# date, accommodations, another event of exam week.
_ANN_OTHER = re.compile(r"\b(?:review|practice|mock|sample|past|previous|last year|homework|hw\d*|problem sets?"
                        r"|psets?|assignments?|submit\w*|submissions?|uploads?|due|deadline|office hours?|recitations?"
                        r"|study|prep\w*|q\s*&\s*a|help|sessions?|tutorials?|drop-?in|accommodations?|das|conflicts?"
                        r"|make-?up|alternate|alternative|extensions?|grades?|graded|scores?|results?|returned"
                        r"|solutions?|released?|posted|survey|evaluations?|project|paper|presentation|quiz(?:zes)?"
                        r"|class(?:es)?|lectures?|break|vacation|holidays?|other)\b", re.I)
# Doubt on a dated sentence: a change, a cancellation, TBA, a hedge, a negation, a condition, a question,
# another section, a window of days rather than the day.
_ANN_DOUBT = re.compile(_CHANGE.pattern + r"|" + _CANCEL.pattern + r"|" + _TBA_WORD.pattern + r"|\b" + _HEDGE_WORDS
                        + r"|\b(?:was|originally|previously|formerly|old|new|now|probably|likely|maybe|possibly"
                        r"|perhaps|might|may|could|expected|hope(?:fully)?|plan(?:ned|ning)?|not|never|no|unlike|if"
                        r"|unless|except|stay tuned|announced later|week of|finals? week|exam (?:period|week)|starts?"
                        r"|begins?|between|sections?|groups?|cohorts?|[RL]\d{2}|last names?|surnames?)\b|n't\b|\?", re.I)
# Doubt anywhere about the final, dated or not: "The final exam is postponed; a new date will follow."
_ANN_STRONG = re.compile(_CHANGE.pattern + r"|" + _CANCEL.pattern + r"|" + _TBA_WORD.pattern
                         + r"|\b(?:no (?:in-person )?final|not yet|stay tuned|announced later"
                         r"|will be (?:announced|shared|posted|confirmed|scheduled))\b", re.I)
_ANN_LABEL = re.compile(r"^\W*(?:date|day|when)\s*:", re.I)
_ANN_TIME_LINE = re.compile(r"^\W*(?:start(?:ing)?\s+)?time\s*:|^\W*starts?\s*:", re.I)
_ANN_ANY_LABEL = re.compile(r"^\W*[A-Za-z]+(?:\s+[A-Za-z]+)?\s*:")
_ANN_DEADLINE = re.compile(r"\b(?:by|before|until|till?|no later than|arriv\w*|doors?|upload\w*|submit\w*"
                           r"|check(?:\s*-?\s*)ins?|starting|end\w*|finish\w*|wrap\w*|conclud\w*|over|done|seated|seats?"
                           r"|be there|show up|open(?:s|ing)?\s+at|after|entry|enter\w*|latest|clos\w*)\b", re.I)
_ANN_OTHER_ZONE = re.compile(r"\b(?:P[SD]?T|C[SD]?T|M[SD]?T|GMT|UTC|BST|CET|CEST|IST)\b|UTC\s*[+-]\s*\d"
                             r"|(?i:\b(?:pacific|central|mountain|uk time|london|paris|beijing|tokyo)\b)")
_ANN_TIME_GAP = re.compile(r"^[\s,;:\-]*(?:(?:at|from|@)\s*)?$", re.I)
MAX_ANNOUNCEMENT_CHARS = 12_000
# Rounds 9-10 (Dec 10): a whitelist. A date counts only on one of three shapes, written the way MIT teaching
# teams write them, and anything else in the post that dates, times, moves or doubts the final, or names a
# section, cohort or another subject, makes it unclear.
#   "(As a reminder,) our/the final exam is (scheduled for / held on) Tuesday, December 15, 1:30-4:30 PM."
#   "Final exam: Tuesday, December 15, 1:30-4:30 PM"
#   "The final exam (for 15.401) is scheduled for:" / "will be held:" then "Date:", "Time:", "Location:" lines.
_ANN_LEAD = (r"(?:(?:as\s+a\s+(?:friendly\s+|quick\s+)?reminder|(?:a\s+|just\s+a\s+|quick\s+|friendly\s+)?reminder"
             r"|please\s+note|note)\s*(?:that\s*)?[,:\-]?\s*)?")
_ANN_SUBJECT = (r"(?:our|the|your)\s+(?:(?:in-?\s?person|written|closed-book|open-book)\s+)?final\s+exam(?:ination)?"
                r"(?:\s+for\s+(?:this\s+(?:course|class)|\d{1,2}\.[0-9A-Z]{2,4}J?|[A-Z]{2,4}\s?\d{3}[A-Z]?))?")
_ANN_VERB = (r"\s+(?:is|will\s+be|has\s+been|will\s+take\s+place|takes\s+place)\b"
             r"(?:\s+(?:scheduled|held|set|taking\s+place))?(?:\s+(?:for|on))?")
_ANN_TEMPLATE = re.compile(r"^\W*" + _ANN_LEAD + _ANN_SUBJECT + _ANN_VERB + r"\s*:?\s*(?:date\s*:\s*)?", re.I)
_ANN_HEADER = re.compile(r"^\W*" + _ANN_LEAD + _ANN_SUBJECT + _ANN_VERB + r"(?:\s+as\s+follows)?\s*:\W*$", re.I)
_ANN_LABEL_FINAL = re.compile(r"^\W*(?:(?:our|the)\s+)?final\s+exam(?:ination)?(?:\s+(?:date|day|date\s+and\s+time))?"
                              r"\s*:\s*", re.I)
_ANN_BLOCK_LABEL = re.compile(r"^\W*(?:date|day|when|time|start(?:\s+time)?|location|locations|rooms?|where|place|venue"
                              r"|format|duration|length)\W*:", re.I)
_ANN_USED_LABEL = re.compile(r"^\W*(?:date|day|when|time|location|locations|rooms?|where|place|venue)\W*:", re.I)
_ANN_GAP = re.compile(r"^[\s,]*(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?)?[\s,]*$", re.I)
# The final itself named ("our final", "the final exam", "Fall 2026 final exam"), not a past or practice
# one ("Final Exam 2024", "practice final exam").
_ANN_NOT_EXAM = (r"(?!\s+(?:exam|projects?|papers?|presentations?|reviews?|reports?|grades?|submissions?|deliverables?"
                 r"|class(?:es)?|lectures?|sessions?|weeks?|versions?|drafts?|rounds?|pitch(?:es)?|cases?|assignments?"
                 r"|homeworks?|problems?|quiz(?:zes)?|answers?|scores?|days?|stretch|push|chapters?|slides?|modules?"
                 r"|reminders?|thoughts|words|notes|steps|calls?|marks?|results?|memos?|essays?|deadlines?|due|lap"
                 r"|exercises?|sets?|teams?|groups?|office\s+hours?|recitations?|meetings?|surveys?|evaluations?"
                 r"|write-?ups?|portfolios?|posters?|demos?|showcases?|grading)\b)")
_ANN_MENTION = re.compile(r"\bfinal\s+exam(?:ination)?s?\b|\bno\s+(?:in-?\s?person\s+|written\s+)?final\b"
                          r"|\b(?:our|the|your)\s+final\b" + _ANN_NOT_EXAM +
                          r"|\b(?:our|the|your)\s+(?:\d{1,2}\.\d{2,4}[A-Z]?\s+|[A-Z][\w&]*(?:\s+[A-Z][\w&]*){0,2}\s+)final\b"
                          + _ANN_NOT_EXAM +
                          r"|\b\d{1,2}\.\d{2,4}[A-Z]?\s+final\b" + _ANN_NOT_EXAM +
                          r"|^\W*final\b" + _ANN_NOT_EXAM + r"(?!\s+(?:of|for|in|on|and)\b)", re.I)
_ANN_PAST = re.compile(r"\b(?:practice|past|sample|mock|previous|prior|old|last\s+year'?s?|make-?up|alternate)\s+$", re.I)
_ANN_YEAR_BEFORE = re.compile(r"\b(20\d\d)\s+(?:\w+\s+)?$")
_ANN_AFTER = re.compile(r"\s*(?:(20\d\d)\b|#\s?\d|\d{1,2}\b(?![:/.]|\s*(?:[ap]\.?m|hours?|hrs?|h\b|min)))", re.I)
_ANN_EXAM = re.compile(r"\bexam(?:ination)?s?\b", re.I)
# "final exam review session", "review session for the final exam": a mention of something else (claims.mentions).
_ANN_FINAL_NP = (r"(?:the\s+|our\s+|your\s+)?(?:\d{1,2}\.\d{2,4}[A-Z]?\s+|[A-Z][\w&]*(?:\s+[A-Z][\w&]*){0,2}\s+)?"
                 r"(?:final(?:\s+exam\w*)?|exam\w*)")
_ANN_OTHER_DIRECT = re.compile(r"\b(?:final\s+)?exam\w*\s+" + _ANN_OTHER_WORDS + r"\b(?:\s+sessions?)?|\b" + _ANN_OTHER_WORDS
                               + r"(?:\s+sessions?)?\s+(?:for|before|of|on|ahead\s+of|after)\s+" + _ANN_FINAL_NP + r"\b",
                               re.I)
# Doubt anywhere in a post about the final, dated or not: it then gives no date, and older posts are not read.
_EXAM_NP = (r"(?:(?:the|our|your|this|a|an|any)\s+)?(?:(?:in-?\s?person|written|sit-down|final|\d{1,2}\.\d{2,4}[A-Z]?)\s+)*"
            r"(?:final|exam(?:ination)?)s?")
# "The new date will be posted" doubts the date; "Solutions / exam instructions / your room will be posted" does not.
_DATE_THING = (r"(?:(?:date|dates|day|time|times|timing|schedule)\s*(?:,|/|&|and)\s*(?:the\s+|exam\s+)?\w+\s+"
               r"|(?:date|dates|day|time|times|timing|schedule|it|final|exam)\s+)")   # "date and room will be posted"
# "Ignore the date on the cover page / the old practice exam": a document, not a retraction of a post.
_IGNORE_DOC = (r"(?!\s+(?:limits?|allowed|allowance|zones?)\b)"
               r"(?!(?![^.;!?]{0,60}(?<!last\syear's\s)(?<!last\syears\s)(?<!last\syear\s)\bsyllabus\b)(?:\s*(?:,|and|&|/)\s*(?:the\s+)?(?:date|time|day|room|location|schedule|instructions)s?)*"
               r"(?:\s+(?:printed|shown|listed|written|given|stated|used))?\s+(?:on|in|of|at|from|for)\s+"
               r"(?:the\s+(?:top|front|bottom|first\s+page)\s+of\s+)?(?:(?:the|this|that|our|your|my|an?|old|previous"
               r"|last\s+year'?s)\s+)*(?:\w+\s+)?(?:cover|front\s+page|formula|practice|sample|past\s+exams?|header"
               r"|last\s+year'?s)\b)")
# "will not be rescheduling", "cannot postpone", "has not been rescheduled": not a change.
_NOT_NEG = (r"(?<!not\s)(?<!not\sbe\s)(?<!n't\sbe\s)(?<!not\sbeen\s)(?<!n't\sbeen\s)(?<!never\s)(?<!cannot\s)"
            r"(?<!n't\s)(?<!no\s)(?<!unable\sto\s)")
# "Final exam rescheduling requests must go through S3": a policy, not a move.
_NOT_POLICY = (r"(?![^.;!?]*\b(?:must|should|only|requir\w*|requests?|polic\w+|forms?|s3|student\s+support|petition\w*"
               r"|go(?:es)?\s+through|through\s+s3|handled|contact\w*|eligib\w*|apply|applications?"
               r"|not|cannot|never|impossible|unless|except\w*)\b)")
# A retraction of an earlier post: never "about something else".
_SELF_POST = ""
# "If you already sent your DAS letter, please ignore this email", "You can ignore this message if ...": about the
# reader's own task. The phrase is taken out and the rest of the sentence is read as usual ("If you already saw
# that the final moved to Dec 17, please ignore this reminder" still moves it). An unconditional "Please
# disregard this announcement" stays: it retracts the post.
_SELF_IGNORE = re.compile(r"(?:please\s+)?(?:just\s+)?(?:feel\s+free\s+to\s+)?(?:(?:can|may|could)\s+(?:safely\s+|just\s+|simply\s+)?)?"
                          r"(?:disregard|ignore)(?:\s+this\s+(?:e-?mail|message|post|announcement|note|reminder)\b|(?=\W*$))",
                          re.I)
# "Not affected? Please ignore this email.": the question is the condition.
_SELF_IGNORE_ALONE = re.compile(r"^\W*(?:please\s+)?(?:just\s+)?(?:disregard|ignore)(?:\s+this\s+(?:e-?mail|message|post"
                                r"|announcement|note|reminder))?\W*$", re.I)
_SELF_IGNORE_COND = re.compile(r"\b(?:if\s+you|in\s+case\s+you|once\s+you|students\s+who|those\s+(?:of\s+you\s+)?who"
                               r"|anyone\s+who|if\s+(?:this|it|that)\s+(?:does\s+not|doesn'?t|is\s+not|isn'?t)"
                               r"|(?:does\s+not|doesn'?t)\s+apply|not\s+affected|if\s+not\s+applicable|auditors?|listeners?)\b", re.I)
_SELF_IGNORE_IF_AFTER = re.compile(r"\s+(?:if\s+(?:you|it|this|that)\b|unless\b)", re.I)
_SENT_IN_ERROR = re.compile(r"\b(?:in\s+error|by\s+(?:mistake|accident)|accidentally|mistakenly"
                            r"|(?:to|for)\s+the\s+wrong\s+(?:class|course|section|group|list|people))\b", re.I)


def _drop_self_ignore(sent: str) -> str:
    if _SENT_IN_ERROR.search(sent):
        return sent                  # "If you got this by email, please disregard this message: it was sent in error."
    out = sent
    for m in reversed(list(_SELF_IGNORE.finditer(sent))):
        if _SELF_IGNORE_COND.search(sent[:m.start()]) or _SELF_IGNORE_IF_AFTER.match(sent, m.end()):
            out = out[:m.start()] + " " + out[m.end():]      # "if you ..." stays: "if you are in the LGO section"
    return out


_ANN_RETRACT = re.compile(r"\b(?:disregard|ignore)\w*" + _SELF_POST +
                          r"\s+(?:(?:the|my|our|that|this|any|previous|earlier|prior|last|above"
                          r"|old|original|final|exam)\s+){0,4}(?:date|time|day|post|announcement|e-?mail|message|schedule)s?\b"
                          + _IGNORE_DOC + r"|\bretract\w*", re.I)
_ANN_POST_DOUBT = re.compile(
    r"\b(?:moved|moving|changed?(?!\s+(?:seats?|places?|desks?|your\s+seats?)\b)|changes|relocated"
    r"|" + _NOT_NEG + r"(?:rescheduled?|postponed?)\b(?!\s+(?:requests?|polic\w+)\b)|" + _NOT_NEG
    + r"(?:reschedul|postpon|delay|shift)\w*\s+(?:it\b|" + _EXAM_NP + r")"
    r"|(?:^\W*|(?<=\ba\s)|(?<=\bthe\s)|(?<=\bour\s)|(?<=:\s))(?<!for\sa\s)(?<!need\sa\s)(?<!request\sa\s)" + _NOT_NEG
    + r"(?:postponements?|rescheduling|delay)\s+of\s+(?:all\s+)?" + _EXAM_NP + _NOT_POLICY +
    r"|(?:final|exam(?:ination)?)s?\s+(?:postponement|rescheduling)\b" + _NOT_POLICY +
    r"|cancel(?:l)?ed|cancell?ations?|delayed"
    r"|pushed\s+(?:back|to)|shifted|tentative(?:ly)?|provisional(?:ly)?|unconfirmed|preliminary|subject\s+to\s+change"
    r"|tb[acd]|to\s+be\s+(?:announced|determined|confirmed|arranged)|not\s+(?:yet\s+)?(?:confirmed|final|set|fixed"
    r"|decided|scheduled)|" + _DATE_THING + r"will\s+be\s+(?:announced|shared|posted|confirmed|scheduled|decided"
    r"|finali[sz]ed)|stay\s+tuned"
    r"|new\s+(?:date|day|time|start|schedule)|now\s+(?:on|at|in|be|starts?|begins?|scheduled|set|held|takes?)"
    r"|will\s+now|instead(?!\s+of\b)|swap\w*|switch\w*(?!\s+(?:off|on)\b)|tweak\w*|adjust\w*|revis\w*|amend\w*"
    r"|correct(?:ion|ions|ed|ing)|erratum|errata|typo|mistake|wrong(?:ly)?|incorrect(?:ly)?|previously|originally"
    r"|(?:sent|posted|published|emailed|shared)\s+(?:\w+\s+){0,3}?in\s+error"
    r"|(?:wrote|said|sent|announced|posted|mentioned|shared)\s+(?:it\s+)?earlier|earlier\s+(?:post|announcement|email"
    r"|message|note)|as\s+(?:i|we)\s+(?:wrote|said|mentioned|announced)|update[ds]?|updating|apolog\w+|sorry"
    r"|no\s+(?:in-?\s?person\s+|written\s+)?final(?:\s+exam)?|there\s+(?:is|will\s+be)\s+no\s+exam|unclear|unsure"
    r"|pending|awaiting|draft|edit(?:ed)?|actually|make\s+that|scratch\s+that|oops"
    r"|mov(?:e|es|ed|ing)\s+it\b|mov(?:e|es|ing)\s+" + _EXAM_NP + r"|(?:final|exam|it)\s+(?:will\s+|would\s+|may\s+|might\s+|could\s+"
    r"|is\s+going\s+to\s+)?(?:now\s+)?mov(?:e|es)"
    r"|push\w*\s+" + _EXAM_NP + r"(?:\s+\w+){0,3}\s+(?:back|forward|later|earlier|out)"
    r"|push\w*\s+(?:back|forward|out)\s+" + _EXAM_NP + r"|push\w*\s+it\s+(?:back|forward|out|later|earlier|to|by)\b"
    r"|push\w*\s+" + _EXAM_NP + r"\s+(?:by|to)\b"
    r"|(?:cancel\w*|drop|dropping|skip\w*|forgo\w*|eliminat\w*|remov\w*|scrap\w*)\s+" + _EXAM_NP +
    r"|(?:final|exam(?:ination)?)\s+(?:is|will\s+be)\s+(?:now\s+)?(?:off|remote|online|virtual|take-?home|on\s+zoom)\b"
    r"|(?:not|won'?t|aren'?t|isn'?t|weren'?t|wasn'?t|don'?t)\s+(?:be\s+)?(?:having|holding|giving|offering)\s+" + _EXAM_NP + r"|instead\s+of\s+" + _EXAM_NP +
    r"|new\s+(?:final\s+)?(?:exam\s+)?(?:date|day|time|start|schedule|room|location)s?"
    r"|(?:disregard|ignore)\w*" + _SELF_POST + r"\s+(?:(?:the|my|our|that|this|any|previous|earlier|prior|last|above|old|original|final"
    r"|exam)\s+){0,4}(?:date|time|day|post|announcement|e-?mail|message|room|location|schedule|info\w*|note"
    r"|instructions|directions)" + _IGNORE_DOC + r"|retract\w*|(?:disregard|ignore)\w*" + _SELF_POST
    + r"\s+(?:that|this|it|the\s+above|what\s+(?:i|we))\b"
    r"|confirm\s+(?:soon|shortly|later|asap)|no\s+need\s+for\s+" + _EXAM_NP +
    r"|(?:won'?t|will\s+not)\s+(?:hold|have|give)\s+(?:it|one)\b|(?:won'?t|will\s+not)\s+be\s+(?:in[- ]?person|on\s+campus|held)"
    r"|(?:my|our|the)\s+(?:last|previous|earlier|prior)\s+(?:post|announcement|email|e-mail|message|note)"
    r"|(?:will|to|i'?ll|we'?ll)\s+confirm\s+(?:(?:the|a|its|our)\s+)?(?:(?:new|final|correct|exact|exam|updated)\s+)*"
    r"(?:date|time|day|room|location|schedule|details|timing)"
    r"|(?:will|i'?ll|we'?ll)\s+confirm\s+(?:shortly|soon|later|asap|as\s+soon|once|when|by)"
    r"|(?:may|might)\s+(?:need|have)\s+to\s+(?:move|change|reschedule|postpone|shift|push|switch|swap|relocate|cancel"
    r"|delay)|(?:a|one|two)\s+days?\s+(?:later|earlier)"
    r"|no\s+longer\s+(?:be\s+)?(?:held|scheduled|taking\s+place|happening|(?:on|at)\s+(?:mon|tue|wed|thu|fri|sat|sun"
    r"|dec|jan|the\s+\d|\d))|(?:final|exam)\s+(?:is|will\s+be|will)\s+no\s+longer(?!\s+than)"
    r"|(?:final|exam(?:ination)?|it)\s+(?:(?:has|have|had)\s+been\s+|is\s+|was\s+|will\s+be\s+)?replac\w*\s+(?:by|with)"
    r"|replac\w*\s+" + _EXAM_NP + r"|in\s+(?:place|lieu)\s+of\s+" + _EXAM_NP +
    r"|(?:the|our|your)\s+(?:final(?:\s+exam)?|exam)\s+(?:has\s+been\s+|have\s+been\s+|is\s+|was\s+|will\s+be\s+)?"
    r"(?:dropped|waived|scrapped)"
    r"|(?:dropp\w+|waiv\w+|scrapp\w+)\s+" + _EXAM_NP + r"|called\s+off"
    r"|there\s+(?:is|will\s+be)\s+no\s+" + _EXAM_NP + r"|there\s+(?:won'?t|will\s+not)\s+be\s+" + _EXAM_NP +
    r"|(?:(?:will|shall|do|does|would)\s+not|won'?t|don'?t|doesn'?t|wouldn'?t)\s+(?:have|hold|give)\s+" + _EXAM_NP +
    r"|(?:will\s+not|won'?t|shall\s+not|isn'?t|is\s+not)\s+(?:take\s+place|happen\w*|be\s+held|be\s+scheduled"
    r"|go\s+ahead|going\s+ahead))\b|\bp\.\s?s\b\.?"
    r"|\bt\.\s?b\.\s?[acd]\b|\(\s*\?\s*\)"
    # A bare "please disregard": "[Please disregard] Final exam", "Final exam (please disregard)", "DISREGARD: ...".
    r"|^\W*(?:please\s+)?(?:disregard|ignore)(?:\s+(?:this|it))?\W*$"
    r"|[\[(]\s*(?:please\s+)?(?:disregard|ignore)(?:\s+(?:this|it))?\s*[\])]"
    r"|^\W*(?:please\s+)?(?:disregard|ignore)\s*[:|\-\u2013\u2014]"
    r"|[:|\-\u2013\u2014]\s*(?:please\s+)?(?:disregard|ignore)(?:\s+(?:this|it))?\W*$", re.I)
# A section, cohort or sitting anywhere in the post: whose date is it?
_ANN_CONTEXT = re.compile(
    r"\b(?:sections?|cohorts?|sittings?|[RL]\d{2}|only\s+for|for\s+(?:students|those)\s+in"
    r"|(?:evening|weekend|executive|exec)\s+(?:mba|students|program|section|cohort|class)"
    r"|(?:mba|mfin|emba|sloan\s+fellows?|undergrad\w*|phd|grad(?:uate)?)\s+(?:students|only|section|cohort|program)"
    r"|for\s+(?:mba|mfin|emba|undergrad\w*|phd)\b"
    r"|(?:students|those)\s+(?:in|from|taking|enrolled\s+in)\s+(?:the\s+)?(?:\d|mon|tue|wed|thu|fri|morning|afternoon"
    r"|evening|early|late|other|second|first|\w+\s+(?:lecture|recitation|class|section))"
    r"|if\s+you(?:'re|\s+are)\s+in\s+the)\b", re.I)
_ANN_LEFT_TIME = re.compile(r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\b\.?|\b\d{1,2}:\d{2}\b|\b\d{1,2}\s*-\s*\d{1,2}\b", re.I)
_ANN_LEFT_LENGTH = re.compile(r"\b\d+(?:\.\d+)?\s*-?\s*(?:min(?:ute)?s?|hours?|hrs?|h)\b|\b20\d\d\b", re.I)


def _sentences(text: str) -> list[str]:
    out = []
    for ln in str(text or "")[:MAX_ANNOUNCEMENT_CHARS].replace("*", " ").splitlines():
        ln = " ".join(_NOON.sub("12:00 PM", ln.translate(_DASHES)).split())
        out += [x for x in re.split(r"(?<=[.!?;])\s+(?=[A-Z])", ln) if x.strip()]
    return out


def _current(sent: str, m: re.Match, year: Optional[int]) -> bool:
    """A mention of the final at `m` is this term's: not "practice final exam", "Final Exam 2024", "2024
    final exam" (a year counts only when it is exam week's)."""
    before = sent[max(0, m.start() - 24):m.start()]
    if _ANN_PAST.search(before):
        return False
    y = _ANN_YEAR_BEFORE.search(before)
    if y and int(y.group(1)) != year:
        return False
    a = _ANN_AFTER.match(sent, m.end())
    return not (a and (not a.group(1) or int(a.group(1)) != year))


def _mentions_final(sent: str, year: Optional[int] = None) -> bool:
    return any(_current(sent, m, year) for m in _ANN_MENTION.finditer(sent))


def _mentions_exam(sent: str, year: Optional[int] = None) -> bool:
    return _mentions_final(sent, year) or any(_current(sent, m, year) for m in _ANN_EXAM.finditer(sent))


def _ann_time(sent: str, hits: list, pos: Optional[int] = None) -> tuple[Optional[time], Optional[time], bool]:
    """(start, end, unclear) from one sentence of an announcement: nothing after "by", "arrive", "upload",
    "ends", "till", "doors open"... (a deadline or an end, not the start), nothing in another time zone; with
    `pos`, the time must come right after it (the date, or a "Time:" label: "December 15, 1:30 PM", "at
    1:30 PM", "from 1:30 to 4:30 PM"). The end only when the text gives it (a range, "120 minutes", "2 hours",
    "2 hours 30 minutes"; two different lengths give none)."""
    blank = _blank(sent, [(h[0], h[1]) for h in hits])
    if _ANN_DEADLINE.search(sent) or _ANN_OTHER_ZONE.search(sent):
        return None, None, bool(_TIME_ONE.search(blank))
    start, end, many = _times(blank)
    if many:
        return None, None, True
    if start is None:
        return None, None, False
    if pos is not None:
        first = re.search(r"\d", sent[pos:])           # `pos` is in `sent` (blank squeezes spaces)
        if first is None or not _ANN_TIME_GAP.match(sent[pos:pos + first.start()]):
            return None, None, True      # "December 15 and we meet at 1:15 PM": not the exam's start
    return start, end, False


def _template_date(sent: str, week: ExamWeek) -> Optional[list]:
    """The date hits of a sentence of one of the whitelisted shapes, or None. The date must come right
    after the shape ("... is on Tuesday, December 15")."""
    m = _ANN_TEMPLATE.match(sent) or _ANN_LABEL_FINAL.match(sent)
    if not m:
        return None
    hits = _date_hits(sent, week)
    if not hits or not _ANN_GAP.match(sent[m.end():hits[0][0]]):
        return None
    return hits


def _other_subject(sent: str, own: set) -> bool:
    """Another subject's number ("The final exam for 15.414 is on ...", "15.414 final exam")."""
    return bool({_unjoint(m.group(0).upper()) for m in _SUBJ.finditer(sent)} - own)


def _leftover(sent: str, hits: list, own: set) -> bool:
    """A number left on a dated sentence once its date, time, rooms, lengths and own subject are taken
    out ("December 15 or 16", "worth 40%"): the sentence says more than one date."""
    t = _blank(sent, [(h[0], h[1]) for h in hits])
    for r in _rooms(t):
        t = t.replace(r, " ")
    t = _SUBJ.sub(lambda m: " " if _unjoint(m.group(0).upper()) in own else m.group(0), t)
    t = _ANN_LEFT_LENGTH.sub(" ", _ANN_LEFT_TIME.sub(" ", t))
    return bool(re.search(r"\d", t))


def _weekdays(text: str) -> set[str]:
    return {w.group(1).lower() for w in _WEEKDAY_WORD.finditer(text)}


# Round 11: anything time-like on a line that is not the whitelisted one (and not about something else).
_ANN_TEMPORAL = re.compile(
    r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may(?=\s+\d)|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?"
    r"|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?|\b\d{1,2}(?:st|nd|rd|th)\b|\b\d{1,2}/\d{1,2}\b|\b\d{1,2}:\d{2}\b"
    r"|\b\d{1,2}\s*[ap]\.?\s?m\b|\b\d{1,2}\s*(?:-|to|until|till)\s*\d{1,2}\b"
    r"|\b(?:noon|midnight|morning|afternoon|evening|tonight|tomorrow|today|yesterday|later|earlier|o'?clock)\b"
    r"|(?<!office )\b(?:hours?|hrs?|minutes?|mins?)\b|\b(?:last|first)\s+day\b|\b(?:next|this|exam|finals?)\s+week\b"
    r"|\bweekend\b", re.I)
_ANN_ARRIVE = re.compile(r"\b(?:arriv\w*|be\s+seated|seated|take\s+your\s+seats?|be\s+in\s+your\s+seats?"
                         r"|check(?:\s*-?\s*)in|doors?\s+open|be\s+there|show\s+up|early)\b", re.I)
_ANN_RUN = re.compile(r"\b(?:start\w*|begin\w*|began|end\w*|finish\w*|run\w*|last(?:s|ing)?|held|hold|take\w*\s+place"
                      r"|moved?|chang\w*|until|till|through|wrap\w*|conclud\w*|over|is\s+on|will\s+be|instead|later"
                      r"|earlier|morning|afternoon|evening)\b", re.I)
# "...before the exam starts at 2:00 PM", "Submit by noon; we begin at 2:00 PM": the exam's own start or end,
# even on a line about an upload or a submission.
_ANN_SELF_RUN = re.compile(r"\b(?:we|it|the\s+(?:final\s+)?exam|our\s+(?:final\s+)?exam|exam)\s+(?:will\s+|shall\s+|should\s+)?"
                           r"(?:start|begin|end|finish|run|wrap|conclude)s?\b", re.I)
# "Students in the 1 PM lecture take it on Wednesday", "If you are in the Thursday recitation, ...": whose exam?
_ANN_TAKE = re.compile(r"\b(?:take|takes|sit|sits|write|writes)\s+(?:it|the\s+(?:final|exam))\b"
                       r"|\b(?:students|those)\s+(?:in|from|taking|enrolled\s+in|registered\s+in)\b"
                       r"|\bif\s+you(?:'re|\s+are)\s+(?:in|taking|enrolled)\b", re.I)
_OFFICE_HOURS = re.compile(r"\boffice[\s-]+hours?\b", re.I)
_WHEN_DATE = (r"\s+(?:(?:on|at|to|for|from)\s+)?(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\b"
              r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d|\d{1,2}[/.]\d{1,2}"
              r"|\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\b|the\s+\d{1,2}(?:st|nd|rd|th)\b|noon\b)")
_ANN_EXAM_WHEN = re.compile(
    r"\b(?:the|our|your)\s+(?:final\s+)?exam(?:ination)?\s+(?:will\s+(?:now\s+)?(?:be(?:\s+held)?|take\s+place)"
    r"|is(?:\s+now)?(?:\s+(?:scheduled|held|set))?|takes\s+place|is\s+going\s+to\s+be)" + _WHEN_DATE +
    r"|\b(?:the|our|your)\s+(?:final\s+)?exam(?:ination)?\s+(?:date|day|time)s?\s+(?:is|will\s+be)(?:\s+now)?" + _WHEN_DATE +
    r"|\b(?:hold|holding|give|giving|have|having|run|running)\s+(?:the|our)\s+(?:final\s+)?exam(?:ination)?" + _WHEN_DATE +
    r"|\bours\s+is(?:\s+now)?" + _WHEN_DATE +
    r"|\b(?:the|our|your)\s+(?:final\s+)?exam(?:ination)?\s+has\s+been\s+(?:moved|scheduled|set|rescheduled)\b"
    r"|\b(?:hold|holding|give|giving|have|having|run|running)\s+it" + _WHEN_DATE +
    r"|\bit\s+(?:will\s+(?:now\s+)?be(?:\s+held)?|is\s+now)" + _WHEN_DATE, re.I)
_ANN_LENGTH_WORD = re.compile(r"\b(?:hours?|hrs?|minutes?|mins?)\b|\d\s*h\b|\d\s*h(?:rs?)?\s*\d", re.I)


_ANN_SITTING = re.compile(r"\W*(?:(?:students|those|anyone|people|you)\s+(?:with|who\s+(?:have|need|receive|get|are\s+"
                          r"approved\s+for))\s+(?:(?:approved|official)\s+)?(?:das\b|accommodat|extended\s+time|extra\s+time"
                          r"|(?:an?\s+)?(?:exam\s+)?conflicts?\b)|das\s+students\b|if\s+you\s+have\s+(?:das\b|accommodat"
                          r"|extended\s+time|extra\s+time|(?:an?\s+)?(?:exam\s+)?conflict))", re.I)


_ANN_EVERYONE = re.compile(r"\b(?:everyone|everybody|all\s+(?:students|of\s+you)|the\s+(?:whole\s+|entire\s+)?class)\b",
                           re.I)
_ANN_DATEISH = re.compile(r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d|\b\d{1,2}/\d{1,2}\b"
                          r"|\bthe\s+\d{1,2}(?:st|nd|rd|th)\b|\b(?:final|exam)\w*\s+(?:(?:is|will\s+be|now)\s+)?(?:on\s+)?"
                          r"(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", re.I)


_ANN_TIED_WEEKDAY = re.compile(r"\b(?:final|exam)\w*\s+(?:(?:is|will\s+be|now)\s+)?(?:on\s+)?"
                               r"(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", re.I)


_ANN_DAS_WORD = re.compile(r"\b(?:das|accommodat\w*|extended\s+time|extra\s+time)\b", re.I)
_ANN_WILL_BE_SET = re.compile(r"\bwill\s+be\s+(?:announced|shared|posted|confirmed|scheduled|decided|finali[sz]ed|sent"
                              r"|emailed|arranged)\b", re.I)
# "email me by December 4" is a reply deadline; "one week before the final exam on December 17" is the exam's day.
_ANN_DEADLINE_BEFORE = re.compile(
    r"(?:\b(?:e-?mail|let\s+(?:me|us|the\s+\w+)\s+know|send|submit|fill|book|register|reply|respond|contact|notify|tell"
    r"|inform|sign\s+up|complete|upload|request|reach\s+out|message|write\s+to)\b[^.;!?]*?"
    r"\b(?:by|before|until|no\s+later\s+than)\b|\b(?:deadline|due)\b)(?:(?!\b(?:exam|final)\b)[^.;!?]){0,40}$", re.I)
# "on Thursday, December 17 (not the 15th)": not a day the sentence gives.
_ANN_NOT_DAY = re.compile(r"\b(?:not|instead\s+of|rather\s+than|previously|originally)\s+(?:on\s+)?(?:the\s+)?"
                          r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?$", re.I)


_SIT_THING = r"(?:time|room|location|seat|sitting|slot|place)s?"
_ANN_OWN_SET = re.compile(
    r"\b(?:your|their)\s+(?:(?:exam|final|make-?up|start|own|das)\s+)*" + _SIT_THING
    + r"(?:\s*(?:,|and|&|/)\s*(?:(?:the|your|their)\s+)?(?:exam\s+)?" + _SIT_THING + r")*\s+will\s+be\s+\w+"
    r"|\b(?:(?:the|your|their)\s+)?(?:exam\s+)?(?:time|room|location)s?(?:\s*(?:,|and|&|/)\s*(?:the\s+)?(?:time|room"
    r"|location)s?)*\s+will\s+be\s+\w+\s+(?:directly\s+)?by\s+(?:the\s+)?(?:das|disability|accommodat\w*)", re.I)


def _sitting_doubt(sent: str) -> bool:
    """A move or doubt word in a DAS or conflict sentence. "DAS students: your exam time and room will be
    confirmed by the DAS office" is about their own sitting, not a doubt on the final."""
    if _ANN_DAS_WORD.search(sent) and not re.search(r"\bconflict", sent, re.I):
        sent = _ANN_OWN_SET.sub(" ", sent)            # not "DAS students: the final exam date will be posted"
    return bool(_ANN_POST_DOUBT.search(sent))


def _dated_sitting(sent: str) -> bool:
    """A DAS or conflict sentence that names a date ("If you have a conflict with the final exam on Tuesday,
    December 15, email me", "DAS students take the exam on December 15 at 1:00 PM"): fine when it is the
    final's own date, a doubt when it is another (from_announcements compares it)."""
    return bool(_ANN_SITTING.match(sent) and not _sitting_doubt(sent) and not _ANN_EVERYONE.search(sent)
                and _ANN_DATEISH.search(sent))


def _sitting_days(sent: str, week: ExamWeek) -> set:
    """The exam days a dated DAS or conflict sentence names: its dates in exam week (+- MARGIN_DAYS), "the 17th",
    and a weekday tied to the exam. A reply deadline ("email me by December 4", "before Thanksgiving (Nov 26)")
    is not the exam's day."""
    lo, hi = week.first - timedelta(days=MARGIN_DAYS), week.last + timedelta(days=MARGIN_DAYS)
    days = {h[2] for h in _date_hits(sent, week)
            if not h[6] and lo <= h[2] <= hi and not _ANN_DEADLINE_BEFORE.search(sent[:h[0]])
            and not _ANN_NOT_DAY.search(sent[:h[0]])}
    for m in re.finditer(r"\bthe\s+(\d{1,2})(?:st|nd|rd|th)\b", sent, re.I):
        for k in range((hi - lo).days + 1):
            day = lo + timedelta(days=k)
            if (day.day == int(m.group(1)) and not _ANN_DEADLINE_BEFORE.search(sent[:m.start()])
                    and not _ANN_NOT_DAY.search(sent[:m.start()])):
                days.add(day)
    for m in _ANN_TIED_WEEKDAY.finditer(sent):
        wd = m.group(1)[:3].lower()
        days |= {week.first + timedelta(days=k) for k in range((week.last - week.first).days + 1)
                 if _WEEKDAYS[(week.first + timedelta(days=k)).weekday()].lower()[:3] == wd}
    return days


def _sitting_range(sent: str, week: ExamWeek) -> tuple[Optional[time], Optional[time]]:
    """The exam's time range a conflict sentence gives ("a conflict with the final exam on Tuesday, December 15,
    9:00 AM-12:00 PM"): (start, end), or (None, None). A DAS sitting has its own times, and a lone time is a
    deadline ("email me by 5 PM"), so neither counts."""
    m = re.search(r"\bconflicts?\s+with\s+(?:the|our|your)\s+(?:final|exam)\w*(?:\s+exam)?\b", sent, re.I)
    if (_ANN_DAS_WORD.search(sent) or not m
            or re.search(r"\b(?:take|takes|taking|sit|write|make-?up|alternate|alternative|second)\b", sent, re.I)):
        return None, None            # "Students with a conflict will take the exam at 7:00 PM": their own sitting
    hits = [h for h in _date_hits(sent, week) if h[0] >= m.end()]
    if not hits or hits[0][0] - m.end() > 20:
        return None, None
    # "... on Tuesday, December 15, 1:30-4:30 PM, please email me", not "... please come to office hours 3-5 PM"
    after = sent[hits[0][1]:hits[0][1] + 40]
    if not re.match(r"\s*(?:,\s*|\(\s*|from\s+|at\s+|,\s*from\s+)?\d", after, re.I):
        return None, None
    window = re.split(r"[.;!?)\]]|\b(?:and|or|but|please|email|come|office|if|so)\b", after, maxsplit=1, flags=re.I)[0]
    s_, e_, several = _times(window)
    return (s_, e_) if s_ is not None and e_ is not None and not several else (None, None)


_ANN_SYLLABUS_IGNORE = re.compile(
    r"(?:please\s+)?(?:disregard|ignore)\w*\s+(?:(?:the|any|that)\s+)?(?:(?:final|exam|old)\s+)*(?:date|time|day|room|schedule)s?"
    r"(?:\s*(?:,|and|&|/)\s*(?:the\s+)?(?:date|time|day|room|location|schedule)s?)*\s+(?:(?:listed|printed|shown|given"
    r"|stated|written)\s+)?(?:in|on|from)\s+(?:the\s+(?:front\s+page\s+of\s+)?)?(?:the|our|my)?\s*syllabus\b", re.I)


def _range_differs(r: tuple, start, end) -> bool:
    """A conflict sentence's (start, end) against the final's: a post that gives only a start agrees with any
    range that starts then."""
    return r != (None, None) and start is not None and (r[0] != start or (end is not None and r[1] != end))


def _is_other(sent: str, year: Optional[int]) -> bool:
    """About something else than the final (a review, homework, office hours), unless it also names the
    final itself ("Because of the review session, the final exam will start at 2:00 PM")."""
    if _ANN_RETRACT.search(sent):
        return False                 # "Please ignore the date in my previous announcement."
    rest = _ANN_OTHER_DIRECT.sub(" ", sent)
    # "Students with DAS accommodations take the exam at 1:00 PM in E99-101": their own sitting.
    if (_ANN_SITTING.match(sent) and not _sitting_doubt(sent) and not _ANN_EVERYONE.search(sent)
            and not _ANN_DATEISH.search(sent)):
        return True
    if (not _ANN_OTHER.search(sent) or _mentions_final(rest, year) or _ANN_SELF_RUN.search(rest)
            or _ANN_TAKE.search(rest) or _ANN_EXAM_WHEN.search(rest)):
        return False
    # "Because of conflicts with other finals, the exam has been moved to Wednesday": the exam moves.
    if _mentions_exam(rest, year) and _ANN_POST_DOUBT.search(rest):
        return False
    # "Because of an exam conflict, I have rescheduled it": the exam is named only in the phrase taken out.
    return not (_mentions_exam(sent, year) and re.search(r"\b(?:it|which)\b", rest, re.I)
                and (_ANN_POST_DOUBT.search(rest) or _ANN_EXAM_WHEN.search(rest)))


def _stray(sent: str, week: ExamWeek, lo: date, hi: date, d: Optional[date], start: Optional[time],
           end: Optional[time]) -> bool:
    """A line (not the whitelisted one, not about something else) that dates, times or moves something in
    a post about the final, so the post is unclear: an exam-week date or weekday other than the final's
    (`d`), a time other than its start, a length other than its own, or anything else time-like ("the
    16th", "half an hour later", "in the morning", "the last day of exam week"). An arrival line ("Please
    arrive 10 minutes early", "arrive by 1:15 PM") may give a time up to an hour before the start."""
    sent = _spelled_hours(_OFFICE_HOURS.sub(" office ", sent))   # "office hours" is not a length; "three hours"
    hits = _date_hits(sent, week)
    if any((lo <= h[2] <= hi or h[5]) and h[2] != d for h in hits):
        return True
    t = _blank(sent, [(h[0], h[1]) for h in hits])
    wd = _WEEKDAYS[d.weekday()] if d is not None else None
    if _weekdays(t) - {wd}:
        return True
    t = _WEEKDAY_WORD.sub(" ", t)
    s_, e_, many = _times(t)
    if many:
        return True
    if _ANN_ARRIVE.search(t) and not _ANN_RUN.search(t):
        if s_ is None:
            return bool(_ANN_LEFT_TIME.search(t))
        if start is None:
            return True
        gap = datetime.combine(date.min, start) - datetime.combine(date.min, s_)
        return not timedelta(0) <= gap <= timedelta(minutes=60)
    if s_ is not None:
        if s_ != start or (e_ is not None and end is not None and e_ != end):
            return True              # "The exam starts at 2:00 PM": another start
    elif _ANN_LEFT_TIME.search(t):
        return True                  # "The final exam is 9-12": a time not read
    if _ANN_LENGTH_WORD.search(t):
        n = _length(t)
        span = (int(_span(start, end).total_seconds() // 60) if start is not None and end is not None else None)
        if n is None or (span is not None and n != span):
            return True              # "The exam will last 2 hours" under "1:30-4:30 PM"
    t = _ANN_LEFT_LENGTH.sub(" ", _ANN_LEFT_TIME.sub(" ", t))
    return bool(_ANN_TEMPORAL.search(t))


def from_announcements(announcements: Iterable, courses: dict[int, Course], week: Optional[ExamWeek],
                       tzname: Optional[str] = None, unclear_out: Optional[dict] = None,
                       posted_out: Optional[dict] = None) -> dict[int, tuple[Final, str]]:
    """{course id: (final, "Wed 12/9")} read by code from each course's own announcements, for courses
    whose final is in exam week (MIT catalog). Newest first, the first announcement about the exam
    decides. A whitelist (rounds 9-11): a date counts only on
    - a sentence shaped "(As a reminder,) our/the final exam is (scheduled for / held on) <date>, <time>",
      or "Final exam: <date>, <time>", with the date right after the shape; or
    - a "Date:" line in the block of "Date:", "Time:", "Location:" lines right under "The final exam (for
      15.401) is scheduled for:" / "will be held:".
    Exactly one date, in exam week (+-3 days), its weekday right, no other weekday or stray number ("or
    16"), no hedge, negation, condition or another subject on its sentence. The post then gives no date if
    anything in it is unclear:
    - a change, cancellation, TBA, hedge or correction anywhere ("moved", "instead", "subject to change",
      "update", "as I wrote earlier", "EDIT", "actually"), outside lines about something else (a review,
      homework) that do not name the final;
    - a section, cohort, sitting or another subject's number anywhere, the title included;
    - any other line, title included, not about something else, with anything time-like that is not the
      final's own date, weekday, start or length (`_stray`: "Sitting 2: Wednesday, December 16", "we will
      start at 2:00 PM", "the 16th", "half an hour later", "in the morning"); an arrival line may give a
      time up to an hour before the start. A "Date:"/"Time:" line takes the line above it (a review block
      is skipped).
    Such a post decides with no date, so an older date is not shown (`unclear_out` gets {course id: the
    post's day}, and a pasted final of that course says "check it"). A newer post that cannot date the
    final (it says only "the exam", or is titled as a review) still decides the same way if a line not
    about something else moves the exam or is time-like. The time is the dated sentence's own, right
    after the date (or the block's "Time:" line), never a "by"/"arrive"/"ends"/"till"/"doors open" time or
    one in another time zone; the end only when stated. No room is taken (often split by last name). A
    post the injection guard flagged is not read."""
    out: dict[int, tuple[Final, str]] = {}
    if week is None:
        return out
    tz = ZoneInfo(MIT_TZ)
    year = week.first.year
    lo, hi = week.first - timedelta(days=MARGIN_DAYS), week.last + timedelta(days=MARGIN_DAYS)
    decided: dict[int, str] = {}         # course id: the deciding post's day
    gates: dict[int, list] = {}          # course id: [(days, post day)] named by newer DAS or conflict sentences
    anns = [a for a in announcements if getattr(a, "course_id", None) in courses]
    anns.sort(key=lambda a: getattr(a, "posted_utc", None) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    def posted_day(a) -> str:
        posted = getattr(a, "posted_utc", None)
        return _day(posted.astimezone(ZoneInfo(tzname or MIT_TZ)).date()) if posted else "recently"

    for a in anns:
        cid = a.course_id
        if cid in decided or final_status(courses[cid], week) != "final":
            continue
        title, text = str(getattr(a, "title", "") or ""), str(getattr(a, "text", "") or "")
        titles, parts = [_drop_self_ignore(x) for x in _sentences(title)], [_drop_self_ignore(x) for x in _sentences(text)]
        parts = [" " if k and parts[k - 1].rstrip().endswith("?") and _SELF_IGNORE_ALONE.match(x) else x
                 for k, x in enumerate(parts)]
        if not any(_mentions_exam(s, year) for s in titles + parts):
            continue
        if getattr(a, "flags", None):
            decided[cid] = posted_day(a)  # flagged (text aimed at an AI, hidden text): not read, and it decides
            continue
        own = set(subjects(courses[cid]))
        if not any(_mentions_final(s, year) for s in titles + parts) or _ANN_OTHER_TITLE.search(title):
            # It cannot date the final, but it can move it: "Exam update: the exam has been moved to ...".
            if any(not _is_other(s, year) and (_ANN_POST_DOUBT.search(_TBA_ROOM.sub(" ", s))
                                               or _stray(s, week, lo, hi, None, None, None))
                   for s in titles + parts):
                decided[cid] = posted_day(a)
            continue
        unclear = soft = False
        for s in titles + parts:         # doubt anywhere about the final ("Final Exam Update", "subject to change")
            if not _is_other(s, year) and _ANN_POST_DOUBT.search(_TBA_ROOM.sub(" ", s)):
                if _ANN_SYLLABUS_IGNORE.search(s) and not _ANN_POST_DOUBT.search(
                        _TBA_ROOM.sub(" ", _ANN_SYLLABUS_IGNORE.sub(" ", s))):
                    soft = True          # "Please disregard the final exam date listed in the syllabus."
                else:
                    unclear = True
            if _ANN_CONTEXT.search(s) or _other_subject(s, own):
                unclear = True           # "Section B:", "Evening MBA cohort only", "15.414 final exam"
        dated: list[tuple[int, list]] = []   # (sentence index, its date hits): the whitelisted sentences
        times: list[int] = []                # the "Time:" lines, by sentence index
        heads: list[int] = []                # the block headers
        used: set[int] = set()
        k = 0
        while k < len(parts):
            sent = parts[k]
            if _ANN_HEADER.match(sent):
                used.add(k)
                heads.append(k)
                j = k + 1
                while j < len(parts) and j - k <= 6 and _ANN_BLOCK_LABEL.match(parts[j]):
                    if _ANN_USED_LABEL.match(parts[j]) or _ANN_TIME_LINE.match(parts[j]):
                        used.add(j)          # "Duration:", "Format:" lines are checked like any other line
                    hits = _date_hits(parts[j], week)
                    if _ANN_LABEL.match(parts[j]):
                        if hits:
                            dated.append((j, hits))
                        else:
                            unclear = True                   # "Date: TBA", "Date: see the Registrar"
                    elif _ANN_TIME_LINE.match(parts[j]):
                        times.append(j)
                    elif hits:
                        unclear = True                       # "Location: E99-250 (Dec 15)": which date?
                    j += 1
                k = j                                        # a header with no "Date:" line gives nothing
                continue
            hits = _template_date(sent, week)
            if hits is not None:
                used.add(k)
                dated.append((k, hits))
                if k + 1 < len(parts) and _ANN_TIME_LINE.match(parts[k + 1]) and not _date_hits(parts[k + 1], week):
                    used.add(k + 1)
                    times.append(k + 1)
            k += 1
        # The other lines: about something else (a "Date:" line takes the line above it), or not.
        strays: list[str] = []
        sittings: list[str] = []         # DAS or conflict sentences with a date: checked against the final's
        ctx_other = False
        for i, sent in enumerate(parts):
            heading = not _ANN_BLOCK_LABEL.match(sent)      # "Review session:" heads the "Date:" lines below it
            if i in used:
                if heading:
                    ctx_other = False
                continue
            other = _is_other(sent, year) or (not heading and ctx_other)
            if heading:
                ctx_other = _is_other(sent, year)
            if not other and _dated_sitting(sent):
                sittings.append(sent)
            elif not other:
                strays.append(sent)
        strays += [s for s in titles if not _is_other(s, year)]
        if not dated:
            if unclear or soft or any(_stray(s, week, lo, hi, None, None, None) for s in strays):
                decided[cid] = posted_day(a)   # "The final exam is postponed", "our final is on Wednesday at 9"
            elif sittings:                     # "If you have a conflict with the final on Dec 17, ...": an older
                days = set().union(*(_sitting_days(x, week) for x in sittings))   # date must be one of these
                ranges = {_sitting_range(x, week) for x in sittings} - {(None, None)}
                if days or ranges:
                    gates.setdefault(cid, []).append((days, ranges, posted_day(a)))
            continue
        decided[cid] = posted_day(a)     # the newest announcement that dates the final decides, clear or not
        days = {h[2] for _, hits in dated for h in hits}
        if unclear or len(days) != 1 or any(not h[3] or h[4] or h[5] or h[6] or not lo <= h[2] <= hi
                                            for _, hits in dated for h in hits):
            continue                     # two dates, a range, a weekday that does not match, a note's date
        d = next(iter(days))
        wd = _WEEKDAYS[d.weekday()]
        if any(_ANN_DOUBT.search(parts[i]) or _ANN_OTHER.search(parts[i]) for i, _ in dated) \
                or any(_ANN_DOUBT.search(parts[i]) or _ANN_OTHER.search(parts[i]) for i in heads):
            continue                     # "probably", "not", "if", "Section 1" on the shape itself
        if any(_leftover(parts[i], hits, own) or _weekdays(_blank(parts[i], [(h[0], h[1]) for h in hits])) - {wd}
               for i, hits in dated) or any(_leftover(parts[i], [], own) for i in heads):
            continue                     # "December 15 or 16", "Tuesday ... and Wednesday for MFin students"
        start = end = None
        clear = True
        sources = [(i, hits, hits[0][1]) for i, hits in dated] + \
                  [(i, [], _ANN_TIME_LINE.match(parts[i]).end()) for i in times]
        for i, hits, pos in sources:
            if i in times and _ANN_DOUBT.search(parts[i]):
                clear = False            # "Time: 1:30-4:30 PM (was 9-12)"
                break
            s_, e_, bad = _ann_time(parts[i], hits, pos)
            if bad or (start is not None and s_ is not None and (s_, e_) != (start, end)):
                clear = False
                break
            if s_ is not None:
                start, end = s_, e_
        if not clear:
            start = end = None
        if any(_stray(s, week, lo, hi, d, start, end) for s in strays):
            continue                     # "Sitting 2: Wednesday", "we will start at 2:00 PM", "the 16th"
        if any(_sitting_days(x, week) - {d} for x in sittings) or any(
                _range_differs(_sitting_range(x, week), start, end) for x in sittings):
            continue                     # "Our final is on Dec 15. If you have a conflict with the final on Dec 17"
        gate = next((w for days, ranges, w in gates.get(cid, [])
                     if (days and d not in days) or (ranges and all(_range_differs(r, start, end) for r in ranges))), None)
        if gate is not None:
            decided[cid] = gate          # a newer post's conflict or DAS sentence names another day
            continue
        subj = (subjects(courses[cid]) or [str(courses[cid].code or "")[:20]])[0]
        start_local = datetime.combine(d, start or PERIODS[0][0], tz)
        end_utc = datetime.combine(d, end, tz).astimezone(timezone.utc) if start is not None and end is not None else None
        note = "" if week.first <= d <= week.last else "outside exam week: check it"
        out[cid] = (Final(cid, subj, start_local.astimezone(timezone.utc), end_utc, start is not None, "", note),
                    decided[cid])
        if posted_out is not None:
            posted_out[cid] = getattr(a, "posted_utc", None)   # app.py: older than a paste that doubts it?
    if unclear_out is not None:
        unclear_out.update({cid: when for cid, when in decided.items() if cid not in out})
    return out


def tbd_courses(courses: Iterable[Course], week: Optional[ExamWeek], pasted: Iterable[int],
                items: Iterable[Item] = (), count_dup_of: str = "") -> dict[int, tuple[str, str]]:
    """{course id: ("Mon 12/14 – Fri 12/18", "December 14 to 18")} for courses with an exam-week final,
    no pasted date and no final exam of their own dated from exam week on (a Canvas "Final Exam").
    `count_dup_of` (ID_PREFIX): a Canvas final hidden only as a copy of an old pasted final still counts
    (the pasted one is gone after Clear: the course's Canvas date comes back, not an older announcement's)."""
    if week is None:
        return {}
    from .normalize import is_duplicate, is_final_exam_item  # late import: normalize is heavier
    have = set(pasted)
    since = week.first - timedelta(days=MARGIN_DAYS)       # a past placeholder date does not count
    have |= {it.course_id for it in items
             if it.kind in ("exam", "quiz") and it.due_utc is not None and not is_final_item(it)
             and it.due_utc.astimezone(ZoneInfo(MIT_TZ)).date() >= since
             and (not is_duplicate(it) or (count_dup_of and all(
                 str(f)[len("duplicate_of:"):].startswith(count_dup_of)
                 for f in it.flags if str(f).startswith("duplicate_of:"))))
             and is_final_exam_item(it)}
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
