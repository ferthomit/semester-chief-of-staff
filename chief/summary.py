"""The week at a glance, in the student's own weekly-plan format. Code only, no AI.

    Priorities by Thu 12/10
    1. FIN 551: Team project: Fund pitch book – was due Thu 11/26, 4pm (missing)
    2. FIN 556: Problem Set 6 – Thu 12/3, 1pm
    ...
    Important, not urgent
    1. FIN 556: Valuation project: final report – Wed 12/23, 11:59pm
    ...
    Exam dates: FIN 556 Midterm exam Thu 12/10 (6pm), CS 576 Final exam Wed 12/23

The same decision rule as the plan (chief.scorer), so the summary and the plan never disagree:
- urgent: what is overdue or due in the next 7 days, in the scorer's order;
- important, not urgent: big work further out (exams, projects, 50+ points), including what the
  plan says to start now;
- noise, left out: optional / ungraded / bonus work, readings with no points, class sessions.
At most 5 lines per list. Every line is an item from the data, with its own date: nothing is
invented, and nothing the model wrote appears here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .claims import has_claim
from .dates import to_local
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


def is_major(it: Item) -> bool:
    return it.kind in ("exam", "project") or (it.points or 0) >= 50


def short_when(dt: Optional[datetime], tz: str, time_known: bool = True) -> str:
    """'Wed 12/2, 1pm', 'Wed 12/2, 8:30am', 'Wed 12/2' (time not known)."""
    if dt is None:
        return "no date"
    d = to_local(dt, tz)
    day = f"{d.strftime('%a')} {d.month}/{d.day}"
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


def _title(s: str, n: int = 70) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _tags(r: Ranked) -> list[str]:
    it = r.item
    tags: list[str] = []                 # only what the student must act on (the source is in the details)
    if has_claim(it):
        tags.append("check this date")
    elif any(str(f).startswith("date_warning:") for f in it.flags or []):
        tags.append("check the syllabus date")
    return tags


_SPOKEN_TAG = {"check this date": "check this date", "check the syllabus date": "check the syllabus date"}
HORIZON_DAYS = 21


def _line(r: Ranked, tz: str, labels: dict[int, str]) -> Line:
    it = r.item
    course = labels.get(it.course_id) or it.course_name or "Course"
    if it.due_utc is None:
        when, spoken = "no date in Canvas yet", "with no date in Canvas yet"
    elif r.bucket == "overdue":
        when = f"was due {short_when(it.due_utc, tz, it.time_known)} ({'missing' if it.status == 'missing' else 'overdue'})"
        spoken = f"was due {spoken_when(it.due_utc, tz, it.time_known)}, and is missing"
    else:
        when = short_when(it.due_utc, tz, it.time_known)
        spoken = f"due {spoken_when(it.due_utc, tz, it.time_known)}"
        if (r.bucket == "start_now" and r.start_by_utc is not None   # big work: when to start, not only the due date
                and (to_local(it.due_utc, tz).date() - to_local(r.start_by_utc, tz).date()).days >= 2):
            when += f", start by {short_when(r.start_by_utc, tz, False)}"
            spoken += f", start by {spoken_when(r.start_by_utc, tz, False)}"
    tags = _tags(r)
    said = "".join(f", {_SPOKEN_TAG.get(t, t)}" for t in tags)
    return Line(item_id=it.id, text=f"{course}: {_title(it.title)} – {when}",
                spoken=f"{it.course_name or course}, {_title(it.title)}, {spoken}{said}", tags=tags)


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
                if ev.all_day else short_when(ev.start_utc, tz))
        out.append(f"{when} · {_title(ev.title, 60)}")
        if len(out) >= 5:
            break
    return out


def summarize(ranked: list[Ranked], now: datetime, tz: str, labels: Optional[dict[int, str]] = None,
              incomplete: bool = False, calendar=None) -> Week:
    labels = labels or {}
    ranked = [r for r in ranked if not r.item.done]          # a check-in after ranking: out
    end = to_local(now + timedelta(days=7), tz)

    def due_by_end(r: Ranked) -> bool:
        return r.item.due_utc is not None and to_local(r.item.due_utc, tz).date() <= end.date()

    # Past deadlines Canvas marks missing are set apart (rarely real; often a data error), never first.
    # (Thom, Nov 29: a missed past deadline, group work above all, is most likely a data error:
    # one small "check it" line, never presented as missed.)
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
    for r in sorted((r for r in ranked if r.item.kind == "exam" and r.item.due_utc and r.item.id not in listed
                     and r.item.due_utc <= now + timedelta(days=EXAM_WINDOW_DAYS)), key=lambda r: r.item.due_utc):
        it = r.item
        d = to_local(it.due_utc, tz)
        when = f"{d.strftime('%a')} {d.month}/{d.day}" + (f" ({clock(d)})" if it.time_known else "")
        label = labels.get(it.course_id) or it.course_name or ""
        title = _title(it.title, 50)
        name = title if label and label.lower() in title.lower() else f"{label} {title}".strip()
        exams.append(f"{name} {when}")
        exams_spoken.append(f"{it.course_name or label}, {title}, on {spoken_when(it.due_utc, tz, it.time_known)}")
        if len(exams) >= MAX_EXAMS:
            break
    return Week(urgent_title=f"Priorities by {end.strftime('%a')} {end.month}/{end.day}",
                urgent=[_line(r, tz, labels) for r in urgent_r],
                important=[_line(r, tz, labels) for r in important_r],
                exams=exams,
                spoken_title=f"Priorities by {_DAYS[end.weekday()]}, {_MONTHS[end.month - 1]} {end.day}",
                incomplete=incomplete,
                more_urgent=[_line(r, tz, labels) for r in urgent_all[MAX_LINES:]],
                more_important=max(0, len(important_all) - MAX_LINES),
                exams_spoken=exams_spoken,
                horizon=[_line(r, tz, labels) for r in horizon_r],
                calendar=calendar_notes(calendar, now, tz, end.date()),
                past=[_line(r, tz, labels) for r in past_r])


def more_line(w: Week) -> str:
    """'+4 more due by Thu 12/10: FIN 556: Problem Set 4 (Tue 12/8); ...' (never drops work silently)."""
    if not w.more_urgent:
        return ""
    head = w.urgent_title.replace("Priorities by", f"+{len(w.more_urgent)} more due by")
    parts = [ln.text.replace(" – ", " (", 1) + ")" for ln in w.more_urgent[:8]]
    return f"{head}: " + "; ".join(parts) + (" …" if len(w.more_urgent) > 8 else "")


def horizon_text(ln: Line) -> str:
    """'Tue 12/22 · FIN 520: Valuation project: final report'."""
    course_title, _, when = ln.text.rpartition(" – ")
    return f"{when} · {course_title}" if course_title else ln.text


def past_line(w: Week) -> str:
    if not w.past:
        return ""
    items = "; ".join(ln.text.replace(" – was due ", " (due ").replace(" (missing)", ")").replace(" (overdue)", ")")
                      for ln in w.past[:3])
    n = len(w.past)
    return (f"Canvas marks {n} past deadline{'s' if n > 1 else ''} as missing: {items}. "
            "Check it in Canvas; this is often a data error.")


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
    """What the read-aloud button says: short sentences, dates in words, warnings included."""
    parts = [w.spoken_title + "."] + ([INCOMPLETE] if w.incomplete else [])
    if w.urgent:
        parts += [f"{i}. {ln.spoken}." for i, ln in enumerate(w.urgent, 1)]
    else:
        parts.append("Nothing found." if w.incomplete else "Nothing is due in the next 7 days.")
    if w.more_urgent:
        parts.append(f"And {len(w.more_urgent)} more due by then.")
    if w.important:
        parts.append("Important, not urgent.")
        parts += [f"{i}. {ln.spoken}." for i, ln in enumerate(w.important, 1)]
    if w.exams_spoken:
        parts.append("Exam dates: " + "; ".join(w.exams_spoken) + ".")
    return " ".join(parts)
