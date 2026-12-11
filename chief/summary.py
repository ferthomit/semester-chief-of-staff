"""The week at a glance, in the student's own weekly-plan format. Code only, no AI.

    Priorities by Thu 12/10
    1. FIN 556: Problem Set 6 – Thu 12/3, 1pm
    ...
    Important, not urgent
    1. FIN 556: Valuation project: final report – Wed 12/23, 11:59pm
    ...
    Exam dates: FIN 556 Midterm exam Thu 12/10 (6pm), CS 576 Final exam Wed 12/23

The same decision rule as the plan (chief.scorer), so the summary and the plan never disagree:
- urgent: what is due in the next 7 days (through the title day), in the scorer's order; past deadlines
  Canvas marks missing are listed apart in `past` ("Past due, no submission on Canvas", Submitted? Yes / No),
  never ranked first;
- important, not urgent: big work further out (exams, projects, 50+ points), including what the
  plan says to start now;
- noise, left out: optional / ungraded / bonus work, readings with no points, class sessions.
At most 5 lines per list. Every line is an item from the data, with its own date: nothing is
invented, and nothing the model wrote appears here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from .claims import has_claim
from .dates import far_off, to_local
from .models import Item, Ranked

MAX_LINES = 5
MAX_EXAMS = 6
EXAM_WINDOW_DAYS = 60
URGENT_BUCKETS = ("overdue", "today", "this_week")
IMPORTANT_BUCKETS = ("start_now", "later")
_NOISE = re.compile(r"\b(optional|ungraded|not graded|bonus|extra credit)\b", re.I)
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass
class Line:
    item_id: str
    text: str                    # "FIN 556: Problem Set 6 – Thu 12/3, 1pm"
    spoken: str                  # "Derivatives and Financial Engineering, Problem Set 6, Thursday, December 3, at 1 PM"
    tags: list[str] = field(default_factory=list)   # "from the syllabus", "start now", "check this date", ...


@dataclass
class Week:
    urgent_title: str            # "Priorities by Thu 12/10" (through the end of that day)
    urgent: list[Line]
    important: list[Line]
    exams: list[str]             # "FIN 556 Midterm exam Thu 12/10 (6pm)"
    spoken_title: str = ""
    incomplete: bool = False     # some courses could not be loaded: never say "nothing is due"
    more_urgent: list[Line] = field(default_factory=list)   # due by the title day, beyond the top 5
    more_important: int = 0      # big work further out, beyond the top 5
    exams_spoken: list[str] = field(default_factory=list)
    horizon: list[Line] = field(default_factory=list)       # the rest of the next 3 weeks, by date
    calendar: list[str] = field(default_factory=list)       # "Mon 11/30, 10:30am · Bridgewater interview" (own calendar)
    past: list[Line] = field(default_factory=list)          # past deadlines Canvas marks missing: probably a data error

    @property
    def empty(self) -> bool:
        return not (self.urgent or self.important or self.exams)


def is_noise(it: Item) -> bool:
    """Left out of the summary (still in the plan): class sessions, and ungraded readings or
    work whose title says optional / ungraded / bonus. Anything worth points stays in."""
    if it.kind == "event":
        return True
    if it.points:
        return False
    return it.kind == "reading" or bool(_NOISE.search((it.title or "").replace("_", " ")))


# Feedback, Dec 4: "Class participation is an assignment. It has no due date. It's not helpful to
# have it shown." Courses put participation or attendance in Canvas as an undated assignment only
# to weight the grade: nothing to do or submit, so it is left off the plan. It stays in the data
# (the chat can still answer about it); a dated one is kept (it may be a real reflection or form).
_STANDING_GRADE = re.compile(r"\b(?:class\s+|course\s+|in-class\s+)?(?:participation|attendance)\b", re.I)


def is_standing_grade(it) -> bool:
    return it.due_utc is None and bool(_STANDING_GRADE.search((it.title or "").replace("_", " ")))


def is_major(it: Item) -> bool:
    return it.kind in ("exam", "project") or (it.points or 0) >= 50


def short_when(dt: Optional[datetime], tz: str, time_known: bool = True, now: Optional[datetime] = None) -> str:
    """'Wed 12/2, 1pm', 'Wed 12/2, 8:30am', 'Wed 12/2' (time not known); 'Fri 12/3/2027, 1pm'
    when the date is more than about 6 months from `now`."""
    if dt is None:
        return "no date"
    d = to_local(dt, tz)
    day = f"{d.strftime('%a')} {d.month}/{d.day}" + (f"/{d.year}" if far_off(dt, now) else "")
    return f"{day}, {clock(d)}" if time_known else day


def clock(d: datetime) -> str:
    h = d.hour % 12 or 12
    return f"{h}{'' if d.minute == 0 else f':{d.minute:02d}'}{'am' if d.hour < 12 else 'pm'}"


def spoken_when(dt: Optional[datetime], tz: str, time_known: bool = True) -> str:
    """'Thursday, December 3, at 1 PM' (for reading aloud)."""
    if dt is None:
        return "no date"
    d = to_local(dt, tz)
    day = f"{_DAYS[d.weekday()]}, {_MONTHS[d.month - 1]} {d.day}"
    if not time_known:
        return day
    h = d.hour % 12 or 12
    mins = "" if d.minute == 0 else f":{d.minute:02d}"
    return f"{day}, at {h}{mins} {'AM' if d.hour < 12 else 'PM'}"


def natural_when(dt: Optional[datetime], now: datetime, tz: str, time_known: bool = True) -> str:
    """How a person says a due date: 'today at 5 PM', 'tomorrow at noon', 'Wednesday at 9 AM',
    'Sunday night' (11:59 PM), 'Monday, December 14' (a week or more away), 'Friday, December 3,
    2027' (more than about 6 months away)."""
    if dt is None:
        return "with no date yet"
    d, today = to_local(dt, tz), to_local(now, tz).date()
    gap = (d.date() - today).days
    if gap == 0:
        day = "today"
    elif gap == 1:
        day = "tomorrow"
    elif 1 < gap < 7:
        day = _DAYS[d.weekday()]
    elif gap == 7:
        day = f"next {_DAYS[d.weekday()]}"           # exactly a week out: the only unambiguous "next"
    else:
        day = f"{_DAYS[d.weekday()]}, {_MONTHS[d.month - 1]} {d.day}" + (f", {d.year}" if far_off(dt, now) else "")
    if not time_known:
        return day
    if d.hour == 0 and d.minute == 0:                  # 12:00 AM Friday = the end of Thursday
        prev = natural_when(dt - timedelta(minutes=1), now, tz, False)
        if prev == "today":
            return "tonight at midnight"
        return f"{prev}, end of day" if "," in prev else f"{prev} night at midnight"
    if d.hour == 23 and d.minute >= 59:
        return "tonight" if gap == 0 else f"{day} night" if "," not in day else f"{day}, end of day"
    if d.hour == 12 and d.minute == 0:
        return f"{day} at noon"
    h = d.hour % 12 or 12
    mins = "" if d.minute == 0 else f":{d.minute:02d}"
    return f"{day} at {h}{mins} {'AM' if d.hour < 12 else 'PM'}"


