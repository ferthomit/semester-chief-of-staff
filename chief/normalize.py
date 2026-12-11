"""Raw Canvas-shaped dicts -> Items, Announcements, CalendarEvents. Plus de-duplication.

Pure functions, no network, no LLM. Used by the agent's tools, the scorer-only plan,
the Deadlines tab, the MCP server and the evals.
"""
from __future__ import annotations

import bisect
import hashlib
import math
import re
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from . import guard
from .dates import DEFAULT_TZ, end_of_local_day, local_day, parse_iso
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


# A title word alone does not make graded work an exam or a project (they get days of lead
# time): it also needs the points (MAJOR_MIN_POINTS or more) or an exam/project assignment
# group. "Exam prep reading" (5 pts) must not outrank a 160-pt project. Unknown or zero points
# (calendar events, syllabus lines, Canvas placeholders) keep the keyword.
MAJOR_KINDS = ("exam", "project")
MAJOR_MIN_POINTS = 20.0
# Words after "exam"/"midterm"/"final"/"test" that name something ABOUT the exam, not the exam.
_ABOUT_THE_EXAM = re.compile(
    r"\b(?:exams?|midterms?|mid-terms?|finals?|tests?)[\s\-]+(?:prep(?:aration)?|practice|review|style|"
    r"reading|registration|sign-?up|logistics|info(?:rmation)?|guide|room|seating|reflection|corrections?|"
    r"wrapper|survey|accommodations?)\b", re.I)
_NOT_AN_EXAM = re.compile(r"\b(?:unit|a/b|integration)\s+tests?\b|\btests?\s+(?:cases?|suites?|data|files?|coverage)\b", re.I)
_MAJOR_GROUP = re.compile(r"\b(?:exams?|midterms?|finals?|tests?|projects?|papers?|presentations?|capstone)\b", re.I)


def guess_kind(title: str, submission_types: Iterable[str] = (), is_quiz: bool = False, points: Optional[float] = None,
               group: str = "") -> str:
    if is_quiz:
        return "quiz"
    title = (title or "").replace("_", " ")    # "Case_Prep_Optional": \b needs word breaks
    major_group = bool(group) and bool(_MAJOR_GROUP.search(group))
    major_points = points is None or points == 0 or points >= MAJOR_MIN_POINTS
    for kind, rx in _KIND_RULES:
        if not rx.search(title):
            continue
        if kind == "exam" and not major_group and (_ABOUT_THE_EXAM.search(title) or _NOT_AN_EXAM.search(title)):
            continue
        if kind in MAJOR_KINDS and not (major_points or major_group):
            return "assignment"          # graded, but too small for days of lead time
        return kind
    st = set(submission_types or [])
    if st & {"online_quiz"}:
        return "quiz"
    if st and st <= {"not_graded"}:
        return "reading"
    return "assignment" if (points or 0) > 0 or (st & ONLINE_TYPES) else "other"


def _group_name(raw: dict[str, Any]) -> str:
    """The assignment group's name when the data carries it (Canvas include[]=assignment_group)."""
    g = raw.get("assignment_group")
    name = g.get("name") if isinstance(g, dict) else raw.get("assignment_group_name")
    return str(name)[:100] if isinstance(name, str) else ""


def _submission_types(raw: dict[str, Any]) -> set[str]:
    """Canvas gives a list of strings; anything else (a string, nested lists) is ignored."""
    v = raw.get("submission_types")
    return {t for t in v if isinstance(t, str)} if isinstance(v, list) else set()


def _status(raw: dict[str, Any], due: Optional[datetime], now: datetime) -> str:
    sub = raw.get("submission") or {}
    if not isinstance(sub, dict):
        sub = {}
    if sub.get("excused"):
        return "excused"
    # Canvas' missing-submission policy auto-grades unsubmitted work (workflow_state
    # 'graded', score 0) but keeps missing=true: that is still missing work, not done.
    if (sub.get("missing") or sub.get("late_policy_status") == "missing") and not sub.get("submitted_at"):
        return "missing"
    state = str(sub.get("workflow_state") or "")
    if state == "graded" and (sub.get("submitted_at") or sub.get("score") is not None or sub.get("grade")):
        return "graded"
    if state in ("submitted", "pending_review"):
        return "submitted"
    if state == "graded":
        return "graded"
    if sub.get("missing"):
        return "missing"
    types = _submission_types(raw)
    if due and due < now and (types & ONLINE_TYPES) and not sub.get("submitted_at"):
        return "missing"
    return "open"


