"""What the safeguards found in the data on screen, and what they did about it.

Under the hood -> Checks on your data: one line per safeguard, with the count and a few
examples, so a student can judge "is this what I would have done?". Computed from the
Workspace the plan was built from (no model, no new Canvas request).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .claims import has_claim
from .normalize import DATE_CONFLICT, is_duplicate
from .summary import is_noise, is_standing_grade

MAX_EXAMPLES = 3


@dataclass
class Check:
    name: str
    found: int
    did: str
    examples: list[str] = field(default_factory=list)


def _ex(items, labels: dict, fmt=None) -> list[str]:
    out = []
    for it in items[:MAX_EXAMPLES]:
        course = labels.get(it.course_id) or it.course_name
        out.append(fmt(it, course) if fmt else f"{course}: {it.title}")
    return out


def report(ws, plan=None, hidden_courses: Optional[list[str]] = None) -> list[Check]:
    labels = ws.labels() if hasattr(ws, "labels") else {}
    ranked = list(ws.ranked or ws.rank())
    open_ranked = [r for r in ranked if not r.item.done]
    items = list(ws.items.values())
    checks: list[Check] = []

    past = [r.item for r in open_ranked if r.bucket == "overdue" and not is_noise(r.item)]   # as summarize() does
    checks.append(Check("Past deadlines Canvas marks missing", len(past),
                        "Kept out of the priorities; listed apart under \"Past due, no submission on Canvas\", where "
                        "\"Submitted? Yes\" takes one off your plan and \"No\" keeps it as overdue. "
                        "Usually a data error (group work a teammate submitted, a late submission Canvas missed).",
                        _ex(past, labels)))

    syl = [i for i in items if i.source == "syllabus" and not is_duplicate(i)]
    read_syllabi = sum(1 for t in (getattr(ws, "syllabus_text", None) or {}).values() if t.strip())
    checks.append(Check("Deadlines found only in a syllabus", len(syl),
                        "Added only when code found the quoted line word for word in the syllabus and read the "
                        "date from it; a vague date (\"week of\", \"TBA\") is tagged \"check date\"."
                        + (" (The Quick plan does not read syllabi: the AI plan does.)"
                           if plan is not None and getattr(plan, "mode", "") == "scorer_only" else ""),
                        _ex(syl, labels, lambda it, c: f"{c}: {it.title}: “{(it.evidence or '')[:90]}”")))

    dups = [i for i in items if is_duplicate(i)]
    checks.append(Check("The same work listed twice", len(dups),
                        "Shown once (the Canvas copy wins over a calendar event or a syllabus line).",
                        _ex(dups, labels)))

    check_date = [i for i in items if not i.done and not is_duplicate(i) and (
        has_claim(i) or any(str(f).startswith((DATE_CONFLICT, "date_warning:")) for f in i.flags or []))]
    checks.append(Check("Dates another source disagrees with", len(check_date),
                        "The Canvas date is kept (nothing it reads can change a date) and the line is tagged "
                        "\"check date\".", _ex(check_date, labels)))

    by_source: dict[str, list[dict]] = {}
    for f in ws.flags or []:                       # one entry per text, not per rule it matched
        by_source.setdefault(str(f.get("ref")), []).append(f)
    hidden = [fs for fs in by_source.values() if any(f.get("hidden") for f in fs)]
    shown = [fs for fs in by_source.values() if not any(f.get("hidden") for f in fs)]

    def quote(fs: list[dict]) -> str:
        f = next((x for x in fs if x.get("hidden")), fs[0])
        return f"{f.get('course')}: “{str(f.get('excerpt') or '')[:90]}”"

    checks.append(Check("Texts aimed at an AI", len(shown),
                        "Never followed: they cannot change a date, the order or what is done. Quoted below, item by item.",
                        [quote(fs) for fs in shown[:MAX_EXAMPLES]]))
    checks.append(Check("Texts hidden from human readers", len(hidden),
                        "Never followed; quoted below, item by item, so you can see them (white or tiny text, "
                        "hidden HTML, hidden Word text).", [quote(fs) for fs in hidden[:MAX_EXAMPLES]]))

    undated = [r.item for r in open_ranked if r.bucket == "no_date" and not is_standing_grade(r.item)]
    standing = [r.item for r in open_ranked if r.bucket == "no_date" and is_standing_grade(r.item)]
    checks.append(Check("Graded work with no date in Canvas", len(undated),
                        "Finals and projects worth 50+ points stay under \"Important, not urgent\" as \"no date in "
                        "Canvas yet\"; the rest is under Everything else.", _ex(undated, labels)))
    checks.append(Check("Participation and attendance with no date", len(standing),
                        "Left off the plan: Canvas lists them only to weight the grade, with nothing to submit. "
                        "The chat can still answer about them.", _ex(standing, labels)))

    noise = [r.item for r in open_ranked if is_noise(r.item)]
    checks.append(Check("Optional, ungraded and class sessions", len(noise),
                        "Left out of the week (still under Everything else).", _ex(noise, labels)))

    if hidden_courses is not None:
        checks.append(Check("Courses that are not classes", len(hidden_courses),
                            "Orientation and training eCourses in Canvas's catch-all term are not shown.",
                            list(hidden_courses[:MAX_EXAMPLES])))

    n_courses = len(ws.courses or {})
    if n_courses:
        files = sum(1 for t in (getattr(ws, "syllabus_text", None) or {}).values() if "[From syllabus file:" in t)
        checks.append(Check("Syllabi read", read_syllabi,
                            f"{read_syllabi} of {n_courses} courses ({files} from a PDF or Word file named "
                            "\"syllabus\" in Files or Modules). Old .doc files and scanned PDFs cannot be read."
                            + (" Syllabi are read by the AI plan." if not read_syllabi and plan is not None
                               and getattr(plan, "mode", "") == "scorer_only" else ""), []))

    model_ws = set(getattr(ws, "model_warnings", None) or [])
    warn = [w for w in (ws.warnings or []) if w not in model_ws and re.search(
        r"not loaded|could not be loaded|Time ran out|Data source error|request limit|Not every syllabus", w)]
    checks.append(Check("Data that did not load", max(len(warn), int(bool(getattr(ws, "incomplete", False)))),
                        "The plan says it may be incomplete; it never shows an all-clear it cannot back up.",
                        warn[:MAX_EXAMPLES]))
    return checks
