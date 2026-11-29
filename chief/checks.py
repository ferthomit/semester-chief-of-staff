"""What the safeguards found in the data on screen, and what they did about it.

Under the hood -> Checks on your data: one line per safeguard, with the count and a few
examples, so a student can judge "is this what I would have done?". Computed from the
Workspace the plan was built from (no model, no new Canvas request).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .claims import has_claim
from .normalize import DATE_CONFLICT, is_duplicate
from .summary import is_noise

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

    past = [r.item for r in open_ranked if r.bucket == "overdue"]
    checks.append(Check("Past deadlines Canvas marks missing", len(past),
                        "Kept out of the priorities and the read-aloud; one small \"check it\" line instead. "
                        "Usually a data error (group work a teammate submitted, a late submission Canvas missed).",
                        _ex(past, labels)))

    syl = [i for i in items if i.source == "syllabus" and not is_duplicate(i)]
    read_syllabi = sum(1 for t in (getattr(ws, "syllabus_text", None) or {}).values() if t.strip())
    checks.append(Check("Deadlines found only in a syllabus", len(syl),
                        "Added only when code found the quoted line word for word in the syllabus and read the "
                        "date from it; a vague date (\"week of\", \"TBA\") is tagged \"check date\"."
                        + ("" if plan is None or getattr(plan, "mode", "") == "agent"
                           else " (The Quick plan does not read syllabi: the AI plan does.)"),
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

    flags = list(ws.flags or [])
    shown = [f for f in flags if not f.get("hidden")]
    hidden = [f for f in flags if f.get("hidden")]
    checks.append(Check("Text aimed at an AI", len(shown),
                        "Ignored: it cannot change a date, the order or what is done. Listed under Warnings.",
                        [f"{f.get('course')}: “{str(f.get('excerpt') or '')[:90]}”" for f in shown[:MAX_EXAMPLES]]))
    checks.append(Check("Text hidden from human readers", len(hidden),
                        "Not shown and not followed (white or tiny text, hidden HTML, hidden Word text).",
                        [f"{f.get('course')}: “{str(f.get('excerpt') or '')[:90]}”" for f in hidden[:MAX_EXAMPLES]]))

    undated = [r.item for r in open_ranked if r.bucket == "no_date"]
    checks.append(Check("Graded work with no date in Canvas", len(undated),
                        "Finals and projects worth 50+ points stay under \"Important, not urgent\" as \"no date in "
                        "Canvas yet\"; the rest is under Everything else.", _ex(undated, labels)))

    noise = [r.item for r in open_ranked if is_noise(r.item) and r.bucket != "overdue"]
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
                            + ("" if read_syllabi or (plan is not None and getattr(plan, "mode", "") == "agent")
                               else " Syllabi are read by the AI plan."), []))

    warn = [w for w in (ws.warnings or []) if "could not be loaded" in w or "were not loaded" in w]
    checks.append(Check("Data that did not load", len(warn),
                        "The plan says it may be incomplete; it never shows an all-clear it cannot back up.",
                        warn[:MAX_EXAMPLES]))
    return checks