def _valid_zone(name: Any) -> str:
    """An IANA zone name we can load, or "" (then the student's zone is used)."""
    name = str(name or "").strip()[:64]
    if not name:
        return ""
    try:
        ZoneInfo(name)
    except Exception:
        return ""
    return name


def course_map(courses: list[dict[str, Any]]) -> dict[int, Course]:
    out = {}
    for c in courses:
        if not isinstance(c, dict):
            continue
        try:
            cid = int(c["id"])
        except (KeyError, TypeError, ValueError):
            continue
        name = guard.plain(str(c.get("name") or ""), 200) or f"Course {cid}"
        sids = c.get("section_ids")
        section_ids = tuple(sorted({int(s) for s in sids})) if isinstance(sids, list) and sids else ()
        raw_t = c.get("teachers") if isinstance(c.get("teachers"), list) else []
        teachers = tuple(t for t in (guard.plain(str(x), 80) for x in raw_t[:6] if isinstance(x, str)) if t)
        out[cid] = Course(id=cid, name=name, code=guard.plain(str(c.get("course_code") or ""), 60),
                          time_zone=_valid_zone(c.get("time_zone")), section_ids=section_ids, teachers=teachers)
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
    except (TypeError, ValueError, OverflowError):   # OverflowError: a 400-digit integer
        pts = None
    if pts is not None and not math.isfinite(pts):   # NaN / Infinity (non-standard JSON): unknown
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
        kind=guess_kind(title, _submission_types(raw), bool(raw.get("is_quiz_assignment")), pts, _group_name(raw)),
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


EXAM_EVENT_RE = re.compile(r"\b(exam|midterm|final|quiz|presentations?|test)\b", re.I)
# Class sessions whose titles mention an exam word but are not an exam: the session phrase is
# removed before the exam-word check ("Final class", "No class"), and an exam word that is
# itself qualified ("Midterm 1 debrief", "Final exam prep") blocks it. "Quiz in recitation"
# or "Midterm (no notes)" stay exams.
SESSION_PHRASE_RE = re.compile(r"\bfinal\s+(class|session|lecture)\b|\bno class\b", re.I)
NOT_EXAM_EVENT_RE = re.compile(r"\breview\b|\boffice hours?\b"
                               r"|\b(?:exam|midterm|final|quiz|test)s?(?:\s*#?\d+)?\s+(?:prep|debrief|recap|wrap-?up)\b",
                               re.I)


def _codes_of_event(raw: dict[str, Any]) -> list[str]:
    codes = [str(raw.get("effective_context_code") or ""), str(raw.get("context_code") or "")]
    codes += [c.strip() for c in str(raw.get("all_context_codes") or "").split(",")]
    return codes


def _course_of_event(raw: dict[str, Any]) -> Optional[int]:
    """The course an event belongs to. A section-level event (a lecture time for "Section A")
    has context_code "course_section_<id>"; Canvas gives its course in effective_context_code
    (and in all_context_codes). Without this it showed as a plain "event" with no course."""
    for cc in _codes_of_event(raw):
        m = re.fullmatch(r"course_(\d+)", cc)
        if m:
            return int(m.group(1))
    return None


def _section_of_event(raw: dict[str, Any]) -> Optional[int]:
    """The section a section-level event is for ("course_section_<id>" in any context code),
    or None if the event is not tied to a specific section."""
    for cc in _codes_of_event(raw):
        m = re.fullmatch(r"course_section_(\d+)", cc)
        if m:
            return int(m.group(1))
    return None