def _say_title(title: str) -> str:
    """A title as a voice should read it: no '#', no underscores, no bracketed codes."""
    raw = str(title or "")
    t = re.sub(r"\[[^\]]*\d[^\]]*\]|\((?=[^)]*\d)[A-Z0-9_.\- ]{2,}\)", " ", raw).replace("_", " ")
    t = re.sub(r"#\s*(\d)", r"\1", t)
    return " ".join(t.split()) or " ".join(raw.replace("_", " ").split())


def _title(s: str, n: int = 70) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


# A deadline found only in a syllabus (not posted in Canvas) is labelled wherever it shows: syllabus
# dates are often out of date, so the student should know where the date came from.
SYLLABUS_ONLY = "only in the syllabus, may be wrong"
FINAL_CHECK = "outside exam week: check it on finalexams.mit.edu"   # a pasted final dated off exam week
FINAL_ANNOUNCED = "from a course announcement: check it on finalexams.mit.edu"   # no pasted schedule behind it
FINAL_DISPUTED = "a course announcement may change it: check with the teaching team"
FINAL_RECHECK = "a later paste could not be read for it: check it on finalexams.mit.edu"


def final_tags(it) -> list[str]:
    """The tags of a final from the Registrar's schedule or a course announcement (chief/finals.py)."""
    if getattr(it, "source", "") != "registrar":
        return []
    flags = [str(f) for f in it.flags or []]
    return ([FINAL_CHECK] if any(f.startswith("final_note:") for f in flags) else []) \
        + ([FINAL_ANNOUNCED] if any(f.startswith("final_from:") for f in flags) else []) \
        + ([FINAL_DISPUTED] if any(f.startswith("final_check:") for f in flags) else []) \
        + ([FINAL_RECHECK] if any(f.startswith("final_recheck:") for f in flags) else [])


