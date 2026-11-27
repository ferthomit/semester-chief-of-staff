"""Raw Canvas-shaped dicts -> Items, Announcements, CalendarEvents. Plus de-duplication.

Pure functions, no network, no LLM. Used by the agent's tools, the scorer-only plan,
the Deadlines tab, the MCP server and the evals.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from typing import Any, Iterable, Optional

from . import guard
from .dates import parse_iso
from .models import Announcement, CalendarEvent, Course, Item

ONLINE_TYPES = {"online_upload", "online_text_entry", "online_url", "online_quiz", "media_recording", "student_annotation"}

_KIND_RULES: list[tuple[str, re.Pattern]] = [
    ("exam", re.compile(r"\b(exams?|midterms?|mid-terms?|final exams?|finals?(?! (report|project|paper|presentation|draft|memo|deliverable))|tests?)\b", re.I)),
    ("quiz", re.compile(r"\b(quiz|quizzes|pop quiz|check-?in quiz)\b", re.I)),
    ("project", re.compile(r"\b(projects?|reports?|presentations?|pitch(es)?|proposals?|papers?|thesis|capstone|deliverables?|milestones?|memos?|drafts?|posters?|portfolio|hackathon)\b", re.I)),
    ("case_prep", re.compile(r"\b(cases?|case stud(y|ies)|case prep|prep|preparation)\b", re.I)),
    ("reading", re.compile(r"\b(readings?|read|chapters?|articles?|pre-?reads?|videos?|watch)\b", re.I)),
    ("assignment", re.compile(r"\b(problem sets?|psets?\s*\d*|ps ?\d+|homeworks?|hw ?\d*|assignments?|exercises?|labs?|worksheets?|notebooks?|write-?ups?|essays?|reflections?)\b", re.I)),
    ("event", re.compile(r"\b(attendance|guest lectures?|lectures?|office hours|sessions?|workshops?|seminars?|review sessions?|events?|career fair)\b", re.I)),
]


def guess_kind(title: str, submission_types: Iterable[str] = (), is_quiz: bool = False, points: Optional[float] = None) -> str:
    if is_quiz:
        return "quiz"
    for kind, rx in _KIND_RULES:
        if rx.search(title or ""):
            return kind
    st = set(submission_types or [])
    if st & {"online_quiz"}:
        return "quiz"
    if st and st <= {"not_graded"}:
        return "reading"
    return "assignment" if (points or 0) > 0 or (st & ONLINE_TYPES) else "other"


def _status(raw: dict[str, Any], due: Optional[datetime], now: datetime) -> str:
    sub = raw.get("submission") or {}
    if not isinstance(sub, dict):
        sub = {}
    if sub.get("excused"):
        return "excused"
    state = str(sub.get("workflow_state") or "")
    if state == "graded" and (sub.get("submitted_at") or sub.get("score") is not None or sub.get("grade")):
        return "graded"
    if state in ("submitted", "pending_review"):
        return "submitted"
    if state == "graded":
        return "graded"
    if sub.get("missing"):
        return "missing"
    types = set(raw.get("submission_types") or [])
    if due and due < now and (types & ONLINE_TYPES) and not sub.get("submitted_at"):
        return "missing"
    return "open"


def course_map(courses: list[dict[str, Any]]) -> dict[int, Course]:
    out = {}
    for c in courses:
        try:
            cid = int(c["id"])
        except (KeyError, TypeError, ValueError):
            continue
        name = guard.plain(str(c.get("name") or ""), 200) or f"Course {cid}"
        out[cid] = Course(id=cid, name=name, code=str(c.get("course_code") or "")[:60])
    return out


def assignment_item(raw: dict[str, Any], course: Course, now: datetime) -> Optional[Item]:
    try:
        aid = int(raw["id"])
    except (KeyError, TypeError, ValueError):
        return None
    title = guard.plain(str(raw.get("name") or ""), 300) or "(untitled)"
    due = parse_iso(raw.get("due_at"))
    pts = raw.get("points_possible")
    try:
        pts = float(pts) if pts is not None else None
    except (TypeError, ValueError):
        pts = None
    visible, hidden = guard.to_text(raw.get("description"), 20000)
    flags = []
    findings = guard.scan(visible, hidden) + guard.scan(title)
    if findings:
        flags.append("suspicious_text")
    if raw.get("published") is False:
        flags.append("unpublished")
    url = raw.get("html_url")
    url = str(url) if isinstance(url, str) and url.startswith("https://") else None
    return Item(
        id=f"canvas:{course.id}:{aid}",
        course_id=course.id,
        course_name=course.name,
        title=title,
        kind=guess_kind(title, raw.get("submission_types") or [], bool(raw.get("is_quiz_assignment")), pts),
        source="canvas_assignment",
        due_utc=due,
        time_known=True,
        points=pts,
        status=_status(raw, due, now),
        url=url,
        description=visible[:4000],
        flags=flags,
    )


def syllabus_item_id(course_id: int, title: str, quote: str) -> str:
    h = hashlib.sha1(f"{course_id}|{title.strip().lower()}|{' '.join(quote.split()).lower()}".encode()).hexdigest()[:10]
    return f"syllabus:{course_id}:{h}"


def announcement(raw: dict[str, Any], courses: dict[int, Course]) -> Optional[Announcement]:
    cc = str(raw.get("context_code") or "")
    try:
        cid = int(cc.split("_", 1)[1])
    except (IndexError, ValueError):
        return None
    course = courses.get(cid)
    visible, hidden = guard.to_text(raw.get("message"), 12000)
    title = guard.plain(str(raw.get("title") or ""), 300)
    findings = guard.scan(visible, hidden) + guard.scan(title)
    author = raw.get("author") or {}
    return Announcement(
        id=f"announcement:{raw.get('id')}",
        course_id=cid,
        course_name=course.name if course else f"Course {cid}",
        title=title,
        text=visible,
        posted_utc=parse_iso(raw.get("posted_at")),
        author=str(author.get("display_name") or "")[:100] if isinstance(author, dict) else "",
        flags=[f"{f['rule']}{' (hidden text)' if f['hidden'] else ''}" for f in findings],
    )


EXAM_EVENT_RE = re.compile(r"\b(exam|midterm|final|quiz|presentation|test)\b", re.I)


def calendar_event(raw: dict[str, Any], courses: dict[int, Course]) -> Optional[CalendarEvent]:
    start = parse_iso(raw.get("start_at"))
    if start is None:
        return None
    cc = str(raw.get("context_code") or "")
    cid = None
    if cc.startswith("course_"):
        try:
            cid = int(cc.split("_", 1)[1])
        except ValueError:
            cid = None
    return CalendarEvent(
        id=f"event:{raw.get('id')}",
        title=guard.plain(str(raw.get("title") or ""), 200) or "(no title)",
        start_utc=start,
        end_utc=parse_iso(raw.get("end_at")),
        course_id=cid,
        location=guard.plain(str(raw.get("location_name") or ""), 200),
        source="canvas",
    )


def event_item(ev: CalendarEvent, courses: dict[int, Course]) -> Optional[Item]:
    """Canvas calendar events that are exams/presentations become deadlines too
    (instructors often post the exam only as a calendar event). Review sessions don't."""
    if ev.course_id is None or not EXAM_EVENT_RE.search(ev.title) or re.search(r"\breview\b|\boffice hours?\b", ev.title, re.I):
        return None
    course = courses.get(ev.course_id)
    return Item(
        id=ev.id,
        course_id=ev.course_id,
        course_name=course.name if course else f"Course {ev.course_id}",
        title=ev.title,
        kind=guess_kind(ev.title),
        source="calendar_event",
        due_utc=ev.start_utc,
        time_known=True,
        status="open",
        description=f"Calendar event{(' at ' + ev.location) if ev.location else ''}.",
    )