def calendar_event(raw: dict[str, Any], courses: dict[int, Course]) -> Optional[CalendarEvent]:
    # A course-level event with section-level children is "hidden": Canvas does not show it
    # (the student sees their section's own event, with its time). It showed here as an extra
    # "all day" class next to the real one.
    if raw.get("hidden") is True:
        return None
    start = parse_iso(raw.get("start_at"))
    if start is None:
        return None
    cid = _course_of_event(raw)
    # A course-level calendar query returns one child event per section (e.g. three recitation
    # times), not just the student's own: when we know which section(s) are actually theirs
    # (Course.section_ids, from their own Canvas enrollment), drop a section event for a
    # section they are not in, so they don't see every other section's recitation too.
    course = courses.get(cid) if cid is not None else None
    sid = _section_of_event(raw)
    if sid is not None and course is not None and course.section_ids and sid not in course.section_ids:
        return None
    return CalendarEvent(
        id=f"event:{raw.get('id')}",
        title=guard.plain(str(raw.get("title") or ""), 200) or "(no title)",
        start_utc=start,
        end_utc=parse_iso(raw.get("end_at")),
        course_id=cid,
        location=guard.plain(str(raw.get("location_name") or ""), 200),
        source="canvas",
        all_day=bool(raw.get("all_day")),
        all_day_date=_iso_date(raw.get("all_day_date")) if raw.get("all_day") else None,
    )


def _iso_date(v: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(v).strip()[:10]) if v else None
    except ValueError:
        return None


