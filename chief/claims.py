"""Announcements that claim a deadline changed: a "check this date" badge, by code.

Announcements are untrusted, so "Problem Set 6 is extended to Friday" never changes the
Canvas date or the order (an injection could say the same thing). But real extensions
happen, and a student who sees only the old date would be misled. So code (not the model)
looks for an announcement sentence, in the same course, that names an open item and uses a
change word (cancelled, extended, moved, postponed, optional, no longer due...). The item
then carries the flag "change_claim:<announcement id>" and the app shows "an announcement may
change this date: check it" next to it. The date shown stays the one in Canvas.

Only the text a human reader sees counts (hidden text is a red flag of its own, handled by
the injection scan), and only items of the announcement's own course.
"""
from __future__ import annotations

import re
from typing import Iterable

from datetime import datetime
from typing import Optional

from .checkin import norm
from .dates import local_day, parse_date_in_text
from .models import Announcement, Item

FLAG = "change_claim:"
MAX_CLAIMS_PER_ITEM = 3

CHANGE = re.compile(
    r"\b(?:cancel(?:l?ed|l?ing|s)?|called\s+off|extend(?:ed|ing|s)?|extension|postpon(?:ed|ing|es|e)|"
    r"push(?:ed|ing)?\s+(?:back|to|out)|mov(?:ed|ing)\b|resched\w*|delay(?:ed|ing)?|optional|"
    r"no\s+longer\s+(?:due|required|graded|needed|happening)|not\s+(?:due|required|graded|collected)\b|"
    r"(?:now|instead)\s+due|new\s+(?:due\s+)?(?:date|deadline|time)|"
    r"(?:due\s+date|deadline)\s+(?:is|has\s+been|was|will\s+be)\s+(?:changed|moved|extended|pushed)|"
    r"dropped|waived|won'?t\s+be\s+(?:due|graded|collected)|will\s+not\s+be\s+(?:due|graded|collected))",
    re.I)
_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+|;\s+|\s+-\s+")
_STOP = {"the", "and", "for", "your", "our", "this", "that", "with", "due", "are", "will", "has", "have",
         "week", "class", "assignment", "part", "all", "one", "two", "new", "from"}


def _sentences(a: Announcement) -> list[str]:
    parts = [a.title] + _SPLIT.split(a.text or "")
    return [p.strip() for p in parts if p and p.strip()][:200]


def mentions(sentence: str, item: Item) -> bool:
    """Does this sentence name this item? ("PS6" names "Problem Set 6"; "the policy paper"
    names "Final Policy Paper".)"""
    title_text = item.title or ""
    if getattr(item, "source", "") == "registrar":    # "Final exam (E51-345)", "(4 rooms)": the room is not the name
        title_text = re.sub(r"\s*\([^)]*\)\s*$", "", title_text)
        from . import finals                           # late import: finals imports models only
        year = item.due_utc.year if item.due_utc is not None else None
        rest = finals._ANN_OTHER_DIRECT.sub(" ", sentence)
        return finals._mentions_final(rest, year)      # not "The final exam review session moved", "Final Exam 2024"
    t = norm(title_text).split()
    if not t:
        return False
    s = norm(sentence)
    stoks = set(s.split())
    title = " ".join(t)
    if len(title) >= 6 and f" {title} " in f" {s} ":
        return True
    nums = {w for w in t if w.isdigit()}
    words = {w for w in t if not w.isdigit() and len(w) >= 3 and w not in _STOP}
    if nums:
        return nums <= stoks and bool(words & stoks)
    return len(words) >= 2 and len(words & stoks) >= 2


def other_date(sentence: str, item: Item, now: Optional[datetime], tzname: Optional[str]) -> bool:
    """The sentence gives this item a date other than its Canvas date ("PS5 is due Friday 12/11"
    with no change word). `now`: when the announcement was posted ("tomorrow" counts from then);
    None (old callers): this check is off."""
    if now is None:
        return False
    got = parse_date_in_text(sentence, local_day(now, tzname), tzname, title=item.title)
    if got is None:
        return False
    return item.due_utc is None or local_day(got.due_utc, tzname) != local_day(item.due_utc, tzname)


def find(items: Iterable[Item], announcements: Iterable[Announcement],
         now: Optional[datetime] = None, tzname: Optional[str] = None) -> dict[str, list[dict]]:
    """{item id: [{"announcement": id, "course": name, "excerpt": sentence}]} for open items:
    a sentence that names the item and uses a change word, or (with `now`) gives it another date."""
    by_course: dict[int, list[Item]] = {}
    for it in items:
        if not it.done:
            by_course.setdefault(it.course_id, []).append(it)
    from . import finals                               # late import: finals imports models only
    out: dict[str, list[dict]] = {}
    for a in announcements:
        cands = by_course.get(a.course_id)
        if not cands:
            continue
        for sent in _sentences(a):
            changed = bool(CHANGE.search(sent))
            moved = bool(finals._ANN_POST_DOUBT.search(sent))   # a final: "extended time for DAS" is no change
            for it in cands:
                ch = moved if getattr(it, "source", "") == "registrar" else changed
                if mentions(sent, it) and (ch or other_date(sent, it, a.posted_utc or now if now else None, tzname)):
                    lst = out.setdefault(it.id, [])
                    if len(lst) < MAX_CLAIMS_PER_ITEM and all(c["announcement"] != a.id for c in lst):
                        lst.append({"announcement": a.id, "course": a.course_name, "excerpt": sent[:220]})
    return out


def mark(items: dict[str, Item], claims: dict[str, list[dict]]) -> None:
    """Put the flags on the items (idempotent); dates and order are not touched."""
    for it in items.values():
        it.flags[:] = [f for f in it.flags if not f.startswith(FLAG)]
    for iid, lst in claims.items():
        it = items.get(iid)
        if it is not None:
            it.flags.extend(f"{FLAG}{c['announcement']}" for c in lst)


def has_claim(item: Item) -> bool:
    """A 'check this date' item: an announcement claims a change, or the syllabus (or a calendar
    event) gives the same work another date than Canvas (normalize.date_conflicts)."""
    return any(str(f).startswith((FLAG, "date_conflict:")) for f in (item.flags or []))


NOTE = "another source gives a different date: check it"