def _tags(r: Ranked) -> list[str]:
    it = r.item
    tags: list[str] = []                 # only what the student must act on (the source is in the details)
    if has_claim(it) and FINAL_DISPUTED not in final_tags(it):
        tags.append("check this date")
    elif any(str(f).startswith("date_warning:") for f in it.flags or []):
        tags.append("check the syllabus date")     # a vague date (checks panel: "Dates another source disagrees with")
    if it.source == "syllabus":
        tags.append(SYLLABUS_ONLY)
    tags += final_tags(it)
    return tags


_SPOKEN_TAG = {"check this date": "check this date", "check the syllabus date": "check the syllabus date",
               SYLLABUS_ONLY: "only in the syllabus, so it may be wrong",
               FINAL_CHECK: "outside exam week, so check it",
               FINAL_ANNOUNCED: "from a course announcement, so check it",
               FINAL_DISPUTED: "a course announcement may change it, so check with the teaching team",
               FINAL_RECHECK: "a later paste could not be read for it, so check it"}
HORIZON_DAYS = 21


def _line(r: Ranked, tz: str, labels: dict[int, str], now: Optional[datetime] = None,
          spoken_names: Optional[dict[int, tuple]] = None) -> Line:
    it = r.item
    course = labels.get(it.course_id) or it.course_name or "Course"
    say_course, course_title, number = ((spoken_names or {}).get(it.course_id) or (it.course_name or "", "", ""))[:3]
    from .names import strip_course
    title = strip_course(it.title, course_title, number)   # "Financial Engineering Project #3" -> "Project #3"
    now = now or datetime.now(timezone.utc)
    if it.due_utc is None:
        when, spoken = "no date in Canvas yet", "with no date in Canvas yet"
    elif r.bucket == "overdue":
        when = f"was due {short_when(it.due_utc, tz, it.time_known, now)} ({'missing' if it.status == 'missing' else 'overdue'})"
        spoken = f"was due {natural_when(it.due_utc, now, tz, it.time_known)}"
    else:
        when = short_when(it.due_utc, tz, it.time_known, now)
        on = "on " if it.kind == "exam" and not natural_when(it.due_utc, now, tz, it.time_known).startswith(("today", "tomorrow", "tonight")) else ""
        spoken = f"{'' if it.kind == 'exam' else 'due '}{on}{natural_when(it.due_utc, now, tz, it.time_known)}"
        if (r.bucket == "start_now" and r.start_by_utc is not None   # big work: when to start, not only the due date
                and (to_local(it.due_utc, tz).date() - to_local(r.start_by_utc, tz).date()).days >= 2):
            when += f", start by {short_when(r.start_by_utc, tz, False, now)}"
            start = natural_when(r.start_by_utc, now, tz, False)
            spoken += "; start it today" if start == "today" or r.start_by_utc <= now else f"; start by {start}"
    tags = _tags(r)
    said = "".join(f", {_SPOKEN_TAG.get(t, t)}" for t in tags)
    return Line(item_id=it.id, text=f"{course}: {_title(title)} – {when}",
                spoken=f"{say_course or course}: {_say_title(_title(title))}, {spoken}{said}", tags=tags)