def event_item(ev: CalendarEvent, courses: dict[int, Course], tzname: Optional[str] = DEFAULT_TZ) -> Optional[Item]:
    """Canvas calendar events that are exams/presentations become deadlines too
    (instructors often post the exam only as a calendar event). Review sessions don't.
    An all-day event only gives a day: due 23:59 local that day, time unknown (so it
    does not show '12:00 AM' or drop out of the plan on the morning of the exam)."""
    title = SESSION_PHRASE_RE.sub(" ", (ev.title or "").replace("_", " "))
    if ev.course_id is None or not EXAM_EVENT_RE.search(title) or NOT_EXAM_EVENT_RE.search(title):
        return None
    course = courses.get(ev.course_id)
    due, time_known = ev.start_utc, True
    if ev.all_day:
        tz = (course.time_zone if course and course.time_zone else None) or tzname
        day = ev.all_day_date or local_day(ev.start_utc, tz)
        due, time_known = end_of_local_day(day, tz), False
    return Item(
        id=ev.id,
        course_id=ev.course_id,
        course_name=course.name if course else f"Course {ev.course_id}",
        title=ev.title,
        kind=guess_kind(ev.title),
        source="calendar_event",
        due_utc=due,
        time_known=time_known,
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
        out.add(f"#{int(m.group(1))}")
    return out


def _numbers(tokens: set[str]) -> set[str]:
    return {t.lstrip("#") for t in tokens if t.isdigit() or t.startswith("#")}


def _numbers_agree(ta: set[str], tb: set[str]) -> bool:
    """Numbered items must have exactly the same numbers ("Problem Set 6 Part 1" is not
    "Problem Set 6 Part 2"). An unnumbered title agrees with any."""
    na, nb = _numbers(ta), _numbers(tb)
    return not (na and nb) or na == nb


def _norm_title(title: str) -> str:
    return " ".join(title.casefold().split())


def similar_titles(a: str, b: str) -> bool:
    """Same work under two wordings (a syllabus line or calendar event vs the Canvas
    assignment). Distinct Canvas assignments do NOT use this rule (see dedupe)."""
    if _norm_title(a) == _norm_title(b):
        return True
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    if not _numbers_agree(ta, tb):
        return False
    jac = len(ta & tb) / len(ta | tb)
    return jac >= 0.6 or (min(len(ta), len(tb)) >= 2 and (ta <= tb or tb <= ta))


_EXAM_KW_RE = re.compile(r"\b(mid-?terms?|finals?|exams?|examinations?|quiz(?:zes)?)\b", re.I)
EXAM_WINDOW_HOURS = 3.0


def _exam_keywords(title: str) -> set[str]:
    out = set()
    for m in _EXAM_KW_RE.finditer(title):
        w = m.group(1).lower().replace("-", "")
        out.add("midterm" if w.startswith("mid") else "final" if w.startswith("final")
                else "exam" if w.startswith("exam") else "quiz")
    return out


# Course work about the final that is not the final exam itself. Words that can also describe the exam
# ("one formula sheet allowed", "paper and pencil", "no make-up") count only outside brackets.
_NOT_THE_FINAL_ANY = re.compile(r"\b(?:practice|mock|sample|take[-\s]?home|retakes?"
                                r"|part\s*(?:\d+|[A-D]|I{1,3}|one|two|three)\b)", re.I)
_NOT_THE_FINAL_OUT = re.compile(r"\b(?:review|prep(?:aration)?|study\s+guide|(?:formula|cheat|crib|equation)\s+sheets?"
                                r"|solutions?|corrections?|wrappers?|reflections?|surveys?|conflicts?|forms?|requests?"
                                r"|sign[-\s]?ups?|q\s*&\s*a|info(?:rmation)?|registration|grades?|scores?|feedback"
                                r"|projects?|presentations?|essays?|reports?|submissions?|make[-\s]?ups?|peer"
                                r"|sheets?|packets?|pre-?reads?|readings?|extra\s+credit|logistics|instructions?"
                                r"|room\s+assignments?|seating|uploads?|honou?r\s+codes?|pledges?|acknowledg\w*"
                                r"|attendance|check[-\s]?ins?|integrity|statements?|seat\s+selections?|polic(?:y|ies)"
                                r"|agreements?|consent)\b", re.I)
# What the final exam is called: "Final Exam ...", "Final Test", a title that is just "Final" (maybe after the
# course code, before a dash or a note), or "Exam 3 (Final)". Not "final" describing other work: "Final
# Assignment", "Final Problem Set", "Problem Set 9 (Final)", "Final Pitch".
_FINAL_EXAM_NAME = re.compile(r"\bfinal\s+(?:exam(?:ination)?s?|tests?)\b", re.I)
_JUST_FINAL = re.compile(r"^\s*(?:[A-Z]{0,6}\s?\d[\w.\-/]*\s*[:\-\u2013\u2014]?\s*)?finals?\s*(?:[-:\u2013\u2014,](.*))?$", re.I)
# What may follow a bare "Final" (in brackets or after a dash): how the exam is held, never a deliverable
# ("Final (Group Project)", "Final - Memo" are not the exam).
_EXAM_NOTE = re.compile(r"^\W*(?:exam(?:ination)?|in[-\s]?(?:class|person)|(?:closed|open)[-\s]?(?:book|notes?)|proctored"
                        r"|cumulative|comprehensive|online|on paper|paper[-\s]?based|written|section\s+\w+)?\W*$", re.I)
_EXAM_NOUN = re.compile(r"\b(?:exam(?:ination)?s?|tests?)\b", re.I)
_FINAL_IN_BRACKETS = re.compile(r"[(\[]\s*finals?\s*[)\]]", re.I)


def is_plain_final(title: str) -> bool:
    """The final exam itself ("Final Exam", "Final Exam (closed book, one formula sheet allowed)"), not a
    midterm, a practice final, a take-home part, a formula sheet or a conflict form."""
    t = title or ""
    kw = _exam_keywords(t)
    if "final" not in kw or "midterm" in kw:
        return False
    outside = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)
    just = _JUST_FINAL.match(outside)
    if just and not _FINAL_EXAM_NAME.search(outside):        # a bare "Final": its notes must be about the exam
        notes = [just.group(1) or ""] + re.findall(r"\(([^)]*)\)|\[([^\]]*)\]", t)
        notes = [n if isinstance(n, str) else " ".join(n) for n in notes]
        if not all(_EXAM_NOTE.match(n) for n in notes):
            just = None
    named = (_FINAL_EXAM_NAME.search(outside) or just
             or (_EXAM_NOUN.search(outside) and _FINAL_IN_BRACKETS.search(t)))
    return bool(named) and not _NOT_THE_FINAL_ANY.search(t) and not _NOT_THE_FINAL_OUT.search(outside)


MIN_FINAL_QUIZ_POINTS = 10    # a Canvas quiz that is the final itself carries points; an honor-code form does not