# ---------------------------------------------------------------------------
# De-duplication
# ---------------------------------------------------------------------------

_STOP = {"the", "a", "an", "of", "and", "for", "to", "due", "on", "in", "submit", "submission", "final", "your"}


def _tokens(title: str) -> set[str]:
    low = re.sub(r"problem\s+set", "problemset", title.lower())
    words = re.findall(r"[a-z]+|\d+", low)
    out = set()
    for w in words:
        if w in _STOP:
            continue
        w = {"pset": "problemset", "ps": "problemset", "hw": "homework"}.get(w, w)
        if w.isdigit():
            w = str(int(w))  # "06" == "6"
        out.add(w)
    # "problem set 6" and "ps6"/"pset 6" should match
    joined = " ".join(words)
    m = re.search(r"\b(?:problemset|pset|ps|hw|homework|assignment)\s*#?\s*(\d+)", joined)
    if m:
        out.add(f"#{m.group(1)}")
    return out


def similar_titles(a: str, b: str) -> bool:
    na, nb = " ".join(a.lower().split()), " ".join(b.lower().split())
    if na == nb:
        return True
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    # Numbered items must agree on the number ("Problem Set 6" vs "Problem Set 7").
    nums_a = {t for t in ta if t.isdigit() or t.startswith("#")}
    nums_b = {t for t in tb if t.isdigit() or t.startswith("#")}
    if nums_a and nums_b and not (nums_a & nums_b):
        return False
    jac = len(ta & tb) / len(ta | tb)
    return jac >= 0.6 or (min(len(ta), len(tb)) >= 2 and (ta <= tb or tb <= ta))


_SOURCE_RANK = {"canvas_assignment": 0, "calendar_event": 1, "syllabus": 2}


def dedupe(items: list[Item], window_hours: float = 36.0) -> list[Item]:
    """Flag duplicates (same course, similar title, due within `window_hours`) with
    'duplicate_of:<id>'. The kept copy is the most authoritative: a Canvas assignment
    beats a calendar event beats a syllabus line; among equals, the one with points /
    the lower id. Returns the same list (items mutated in place)."""
    ordered = sorted(items, key=lambda i: (_SOURCE_RANK.get(i.source, 9), i.points is None, i.id))
    kept: list[Item] = []
    for it in ordered:
        if any(f.startswith("duplicate_of:") for f in it.flags):
            continue
        dup_of = None
        for k in kept:
            if k.course_id != it.course_id:
                continue
            if k.due_utc and it.due_utc:
                if abs((k.due_utc - it.due_utc).total_seconds()) > window_hours * 3600:
                    continue
            elif k.due_utc or it.due_utc:
                continue
            if similar_titles(k.title, it.title):
                dup_of = k
                break
        if dup_of:
            it.flags.append(f"duplicate_of:{dup_of.id}")
            # If the dropped copy says "done", trust it for the kept one too
            # (e.g. the same work posted twice and submitted under one of them).
            if it.done and not dup_of.done:
                dup_of.status = it.status
        else:
            kept.append(it)
    return items


def is_duplicate(item: Item) -> bool:
    return any(f.startswith("duplicate_of:") for f in item.flags)