INCOMPLETE = "Some courses could not be loaded, so this list may be incomplete."
_CAL_IMPORTANT = re.compile(r"\b(interviews?|deadlines?|due|exams?|midterms?|finals?|presentations?|pitch|recruiting|"
                            r"career fair|coffee chat|superday|defen[cs]e|offer)\b", re.I)


def calendar_notes(events, now: datetime, tz: str, end_day) -> list[str]:
    """Important events from the student's own calendar (Outlook/Google link) in the coming week."""
    out = []
    for ev in sorted(events or [], key=lambda e: e.start_utc):
        if getattr(ev, "source", "") != "ics" or not _CAL_IMPORTANT.search(ev.title or ""):
            continue
        if ev.start_utc < now - timedelta(hours=1) or to_local(ev.start_utc, tz).date() > end_day:
            continue
        when = (f"{to_local(ev.start_utc, tz).strftime('%a')} {to_local(ev.start_utc, tz).month}/{to_local(ev.start_utc, tz).day}"
                if ev.all_day else short_when(ev.start_utc, tz, now=now))
        out.append(f"{when} · {_title(ev.title, 60)}")
        if len(out) >= 5:
            break
    return out


def summarize(ranked: list[Ranked], now: datetime, tz: str, labels: Optional[dict[int, str]] = None,
              incomplete: bool = False, calendar=None,
              spoken_names: Optional[dict[int, tuple]] = None,
              tbd_finals: Optional[dict[int, tuple]] = None) -> Week:
    """`tbd_finals`: {course id: (exam week, spoken exam week)} for MIT courses with a final in exam week
    and no date yet (chief/finals.py): listed under the exam dates as "Final exam: exam week ..., date not added yet",
    unless the course already has a dated final exam."""
    labels = labels or {}

    def L(r: Ranked) -> Line:
        return _line(r, tz, labels, now, spoken_names)
    ranked = [r for r in ranked if not r.item.done]          # a check-in after ranking: out
    end = to_local(now + timedelta(days=7), tz)

    def due_by_end(r: Ranked) -> bool:
        return r.item.due_utc is not None and to_local(r.item.due_utc, tz).date() <= end.date()

    # Past deadlines Canvas marks missing are set apart (rarely real; often a data error), never first.
    # (Thom, Nov 29: a missed past deadline, group work above all, is most likely a data error:
    # listed apart under "Past due, no submission on Canvas" (Submitted? Yes / No), never presented as missed.)
    past_r = [r for r in ranked if r.bucket == "overdue" and not is_noise(r.item)]
    # Urgent: due within 7 days (through the end of the title day), in the scorer's order.
    urgent_all = [r for r in ranked if not is_noise(r.item) and r.bucket != "overdue"
                  and (r.bucket in URGENT_BUCKETS or (r.bucket in IMPORTANT_BUCKETS and due_by_end(r)))]
    urgent_ids = {r.item.id for r in urgent_all}
    # Important: big work further out, soonest first.
    def undated_major(r: Ranked) -> bool:  # a graded final with no Canvas date yet must not vanish...
        it = r.item
        if not (r.bucket == "no_date" and it.kind in ("exam", "project") and (it.points or 0) >= 50):
            return False
        from .normalize import _exam_keywords, similar_titles
        for o in ranked:                    # ...unless the same work is already listed with a date
            oi = o.item
            if oi.due_utc is None or oi.course_id != it.course_id or oi.id == it.id:
                continue
            if similar_titles(oi.title, it.title) or (it.kind == oi.kind == "exam"
                                                      and _exam_keywords(oi.title) & _exam_keywords(it.title)):
                return False
        return True

    important_all = [r for r in ranked if (r.bucket in IMPORTANT_BUCKETS or undated_major(r))
                     and r.item.id not in urgent_ids and is_major(r.item) and not is_noise(r.item)]
    important_all.sort(key=lambda r: r.item.due_utc or now + timedelta(days=3650))
    urgent_r, important_r = urgent_all[:MAX_LINES], important_all[:MAX_LINES]
    listed = urgent_ids | {r.item.id for r in important_r}
    # On the horizon: the rest of the next 3 weeks, by date.
    horizon_r = sorted((r for r in ranked if r.item.id not in listed and r.bucket in IMPORTANT_BUCKETS
                        and not is_noise(r.item) and r.item.due_utc
                        and r.item.due_utc <= now + timedelta(days=HORIZON_DAYS)), key=lambda r: r.item.due_utc)[:6]
    listed |= {r.item.id for r in horizon_r}
    exams, exams_spoken = [], []
    # A past exam Canvas marks missing is only in the past-due list, never under exams.
    for r in sorted((r for r in ranked if r.item.kind == "exam" and r.item.due_utc and r.item.id not in listed
                     and r.bucket != "overdue"
                     and r.item.due_utc <= now + timedelta(days=EXAM_WINDOW_DAYS)), key=lambda r: r.item.due_utc):
        it = r.item
        d = to_local(it.due_utc, tz)
        when = short_when(it.due_utc, tz, False, now) + (f" ({clock(d)})" if it.time_known else "")
        label = labels.get(it.course_id) or it.course_name or ""
        cs = ((spoken_names or {}).get(it.course_id) or ("", "", ""))
        from .names import strip_course
        title = _title(strip_course(it.title, cs[1], cs[2]), 50)
        name = f"{label} {title}".strip()
        tags = (["check this date"] if has_claim(it) and FINAL_DISPUTED not in final_tags(it) else []) \
            + ([SYLLABUS_ONLY] if it.source == "syllabus" else []) + final_tags(it)
        exams.append(f"{name} {when}" + "".join(f" ({t})" for t in tags))
        say = ((spoken_names or {}).get(it.course_id) or (it.course_name or label, ""))[0]
        exams_spoken.append(f"{say}: {_say_title(title)}, {natural_when(it.due_utc, now, tz, it.time_known)}"
                            + "".join(f", {_SPOKEN_TAG[t]}" for t in tags))
        if len(exams) >= MAX_EXAMS:
            break
    # tbd_finals already leaves out a course whose own final is dated from exam week on
    # (finals.tbd_courses); a placeholder "Final Exam" dated before it keeps the TBD line.
    for cid, (span, said) in sorted((tbd_finals or {}).items(), key=lambda kv: str(labels.get(kv[0]) or kv[0])):
        if len(exams) >= MAX_EXAMS:
            break
        label = labels.get(cid) or ""
        exams.append(f"{label} Final exam: exam week {span}, date not added yet (🎓 Finals)".strip())
        say = ((spoken_names or {}).get(cid) or (label, ""))[0]
        exams_spoken.append(f"{say}: final exam in exam week, {said}, its date is not added yet")
    return Week(urgent_title=f"Priorities by {end.strftime('%a')} {end.month}/{end.day}",
                urgent=[L(r) for r in urgent_r],
                important=[L(r) for r in important_r],
                exams=exams,
                spoken_title=f"Priorities by {_DAYS[end.weekday()]}, {_MONTHS[end.month - 1]} {end.day}",
                incomplete=incomplete,
                more_urgent=[L(r) for r in urgent_all[MAX_LINES:]],
                more_important=max(0, len(important_all) - MAX_LINES),
                exams_spoken=exams_spoken,
                horizon=[L(r) for r in horizon_r],
                calendar=calendar_notes(calendar, now, tz, end.date()),
                past=[L(r) for r in past_r])