def is_final_exam_item(it: Item) -> bool:
    """A Canvas exam, or a graded quiz (MIN_FINAL_QUIZ_POINTS or more), that is the final itself."""
    if not is_plain_final(it.title or ""):
        return False
    return it.kind == "exam" or (it.kind == "quiz" and (it.points is None or it.points >= MIN_FINAL_QUIZ_POINTS))


def same_exam(a: Item, b: Item) -> bool:
    """'Midterm' (calendar event) and 'Midterm exam' (syllabus) at the same time are one
    exam: same course, different sources, both exam/quiz, due within 3 hours, a shared
    keyword (midterm/final/exam/quiz) and the same numbers."""
    if a.course_id != b.course_id or a.source == b.source:
        return False
    if a.kind not in ("exam", "quiz") or b.kind not in ("exam", "quiz"):
        return False
    if not (a.due_utc and b.due_utc) or abs((a.due_utc - b.due_utc).total_seconds()) > EXAM_WINDOW_HOURS * 3600:
        return False
    ka, kb = _exam_keywords(a.title), _exam_keywords(b.title)
    if not (ka & kb):
        return False
    sa, sb = ka - {"exam"}, kb - {"exam"}
    if sa and sb and not (sa & sb):          # "Midterm exam" vs "Final exam"
        return False
    return _numbers_agree(_tokens(a.title), _tokens(b.title))


def _same_work(kept: Item, it: Item) -> tuple[bool, bool]:
    """(is a duplicate, exact copy). Two Canvas assignments with different ids are
    different work unless their titles are identical (the same work posted twice)."""
    if kept.source == "canvas_assignment" and it.source == "canvas_assignment":
        exact = _norm_title(kept.title) == _norm_title(it.title)
        return exact, exact
    return (similar_titles(kept.title, it.title) or same_exam(kept, it)), False


# A final the student pasted from the Registrar's schedule (chief/finals.py) is the official date and room:
# it is kept over a Canvas, calendar or syllabus copy of the same final.
_SOURCE_RANK = {"registrar": -1, "canvas_assignment": 0, "calendar_event": 1, "syllabus": 2}
UNDATED_COMPARE_CAP = 200     # undated items are compared with at most this many undated ones
WINDOW_COMPARE_CAP = 400      # and dated items with at most this many neighbours in the window


def _id_key(item_id: str) -> tuple:
    """Natural sort for ids: 'canvas:1:9' before 'canvas:1:12'."""
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in item_id.split(":"))


def dedupe(items: list[Item], window_hours: float = 36.0) -> list[Item]:
    """Flag duplicates with 'duplicate_of:<id>'. The kept copy is the most authoritative:
    a Canvas assignment beats a calendar event beats a syllabus line; among equals, the one
    with points / the lower id. Rules:
    - two Canvas assignments: only identical titles (whitespace and case aside);
    - otherwise: same course, due within `window_hours`, similar titles with the same
      numbers, or the same exam (see same_exam);
    - a 'done' status is copied from a dropped exact copy only.
    Only items in the same course and time window are compared (sorted by due date), so
    this stays fast on large courses. Returns the same list (items mutated in place)."""
    ordered = sorted(items, key=lambda i: (_SOURCE_RANK.get(i.source, 9), i.points is None, _id_key(i.id)))
    window = window_hours * 3600
    dated: dict[int, list[tuple[float, int]]] = {}       # course -> sorted (timestamp, index into kept)
    undated: dict[int, list[int]] = {}
    exact_canvas: dict[tuple[int, str], list[int]] = {}  # (course, normalized title) -> kept indexes
    kept: list[Item] = []
    for it in ordered:
        if any(f.startswith("duplicate_of:") for f in it.flags):
            continue
        dup_of, exact = None, False
        if it.source == "canvas_assignment":
            # Only another Canvas copy with the identical title can be a duplicate, and
            # Canvas items are processed first: a dictionary lookup is enough.
            for k_i in exact_canvas.get((it.course_id, _norm_title(it.title)), []):
                k = kept[k_i]
                if _in_window(k, it, window):
                    dup_of, exact = k, True
                    break
        else:
            if it.due_utc is None:
                cands = undated.get(it.course_id, [])[:UNDATED_COMPARE_CAP]
            else:
                lst = dated.get(it.course_id, [])
                ts = it.due_utc.timestamp()
                lo = bisect.bisect_left(lst, (ts - window, -1))
                hi = bisect.bisect_right(lst, (ts + window, len(kept) + 1))
                cands = sorted((idx for _, idx in lst[lo:hi]))[:WINDOW_COMPARE_CAP]
            for k_i in cands:       # kept order = authority order
                k = kept[k_i]
                is_dup, ex = _same_work(k, it)
                if is_dup:
                    dup_of, exact = k, ex
                    break
        if dup_of:
            it.flags.append(f"duplicate_of:{dup_of.id}")
            _flag_date_conflict(dup_of, it)
            # The same work posted twice and submitted under one of the copies: done.
            if exact and it.done and not dup_of.done:
                dup_of.status = it.status
            continue
        idx = len(kept)
        kept.append(it)
        if it.due_utc is None:
            undated.setdefault(it.course_id, []).append(idx)
        else:
            bisect.insort(dated.setdefault(it.course_id, []), (it.due_utc.timestamp(), idx))
        if it.source == "canvas_assignment":
            exact_canvas.setdefault((it.course_id, _norm_title(it.title)), []).append(idx)
    _moved_exams(kept)
    _pasted_finals(kept, items)
    return items


