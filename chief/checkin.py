"""Check-ins: one sentence from the student, read by code (no model, no network).

    parse_checkin(text, items, now, tzname, course_labels=None) -> CheckIn

Two kinds of sentence are understood:

- "done with problem set 6", "finished the pitch book", "submitted hw 7", "Lab 8 is done"
  -> kind "done": the open item it names, matched on its title (and course name or code).
     One match: that item. Several equally good ones: all of them, so the app can ask
     which. None: an empty list.
- "essay draft by Friday", "finish slides by Dec 2 5pm", "read chapter 4 by tomorrow noon"
  -> kind "deadline": a deadline the student sets for themselves (title + time in their
     time zone). No time given: the end of that day (time_known False).

Anything else -> kind "unknown" (with a hint); a date in the past -> kind "error".
The sentence stays in the student's session: it is never sent anywhere or stored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

from .dates import get_tz, local_day, parse_date_in_text
from .models import Item
from .normalize import is_duplicate

MAX_TEXT = 200
MAX_TITLE = 120
MAX_CANDIDATES = 5
MAX_DAYS_AHEAD = 366
HINT = ("I understand two kinds of check-in: \"done with <assignment>\" (it leaves your priorities) "
        "and \"<task> by <day or date>\" (your own deadline, added to your calendar).")

_DONE_BEFORE = re.compile(
    r"^(?:i\s*(?:'m|am|'ve|have)?\s*)?(?:just\s+|already\s+|finally\s+)?"
    r"(?:done\s+with|finished(?:\s+with)?|completed|submitted|turned\s+in|handed\s+in|sent\s+in|did)\s+(.+)$")
_DONE_AFTER = re.compile(
    r"^(.+?)\s+(?:(?:is|are|was|were|'s)\s+)?(?:all\s+)?(?:done|finished|submitted|completed?|turned\s+in|handed\s+in)$")
# Words that mean the work is NOT finished: "problem set 6 is not done", "almost done",
# "did not do problem set 6", "haven't finished the memo". Such a sentence is never a done
# check-in (it would take unfinished work off the list).
_NOT_DONE = re.compile(
    r"\b(?:not|never|no\s+longer|almost|nearly|partly|partially|half|halfway|mostly|barely|hardly|"
    r"yet\s+to|about\s+to|still|close\s+to|kind\s+of|sort\s+of|"
    r"havent|hasnt|hadnt|didnt|dont|doesnt|isnt|arent|wasnt|werent|cant|cannot|couldnt|wont|wouldnt|"
    r"shouldnt|aint)\b|n't\b")
NOT_DONE_MSG = ("That sounds unfinished, so it stays on your list. When it is done, say "
                "\"done with <assignment>\".")
_DEADLINE_LEAD = re.compile(
    r"^(?:i\s+(?:want|need|plan|have|would\s+like|'d\s+like)\s+to\s+|i\s*(?:'ll|will)\s+|"
    r"remind\s+me\s+to\s+|plan\s+to\s+|goal\s*:?\s+|todo\s*:?\s+|to\s+)")
_BY = re.compile(r"\s+(?:by|before|due)\s+")

_STOP = {"the", "my", "a", "an", "with", "for", "of", "and", "to", "in", "on", "i", "am", "im", "is",
         "all", "that", "this", "it", "just", "assignment", "now", "already", "finally"}
_NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_SYNONYMS = [
    (re.compile(r"\bpsets?\b"), "problem set"),
    (re.compile(r"\bps (\d)"), r"problem set \1"),
    (re.compile(r"\bp set\b"), "problem set"),
    (re.compile(r"\b(?:hw|hwk|hmwk|homeworks)\b"), "homework"),
    (re.compile(r"\bmidterms\b"), "midterm"),
    (re.compile(r"\bproj\b"), "project"),
    (re.compile(r"\b(?:asst|assn|asgn|asgmt|assgn|assgt)\b"), "assignment"),
    # "problem set five" -> "problem set 5" (only right after a work word: "one week" stays as is)
    (re.compile(r"\b(problem set|homework|project|assignment|quiz|lab|case|exam|part) "
                r"(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"),
     lambda m: f"{m.group(1)} {_NUMBER_WORDS[m.group(2)]}"),
]

_WEEKDAYS = {"mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "weds": 2, "wednesday": 2,
             "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4,
             "sat": 5, "saturday": 5, "sun": 6, "sunday": 6}
_AMPM = re.compile(r"\b(\d{1,2})(?::([0-5]\d))?\s*([ap])\.?\s*m\b\.?")
_HHMM = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_WORD_TIME = re.compile(r"\b(noon|midday|midnight|end of (?:the )?day|eod|tonight|this evening|this morning)\b")


@dataclass
class CheckIn:
    kind: str                                   # "done" | "deadline" | "unknown" | "error"
    message: str = ""
    matches: list[Item] = field(default_factory=list)   # done: 1 = matched, several = ask which
    query: str = ""                             # done: what the student called it
    title: str = ""                             # deadline: what to do
    due_utc: Optional[datetime] = None          # deadline: when (UTC)
    time_known: bool = True                     # deadline: False = "by the end of that day"


# --------------------------------------------------------------------------- text

def _clean(text: str) -> str:
    t = " ".join(str(text or "")[:MAX_TEXT].split())
    return t.replace("’", "'").strip(" .!?;,")


def norm(text: str) -> str:
    """Lowercase words and numbers only, with common abbreviations spelled out
    ("pset6" -> "problem set 6", "HW 7" -> "homework 7")."""
    t = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", t)
    t = " ".join(t.split())
    for rx, rep in _SYNONYMS:
        t = rx.sub(rep, t)
    return " ".join(t.split())


# --------------------------------------------------------------------------- matching

def match_items(query: str, items: Iterable[Item], course_labels: Optional[dict] = None) -> list[Item]:
    """The open items that `query` names best (several when they tie), soonest first.

    Every number in the query must be in the item's title ("problem set 6" never matches
    Problem Set 5), at least one word must be in the title (a course name alone names no
    item), and at most one word of a 4+ word query may be missing from title + course."""
    q = norm(query)
    words = [w for w in q.split() if w not in _STOP]
    if not words:
        return []
    nums = {w for w in words if w.isdigit()}
    plain = [w for w in words if not w.isdigit()]
    phrase = " ".join(words)
    scored: list[tuple[float, Item]] = []
    for it in items:
        if it.done or is_duplicate(it):
            continue
        title = norm(it.title)
        tt = set(title.split())
        label = (course_labels or {}).get(it.course_id, "")
        ct = set(norm(f"{it.course_name} {label}").split())
        if nums and not nums <= (tt | ct):          # "homework 6 fin 557": 6 in the title, 557 in the course code
            continue
        if nums and not (nums & tt) and any(w.isdigit() for w in tt):
            continue                                # "problem set 6" never matches Problem Set 5
        in_title = sum(1 for w in plain if w in tt)
        in_course = sum(1 for w in plain if w not in tt and w in ct)
        missing = len(plain) - in_title - in_course
        if in_title == 0 and not (nums & tt and not plain):
            continue
        if missing > (1 if len(words) >= 4 else 0):
            continue
        score = (3.0 * in_title + 1.0 * in_course + 2.0 * len(nums & tt) + 1.0 * len(nums - tt)
                 - 2.0 * missing)
        if phrase and f" {phrase} " in f" {title} ":
            score += 5.0
        if title == phrase:
            score += 2.0
        scored.append((score, it))
    if not scored:
        return []
    best = max(s for s, _ in scored)
    top = [it for s, it in scored if s == best]
    far = datetime.max.replace(tzinfo=timezone.utc)
    top.sort(key=lambda i: (i.due_utc or far, i.id))
    return top[:MAX_CANDIDATES]


# --------------------------------------------------------------------------- dates

def _take_time(s: str) -> tuple[Optional[time], bool, str, Optional[str]]:
    """(time or None, whether a time was written, the text without it, day word implied)."""
    m = _AMPM.search(s)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if 1 <= h <= 12:
            h = h % 12 + (12 if m.group(3) == "p" else 0)
            return time(h, mi), True, (s[:m.start()] + " " + s[m.end():]), None
    m = _HHMM.search(s)
    if m:
        return time(int(m.group(1)), int(m.group(2))), True, (s[:m.start()] + " " + s[m.end():]), None
    m = _WORD_TIME.search(s)
    if m:
        w = m.group(1)
        rest = s[:m.start()] + " " + s[m.end():]
        if w in ("noon", "midday"):
            return time(12, 0), True, rest, None
        if w == "this morning":
            return time(9, 0), True, rest, "today"
        if w == "this evening":
            return time(19, 0), True, rest, "today"
        if w == "tonight":
            return None, False, rest, "today"
        return None, False, rest, None          # midnight / end of day: the end of that day
    return None, False, s, None


def parse_when(text: str, now: datetime, tzname: str) -> Optional[tuple[datetime, bool]]:
    """(due UTC, time_known) for "Friday", "tomorrow 5pm", "Dec 2 at 17:00", "in 3 days"..."""
    s = _clean(text).lower()
    if not s:
        return None
    tz = get_tz(tzname)
    today = local_day(now, tzname)
    at, has_time, rest, implied = _take_time(s)
    words = re.sub(r"[^a-z0-9/\- ]", " ", rest).split()
    words = [w for w in words if w not in ("at", "on", "the", "by", "around", "this", "coming")]
    day: Optional[date] = None
    if implied == "today" and not words:
        day = today
    elif words in (["today"], ["tonight"]):
        day = today
    elif words in (["tomorrow"], ["tmrw"], ["tmr"]):
        day = today + timedelta(days=1)
    elif len(words) in (1, 2) and words[-1] in _WEEKDAYS and (len(words) == 1 or words[0] == "next"):
        wd = _WEEKDAYS[words[-1]]
        ahead = (wd - today.weekday()) % 7
        if len(words) == 2 and ahead == 0:
            ahead = 7                                   # "next Friday" on a Friday: a week away
        day = today + timedelta(days=ahead)
    elif len(words) == 3 and words[0] == "in" and words[1].isdigit() and words[2] in ("day", "days"):
        day = today + timedelta(days=int(words[1]))
    elif not words and has_time:
        day = today
    if day is None:
        parsed = parse_date_in_text(text, today, tzname)
        if parsed is None:
            return None
        if has_time or not parsed.time_known:
            day = local_day(parsed.due_utc, tzname)
        else:
            return parsed.due_utc, True
    if at is not None:
        return datetime.combine(day, at, tzinfo=tz).astimezone(timezone.utc), True
    return datetime.combine(day, time(23, 59), tzinfo=tz).astimezone(timezone.utc), False


def _title(raw: str) -> str:
    t = _clean(raw)
    t = re.sub(r"^(?:to|the|my)\s+", "", t, flags=re.I)
    t = t[:MAX_TITLE].strip()
    return (t[:1].upper() + t[1:]) if t else ""


# --------------------------------------------------------------------------- entry point

def parse_checkin(text: str, items: Iterable[Item], now: datetime, tzname: str,
                  course_labels: Optional[dict] = None) -> CheckIn:
    s = _clean(text)
    low = s.lower()
    if not re.search(r"[a-z0-9]", low):
        return CheckIn("unknown", HINT)
    items = list(items)

    m = _DONE_BEFORE.match(low) or _DONE_AFTER.match(low)
    if m and _NOT_DONE.search(low):
        return CheckIn("unknown", NOT_DONE_MSG, query=m.group(1).strip())
    if m:
        what = m.group(1).strip()
        found = match_items(what, items, course_labels)
        if not found:
            return CheckIn("done", f"I couldn't find an open item matching \"{what[:80]}\". "
                                   "Use the title as Canvas shows it (for example \"problem set 6\").", query=what)
        if len(found) == 1:
            return CheckIn("done", "", matches=found, query=what)
        return CheckIn("done", "That could be several items. Which one?", matches=found, query=what)

    if len(low) != len(s):          # a rare letter whose lowercase is longer: keep positions aligned
        s = low
    lead = _DEADLINE_LEAD.sub("", low)
    offset = len(low) - len(lead)
    splits = list(_BY.finditer(lead))
    for sp in reversed(splits):                     # "read the paper by Smith by Friday": the last "by"
        when = parse_when(lead[sp.end():], now, tzname)
        if when is None:
            continue
        title = _title(s[offset:offset + sp.start()])
        if not re.search(r"[A-Za-z0-9]", title):
            return CheckIn("unknown", HINT)
        due, known = when
        if due <= now:
            return CheckIn("error", "That time has already passed. Pick a later day or time.")
        if due > now + timedelta(days=MAX_DAYS_AHEAD):
            return CheckIn("error", "That is more than a year away. Pick an earlier date.")
        return CheckIn("deadline", "", title=title, due_utc=due, time_known=known)
    return CheckIn("unknown", HINT)


def own_item(d: dict) -> Optional[Item]:
    """An Item for a deadline the student set (for the calendar view and the .ics file)."""
    try:
        due = d["due_utc"]
        if not isinstance(due, datetime) or due.tzinfo is None:
            return None
        return Item(id=str(d["id"]), course_id=0, course_name="My deadlines", title=str(d["title"])[:MAX_TITLE],
                    kind="other", source="self", due_utc=due, time_known=bool(d.get("time_known", True)))
    except (KeyError, TypeError):
        return None


def submitted_answer_applies(item: Item, now: datetime) -> bool:
    """A "Submitted? Yes" counts only while the work is past due: a deadline the teacher moved
    later brings it back onto the plan (and the old answer is forgotten)."""
    return item.due_utc is None or item.due_utc <= now