def more_line(w: Week) -> str:
    """'+4 more due by Thu 12/10: FIN 556: Problem Set 4 (Tue 12/8); ...' (never drops work silently)."""
    if not w.more_urgent:
        return ""
    head = w.urgent_title.replace("Priorities by", f"+{len(w.more_urgent)} more due by")
    parts = [ln.text.replace(" – ", " (", 1) + (f", {', '.join(ln.tags)})" if ln.tags else ")")
             for ln in w.more_urgent[:8]]
    return f"{head}: " + "; ".join(parts) + (" …" if len(w.more_urgent) > 8 else "")


def horizon_text(ln: Line) -> str:
    """'Tue 12/22 · FIN 520: Valuation project: final report', then its tags ("(check this date)")."""
    course_title, _, when = ln.text.rpartition(" – ")
    tags = "".join(f" ({t})" for t in ln.tags)
    return (f"{when} · {course_title}" if course_title else ln.text) + tags


def past_line(w: Week) -> str:
    if not w.past:
        return ""
    items = "; ".join(ln.text.replace(" – was due ", " (due ").replace(" (missing)", ")").replace(" (overdue)", ")")
                      for ln in w.past[:3])
    n = len(w.past)
    if n > 3:
        items += f"; +{n - 3} more (in the app)"
    return (f"Canvas marks {n} past deadline{'s' if n > 1 else ''} as missing: {items}. "
            "Submitted it (or your team did)? Answer “Submitted?” in the app to clear it.")


