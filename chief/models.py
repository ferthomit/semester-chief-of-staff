"""Core data types shared by every module.

Everything the agent reasons about is an `Item`: one thing with (maybe) a deadline.
Items come from three places: Canvas assignments, deadlines quoted from a syllabus,
and calendar events. Dates are always timezone-aware UTC datetimes inside the code;
they are converted to the student's timezone only for display (see `chief.dates`).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Optional

# What kind of work an item is. The scorer uses this for lead time and weight.
KINDS = (
    "exam",        # midterm, final, quiz announced in advance
    "project",     # multi-week deliverable, report, presentation
    "assignment",  # problem set, homework, write-up
    "quiz",        # short graded check (online quiz, pop quiz)
    "case_prep",   # read and prepare a case before class
    "reading",     # ungraded reading / prep
    "event",       # something to attend (guest lecture, hackathon, office hours)
    "other",
)

# Submission / completion status, from the student's point of view.
STATUSES = (
    "open",       # not submitted yet, not past due
    "missing",    # past due and Canvas marks it missing (or past due, not submitted)
    "submitted",  # submitted, not graded yet
    "graded",
    "excused",
)

DONE_STATUSES = ("submitted", "graded", "excused")

# Where an item came from.
SOURCES = ("canvas_assignment", "syllabus", "calendar_event")


@dataclass
class Course:
    id: int
    name: str
    code: str = ""
    time_zone: str = ""           # the course's own IANA zone from Canvas ("" = use the student's)
    weighted: bool = False        # Canvas apply_assignment_group_weights: the grade is a weighted mix of groups


@dataclass
class Item:
    """One thing the student may need to do (or attend)."""

    id: str                       # "canvas:<course_id>:<assignment_id>", "syllabus:<course_id>:<hash>", "event:<id>"
    course_id: int
    course_name: str
    title: str
    kind: str                     # one of KINDS
    source: str                   # one of SOURCES
    due_utc: Optional[datetime]   # tz-aware UTC, or None when there is no date
    time_known: bool = True       # False when only the day is known ("time TBC")
    points: Optional[float] = None
    status: str = "open"          # one of STATUSES
    url: Optional[str] = None     # link to the item in Canvas (from data, never from the LLM)
    description: str = ""         # plain-text excerpt; UNTRUSTED (written by whoever posted it)
    evidence: Optional[str] = None  # for syllabus items: the exact quote the date was read from
    flags: list[str] = field(default_factory=list)  # e.g. "duplicate_of:<id>", "suspicious_text"
    # Share of the course grade, computed by code from Canvas data (chief.grades); None = unknown.
    grade_share: Optional[float] = None
    grade_basis: str = ""         # "weights" (assignment-group weights) | "points" (share of the course's points) | ""
    grade_group: str = ""         # the Canvas assignment group's name (UNTRUSTED; matching only, never shown)

    @property
    def done(self) -> bool:
        return self.status in DONE_STATUSES

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["due_utc"] = self.due_utc.isoformat() if self.due_utc else None
        return d


@dataclass
class Announcement:
    id: str
    course_id: int
    course_name: str
    title: str
    text: str                     # plain text; UNTRUSTED
    posted_utc: Optional[datetime]
    author: str = ""
    flags: list[str] = field(default_factory=list)


@dataclass
class CalendarEvent:
    id: str
    title: str
    start_utc: datetime
    end_utc: Optional[datetime]
    course_id: Optional[int] = None
    location: str = ""
    source: str = "canvas"        # "canvas" (Canvas calendar event) or "ics" (user's calendar link)
    all_day: bool = False         # an all-day event: only the day is meaningful, not start_utc's time
    all_day_date: Optional[date] = None  # Canvas' own date for an all-day event (beats start_utc)


@dataclass
class Ranked:
    """An item with the deterministic scorer's verdict."""

    item: Item
    score: float
    bucket: str                   # "overdue" | "today" | "this_week" | "start_now" | "later" | "no_date"
    start_by_utc: Optional[datetime]
    reasons: list[str] = field(default_factory=list)