MOVED_EXAM_DAYS = 21


def _moved_exams(kept: list[Item]) -> None:
    """A syllabus midterm or final whose date differs from the one Canvas gives (an assignment or
    a calendar event) by more than the dedupe window: the exam moved, or the syllabus is old.
    Canvas wins: the syllabus copy becomes a duplicate (its date stays as "check this date" on
    the Canvas item). Only midterms and finals (weekly quizzes are many), only within
    MOVED_EXAM_DAYS, and only when exactly one Canvas exam in the course matches.
    (Dec 4 classmate feedback: the syllabus said Mon 12/7 for a midterm held Thu 12/3.)"""
    canvas = [k for k in kept if k.source in ("canvas_assignment", "calendar_event")
              and k.kind in ("exam", "quiz") and k.due_utc is not None]
    for it in kept:
        if it.source != "syllabus" or it.kind != "exam" or it.due_utc is None or is_duplicate(it):
            continue
        kw = _exam_keywords(it.title) & {"midterm", "final"}
        if not kw:
            continue
        matches = [k for k in canvas if k.course_id == it.course_id
                   and kw <= _exam_keywords(k.title)
                   and abs((k.due_utc - it.due_utc).total_seconds()) <= MOVED_EXAM_DAYS * 86400
                   and _numbers_agree(_tokens(k.title), _tokens(it.title))]
        if len(matches) == 1:
            it.flags.append(f"duplicate_of:{matches[0].id}")
            _flag_date_conflict(matches[0], it)


def _pasted_finals(kept: list[Item], items: Optional[list[Item]] = None) -> None:
    """A final the student pasted from the Registrar's schedule replaces the course's other final
    exam (a Canvas assignment or calendar event, a syllabus line), dated or not, within
    MOVED_EXAM_DAYS: the other copy becomes a duplicate, and a different date or time is kept as
    "check this date" on the pasted final. Only exams that are the final itself (is_plain_final:
    "Final exam", "Final"), never a practice final, a take-home part, a formula sheet or a final
    project, and only when one pasted final is in the course. A copy hidden under that other final (a
    calendar event under the Canvas assignment) is compared with the pasted final too (`items`): its date
    would otherwise stay on the hidden assignment."""
    pasted = [k for k in kept if k.source == "registrar" and k.due_utc is not None]
    for p in pasted:
        if sum(1 for q in pasted if q.course_id == p.course_id) != 1:
            continue
        for it in kept:
            if it is p or it.course_id != p.course_id or it.kind not in ("exam", "quiz") or it.source == "registrar":
                continue
            if is_duplicate(it) or not is_plain_final(it.title or ""):
                continue
            if it.due_utc is not None and abs((it.due_utc - p.due_utc).total_seconds()) > MOVED_EXAM_DAYS * 86400:
                continue
            if not is_final_exam_item(it):
                _flag_date_conflict(p, it)       # an ungraded "Final Exam" quiz: kept, and the pasted date says check
                continue
            it.flags.append(f"duplicate_of:{p.id}")
            _flag_date_conflict(p, it)
            under = f"duplicate_of:{it.id}"
            for d in items or []:
                if (d is not p and d.course_id == p.course_id and under in d.flags
                        and d.kind in ("exam", "quiz") and is_plain_final(d.title or "")):
                    _flag_date_conflict(p, d)


