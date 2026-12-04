"""Who teaches a course, found by code (feedback, Dec 4: the chat "doesn't know who the professors are").

Three sources, most reliable first:
1. the teachers Canvas lists for the course (include[]=teachers on the course list);
2. names the syllabus gives next to a role ("Instructor: Prof. Jane Doe", "TAs: A. Li and Bo Chen",
   "Professor Jane Doe will..."), from the syllabus page or the syllabus PDF/Word file;
3. who posted the course's announcements (an instructor or a TA, almost always).

Only text that reads like a person's name is kept (2 to 4 capitalized words, not a weekday, a
room or a heading). Nothing here is sent anywhere or decides anything: the chat only reports it,
and says it could not find the professor when every source is empty.
"""
from __future__ import annotations

import re
from typing import Iterable

INSTRUCTOR, TA = "instructor", "teaching assistant"

# Role labels. Words in (?i:...) match in any case; TA/CA/TF only in capitals ("ta" is not a role).
_ROLE = (r"(?:(?i:co-?instructors?|instructors?|professors?|lecturers?|faculty|teaching\s+staff|"
         r"teaching\s+assistants?|course\s+assistants?|teaching\s+fellows?|graduate\s+assistants?)"
         r"|TAs?|CAs?|TFs?)")
_LABEL = re.compile(rf"(?<![\w-])(?P<role>{_ROLE})(?:\s*\(s\))?\s*[:：\-–—]\s*(?P<rest>.+)")
_LABEL_ALONE = re.compile(rf"^\s*(?P<role>{_ROLE})(?:\s*\(s\))?\s*:?\s*$")
_TITLED = re.compile(r"\b(?:Prof\.?|Professor|Dr\.?)\s+(?P<rest>[A-ZÀ-Þ][^\n]{0,80})")
_TITLES = re.compile(r"\b(?:Prof(?:essor)?|Dr|Mr|Mrs|Ms|Mx)\.?\s+")
_EMAIL = re.compile(r"\S+@\S+")
_PARTICLE = {"de", "van", "von", "da", "di", "del", "della", "der", "la", "le", "du", "dos", "bin", "al"}
_TOKEN = re.compile(r"[A-ZÀ-Þ][a-zà-ÿ'’\-]+|[A-ZÀ-Þ]\.|[A-ZÀ-Þ]{2,}(?=\s|$)")
# Capitalized words that start sentences or headings, never names.
_NOT_NAME = {
    "office", "offices", "hours", "hour", "email", "e-mail", "phone", "room", "building", "location", "zoom",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "mon", "tue", "tues", "wed",
    "thu", "thurs", "fri", "sat", "sun", "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december", "fall", "spring", "summer", "winter",
    "the", "this", "that", "these", "all", "any", "each", "our", "your", "please", "contact", "course", "class",
    "classes", "teaching", "assistant", "assistants", "instructor", "instructors", "professor", "lecturer",
    "faculty", "staff", "team", "tba", "tbd", "none", "and", "or", "with", "by", "for", "see", "via",
    "mit", "sloan", "school", "university", "department", "management", "canvas", "piazza", "slack",
    "grading", "syllabus", "schedule", "week", "session", "sessions", "lecture", "lectures", "recitation",
    "recitations", "section", "sections", "lab", "labs", "meets", "meeting", "class", "will", "is", "are",
    "appointment", "appointments", "by appointment", "online", "in", "on", "at", "to", "of", "a", "an",
}
_SPLIT = re.compile(r"\s*(?:,|;|/|&|\band\b|\bet\b|\||•|·)\s*")


def _role_of(label: str) -> str:
    low = label.lower()
    if low.startswith(("ta", "ca", "tf", "teaching assistant", "course assistant", "teaching fellow", "graduate")):
        return TA
    return INSTRUCTOR


def _names_in(text: str, limit: int = 4) -> list[str]:
    """Person-like names at the start of each piece of `text` (split on commas, "and", "/")."""
    text = re.sub(r"\s?\([^()]{0,80}\)|\s?\[[^\[\]]{0,80}\]", "", _TITLES.sub("", text or ""))   # "(jdoe@mit.edu)"
    text = _EMAIL.sub("", text)
    # Stop at the next field: a sentence end (not an initial: "J. R. Smith"), a colon, a dash, a tab.
    text = re.split(r"(?<=[a-zà-ÿ0-9])\.\s|[()\[\]<>{}|:]|\s[-–—]\s|\t|\s{3,}", text)[0]
    out: list[str] = []
    for piece in _SPLIT.split(text)[:6]:
        words = piece.split()
        name: list[str] = []
        for w in words:
            w = w.strip(".,;:!?\"'“”")  if not re.fullmatch(r"[A-ZÀ-Þ]\.", w) else w
            if not w:
                break
            if w.lower() in _PARTICLE and name:
                name.append(w.lower())
                continue
            if not _TOKEN.fullmatch(w) or w.lower() in _NOT_NAME:
                break
            name.append(w)
            if len(name) == 4:
                break
        while name and name[-1].lower() in _PARTICLE:
            name.pop()
        real = [n for n in name if not re.fullmatch(r"[A-ZÀ-Þ]\.", n) and n.lower() not in _PARTICLE]
        if len(name) >= 2 and real and not all(n.isupper() for n in real):
            full = " ".join(name)
            if full not in out:
                out.append(full)
        if len(out) >= limit:
            break
    return out


def from_text(text: str, limit: int = 8) -> list[dict]:
    """[{name, role, line}] for each name a syllabus gives next to a role, in reading order."""
    found: list[dict] = []
    seen: set[str] = set()
    lines = [ln.strip() for ln in re.split(r"\n+|(?<=[.!?])\s{2,}", text or "") if ln.strip()]

    def add(names: Iterable[str], role: str, line: str) -> None:
        for n in names:
            key = n.lower()
            if key in seen:
                continue
            seen.add(key)
            found.append({"name": n, "role": role, "line": line[:200]})

    for i, ln in enumerate(lines[:2000]):
        if len(found) >= limit:
            break
        m = _LABEL.search(ln)
        if m:
            add(_names_in(m.group("rest")), _role_of(m.group("role")), ln)
            continue
        m = _LABEL_ALONE.match(ln)
        if m and i + 1 < len(lines):                       # a table: the label, then the names below
            add(_names_in(lines[i + 1]), _role_of(m.group("role")), f"{ln} {lines[i + 1]}")
            continue
        for t in _TITLED.finditer(ln):                     # "Professor Jane Doe will..."
            add(_names_in(t.group("rest"), limit=1), INSTRUCTOR, ln)
    return found[:limit]


def clean_name(raw: str) -> str:
    n = " ".join(_TITLES.sub("", str(raw or "")).split())
    return n[:80]


def for_course(canvas_teachers: Iterable[str], syllabus_text: str, announcement_authors: Iterable[str]) -> dict:
    """What code found about who teaches one course. `found` is False when every source is empty."""
    canvas = [n for n in dict.fromkeys(clean_name(t) for t in canvas_teachers or []) if n][:6]
    syl = from_text(syllabus_text or "")
    counts: dict[str, int] = {}
    for a in announcement_authors or []:
        n = clean_name(a)
        if n and len(n.split()) >= 2:
            counts[n] = counts.get(n, 0) + 1
    posted = [n for n, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:4]
    return {"in_canvas": canvas, "in_syllabus": syl, "posted_announcements": posted,
            "found": bool(canvas or syl or posted)}
