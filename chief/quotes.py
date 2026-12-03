"""Verbatim lines picked by code, never written by a model.

- instruction_line(item): one sentence of the assignment's own instructions that names what to
  hand in or do ("Upload a two-page memo ..."), shown as 'From the instructions: “...”'. Replaces
  the generic first step every assignment used to get.
- grounded(step, description): a model-written first step is kept only if it shares a run of
  GROUNDING_WORDS consecutive words with the item's instructions (else it may be invented).
- grading_lines(syllabus) / grading_line(item, lines): the syllabus line that gives the weight of
  this kind of work ("Problem sets 30%"), matched by code on shared keywords.

Every quote is a substring of untrusted text (Item.description, already reduced to the visible
text, or the syllabus text): callers escape it for display. Sentences the injection scan flags,
that claim an action, carry links or addresses, give dates or times (dates are code's job), or
claim a change ("extended", "optional") are never picked.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from . import guard
from .claims import CHANGE
from .models import Item

GROUNDING_WORDS = 4
MIN_CHARS, MAX_CHARS = 20, 200

_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
# What to hand in: picked first ...
_DELIVERABLE = re.compile(
    r"\b(submit\w*|upload\w*|turn(?:ing|ed)?\s+in|hand(?:ing|ed)?\s+in|deliverables?|due\s+on\s+canvas)\b", re.I)
# ... else what to do or produce.
_ACTION = re.compile(
    r"\b(writ(?:e|es|ing)|written|write-?ups?|prepare\w*|answer\w*|complete\w*|present\w*|pages?|memos?|"
    r"slides?|slide\s+decks?|decks?|excel|spreadsheets?|reports?|models?|notebooks?|pdfs?|essays?|draft\w*|"
    r"solve\w*|calculate\w*|compute\w*|estimate\w*|build\w*|record\w*|code)\b", re.I)
_BOILERPLATE = re.compile(
    r"\b(late\s+(?:polic\w*|penalt\w*|submissions?|work|days?)|honou?r\s+code|academic\s+(?:integrity|honesty|"
    r"dishonesty|misconduct)|plagiar\w*|collaborat\w*|discuss\w*\s+(?:it\s+)?with\s+(?:your\s+)?classmates|"
    r"your\s+own\s+(?:work|answers|words|code)|accommodations?|disabilit\w*|generative\s+ai|chat\s?gpt|"
    r"use\s+of\s+ai|ai\s+(?:tools?|polic\w*)|copyright|grace\s+period|extensions?|regrade\w*)\b", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DATEISH = re.compile(
    rf"\b{_MONTH}\s+\d{{1,2}}\b|\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}(?:\s|$)|"
    r"\b(?:mon|tues?|wed|thu|thur|thurs|fri|sat|sun)(?:day)?s?\b|\b\d{1,2}/\d{1,2}\b|\b\d{4}-\d{2}-\d{2}\b|"
    r"\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\b|\b(?:today|tomorrow|tonight|midnight|noon)\b", re.I)


def _clean(s: str) -> str:
    return " ".join(str(s or "").split())


def _quotable(sentence: str) -> bool:
    """A sentence that may be shown verbatim: the right length, not flagged by the injection scan,
    no action claim, no link or address, no date or time, no change word, no boilerplate."""
    if not MIN_CHARS <= len(sentence) <= MAX_CHARS:
        return False
    if guard.scan(sentence) or guard.claims_action(sentence):
        return False
    if guard.URL_RE.search(sentence) or "@" in sentence or guard.defang(sentence) != sentence:
        return False
    return not (_DATEISH.search(sentence) or CHANGE.search(sentence) or _BOILERPLATE.search(sentence))


def sentences(text: str, limit: int = 400) -> list[str]:
    return [s for s in (_clean(p) for p in _SPLIT.split(str(text or "")[:20000])) if s][:limit]


def instruction_line(item: Item) -> str:
    """The first quotable sentence of the item's instructions that names a deliverable (submit,
    upload, turn in, deliverable), else the first that names an action or product (write,
    prepare, answer, complete, present, pages, memo, slides, Excel, report, model ...). ""
    when none qualifies (or the item has no instructions)."""
    if getattr(item, "source", "") != "canvas_assignment" or not getattr(item, "description", ""):
        return ""
    ok = [s for s in sentences(item.description) if _quotable(s)]
    for rx in (_DELIVERABLE, _ACTION):
        for s in ok:
            if rx.search(s):
                return s
    return ""


def _words(s: str) -> list[str]:
    return re.findall(r"[^\W_]+", str(s or "").casefold())


def grounded(step: str, description: str, n: int = GROUNDING_WORDS) -> bool:
    """True if `step` shares a run of `n` consecutive words with `description` (ignoring case
    and punctuation): the step quotes the instructions instead of inventing them."""
    sw, dw = _words(step), _words(str(description or "")[:20000])
    if len(sw) < n or len(dw) < n:
        return False
    grams = {tuple(dw[i:i + n]) for i in range(len(dw) - n + 1)}
    return any(tuple(sw[i:i + n]) in grams for i in range(len(sw) - n + 1))


# --------------------------------------------------------------------------- syllabus grading lines

_PCT = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d+)?\s?%")
_GRADING_WORD = re.compile(r"\b(grades?|graded|grading|weights?|weighted|worth|counts?|assessments?|evaluation)\b", re.I)
_GRADING_HEAD = re.compile(r"\b(grading|grades?|assessments?|evaluation|weights?|weighting|course\s+requirements)\b", re.I)
_NOT_GRADING = re.compile(r"\b(late|penalt\w*|deduct\w*|per\s+day|attendance\s+polic\w*)\b", re.I)
FAMILIES: dict[str, re.Pattern] = {
    "homework": re.compile(r"\b(homeworks?|hw\s*\d*|problem\s*sets?|psets?|ps\s?\d+|exercises?|assignments?)\b", re.I),
    "project": re.compile(r"\b(projects?|capstone)\b", re.I),
    "exam": re.compile(r"\b(exams?|examinations?|midterms?|mid-terms?|finals|final\s+(?:exam|test)s?|tests?)\b"
                       r"|\bfinal\b(?=\s*(?:[:(\-–—]|\d|$))", re.I),
    "quiz": re.compile(r"\b(quiz|quizzes)\b", re.I),
    "case": re.compile(r"\b(cases?|case\s+stud(?:y|ies))\b", re.I),
    "participation": re.compile(r"\b(participation|attendance|engagement|contribution)\b", re.I),
    "paper": re.compile(r"\b(papers?|memos?|reports?|essays?|write-?ups?|briefs?|reflections?)\b", re.I),
    "presentation": re.compile(r"\b(presentations?|pitch(?:es)?|presenting)\b", re.I),
    "lab": re.compile(r"\b(labs?)\b", re.I),
}
_GENERIC_GROUP = re.compile(r"^\s*(?:imported\s+)?assignments?\s*$", re.I)
_STOP = {"the", "and", "for", "with", "your", "each", "all", "per", "due", "points", "point", "grade", "grades",
         "course", "class", "total", "team", "individual", "group", "week", "weekly", "part", "one", "two"}


def families(text: str) -> set[str]:
    t = str(text or "").replace("_", " ")
    return {name for name, rx in FAMILIES.items() if rx.search(t)}


def _content(text: str) -> set[str]:
    out = set()
    for w in _words(text):
        if len(w) < 3 or w in _STOP or w.isdigit():
            continue
        out.add(w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return out


def grading_lines(syllabus: str) -> list[str]:
    """Lines of a syllabus that give a weight: a percentage plus a grading word, or a percentage
    under a grading heading ("Grading" / "Assessment" ...), and some kind of work. Verbatim
    (whitespace collapsed), in syllabus order, never a line the injection scan flags."""
    out: list[str] = []
    heading = ""
    for raw in str(syllabus or "").splitlines()[:3000]:
        line = _clean(raw)
        if not line:
            continue
        if not _PCT.search(line):
            if len(line) <= 60:
                heading = line                 # "Grading", "Schedule (remaining sessions)"
            continue
        if len(line) > MAX_CHARS or not families(line) or _NOT_GRADING.search(line) or guard.scan(line):
            continue
        if _GRADING_WORD.search(line) or _GRADING_HEAD.search(heading):
            out.append(line)
        if len(out) >= 40:
            break
    return out


def grading_line(item: Item, lines: Iterable[str]) -> str:
    """The grading line that best matches the item: kinds of work it shares with the item's
    Canvas group name (counted 3x) and title, plus shared words ("midterm", "valuation").
    "" when no line shares a kind of work with the item."""
    group = getattr(item, "grade_group", "") or ""
    if _GENERIC_GROUP.match(group):
        group = ""                             # Canvas's default "Assignments" says nothing
    gf, tf = families(group), families(item.title)
    words = _content(f"{group} {item.title}")
    best, best_score = "", 0
    for line in lines:
        lf = families(line)
        fam = 3 * len(lf & gf) + len(lf & tf)
        if not fam:
            continue
        score = fam * 10 + len(_content(line) & words)
        if score > best_score:
            best, best_score = line, score
    return best