DATE_CONFLICT = "date_conflict:"


# A Canvas final for another sitting the same day: accommodations, extended time, a conflict or make-up exam.
_OTHER_SITTING = re.compile(r"\b(?:das|accommodat\w*|extended\s+time|extra\s+time|conflict(?!s?\s*:)s?|make-?up"
                            r"|alternat(?:e|ive)(?!\s+(?:room|location|venue|building)))\b", re.I)


def _flag_date_conflict(kept: Item, dropped: Item) -> None:
    """The syllabus (or a calendar event) gives the same work another date than Canvas: Canvas
    wins (the plan keeps its date), and the kept item is flagged so the app says "check this date"
    with the other date. Times must differ by an hour or more; a syllabus line with no time only
    counts when the day differs (24 h or more)."""
    if kept.source == "registrar":
        if dropped.source not in ("canvas_assignment", "syllabus", "calendar_event"):
            return
    elif kept.source != "canvas_assignment" or dropped.source not in ("syllabus", "calendar_event"):
        return
    if kept.due_utc is None or dropped.due_utc is None:
        return
    if kept.source == "registrar":
        # A Canvas "Final exam" is often due when the exam ends, or at midnight: only another day counts,
        # and any other day does (the pasted final may have no time).
        from zoneinfo import ZoneInfo
        boston = ZoneInfo("America/New_York")
        day = next((str(f)[4:] for f in kept.flags if str(f).startswith("day:")), "") or \
            kept.due_utc.astimezone(boston).date().isoformat()
        other = dropped.due_utc.astimezone(boston)
        if dropped.time_known and (other.hour, other.minute) == (0, 0):
            other -= timedelta(days=1)                  # due at 12:00 AM = the end of the day before
        if other.date().isoformat() == day:
            if not (kept.time_known and dropped.time_known) or _OTHER_SITTING.search(str(dropped.title or "")):
                return                                  # "Final Exam (DAS)" at 8 AM: another sitting, not a doubt
            diff = (dropped.due_utc - kept.due_utc).total_seconds()
            if dropped.source == "calendar_event" and abs(diff) < 3600:
                return                                  # the same start
            if dropped.source != "calendar_event" and diff > -3600:
                return                                  # due at the start, or when the exam ends
    gap = abs((kept.due_utc - dropped.due_utc).total_seconds())
    if kept.source != "registrar" and gap < (3600 if kept.time_known and dropped.time_known else 86400):
        return
    flag = f"{DATE_CONFLICT}{dropped.source}|{dropped.due_utc.isoformat()}|{int(dropped.time_known)}"
    if flag not in kept.flags:
        kept.flags.append(flag)


def date_conflicts(item: Item) -> list[tuple[str, datetime, bool]]:
    """(source, other date, time known) for each other source that disagrees with this item's date."""
    out = []
    for f in item.flags or []:
        if str(f).startswith(DATE_CONFLICT):
            try:
                src, iso, known = str(f)[len(DATE_CONFLICT):].split("|")
                out.append((src, datetime.fromisoformat(iso), known == "1"))
            except ValueError:
                continue
    return out


def _in_window(a: Item, b: Item, window_s: float) -> bool:
    if a.due_utc and b.due_utc:
        return abs((a.due_utc - b.due_utc).total_seconds()) <= window_s
    return a.due_utc is None and b.due_utc is None


def is_duplicate(item: Item) -> bool:
    return any(f.startswith("duplicate_of:") for f in item.flags)