def _numbered(lines: list[Line]) -> list[str]:
    return [f"{i}. {ln.text}" + (f" ({', '.join(ln.tags)})" if ln.tags else "") for i, ln in enumerate(lines, 1)]


def text(w: Week) -> str:
    """The plain-text block (email, plan.md, read-aloud fallback)."""
    out = [w.urgent_title] + ([INCOMPLETE] if w.incomplete else [])
    out += _numbered(w.urgent) or ["Nothing found." if w.incomplete else "Nothing is due in the next 7 days."]
    if w.more_urgent:
        out.append(more_line(w))
    out += ["", "Important, not urgent"] + (_numbered(w.important) or ["Nothing big further out."])
    if w.calendar:
        out += ["", "From your calendar"] + [f"- {c}" for c in w.calendar]
    if w.horizon:
        out += ["", "On the horizon"] + [f"- {horizon_text(ln)}" for ln in w.horizon]
    if w.exams:
        out += ["", "Exam dates: " + ", ".join(w.exams)]
    if w.past:
        out += ["", past_line(w)]
    return "\n".join(out)


def spoken(w: Week) -> str:
    """What the read-aloud button says, the way a person would brief you: short names, days in
    words, the top few things, then what is coming. Past 'missing' items are not read out
    (usually a data error; they stay on screen)."""
    parts = []
    if w.incomplete:
        parts.append("Heads up: some courses didn't load, so this may be incomplete.")
    n = len(w.urgent) + len(w.more_urgent)
    by = w.spoken_title.replace("Priorities by ", "")
    if n:
        parts.append(f"You have {n} thing{'s' if n > 1 else ''} due by {by}." if n > 1
                     else f"You have one thing due by {by}.")
        lead = ["First", "Then", "After that"]
        for i, ln in enumerate(w.urgent[:3]):
            parts.append(f"{lead[i]}, {ln.spoken}.")
        rest = n - min(3, len(w.urgent))
        if rest:
            parts.append(f"Plus {rest} more on screen.")
    else:
        parts.append("Nothing found this week." if w.incomplete else "Nothing is due this week.")
    if w.important:
        parts.append("Bigger things coming up: " + "; ".join(ln.spoken for ln in w.important[:3]) + ".")
    if w.exams_spoken:
        parts.append("Exams later: " + "; ".join(w.exams_spoken[:3]) + ".")
    if w.calendar:
        parts.append(f"Your calendar also has {len(w.calendar)} event{'s' if len(w.calendar) > 1 else ''} "
                     "worth a look this week.")
    return " ".join(parts)
