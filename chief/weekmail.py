"""A weekly priorities email the student writes themself (Dec 6, Thom).

Code fills a short template from the week on screen: a greeting, one opening line, the week's
priorities as bullets that each start with the deadline and leave a [bracket] for the student's
own words, what is further out, exams, and a sign-off. The student edits it in the page and sends
it from their own email app (a mailto: link). Nothing is sent by this app, no AI writes it, and
nothing is stored: the voice stays the student's.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

from .dates import to_local
from .summary import MAX_LINES

MAX_PRIORITIES = MAX_LINES
MAX_LATER = MAX_LINES      # all the page shows: an exam already under "Important" is not repeated in week.exams
MAX_EXAMS = 3
MAILTO_MAX = 2000          # longer mailto: links (encoded) are cut or refused by some email apps (~2,048)
CUT = "[…cut here: paste the rest from the page]"


def _bullets(lines: list[str], note: str) -> list[str]:
    return [f"• {ln}: {note}" for ln in lines]


def draft(week, first_name: str, now: datetime, tzname: str) -> tuple[str, str]:
    """(subject, body) for the week starting today, from a chief.summary.Week (None: empty week)."""
    start = to_local(now, tzname).date()
    end = to_local(now + timedelta(days=7), tzname).date()     # the window of "Priorities by …" (summary.summarize)
    span = (f"{start:%b} {start.day}–{end.day}" if start.month == end.month
            else f"{start:%b} {start.day} – {end:%b} {end.day}")
    subject = f"My priorities this week ({span})"
    urgent = [ln.text for ln in (getattr(week, "urgent", None) or [])][:MAX_PRIORITIES]
    later = [ln.text for ln in (getattr(week, "important", None) or [])][:MAX_LATER]
    exams = list(getattr(week, "exams", None) or [])[:MAX_EXAMS]
    incomplete = bool(getattr(week, "incomplete", False))    # some courses did not load: never an all-clear
    gap = "(Some of my courses did not load, so this list may be incomplete.)"
    out = ["Hi [name],", "", "Hope you are well. A quick note on where my week stands.", ""]
    if urgent:
        out += ["My key priorities this week:"] + ([gap] if incomplete else []) \
            + _bullets(urgent, "[where I am, what is left]") + [""]
    elif incomplete:
        out += [gap + " My focus: [what you are working on]", ""]
    else:
        out += ["Nothing is due this week on Canvas. My focus: [what you are working on]", ""]
    if later:
        out += ["Also on my radar:"] + _bullets(later, "[next step]") + [""]
    if exams:
        out += ["Exams coming up:"] + [f"• {e}" for e in exams] + [""]
    out += ["[Anything else: a win this week, where I could use help]", "", "Best,", first_name or "[your name]"]
    return subject, "\n".join(out)


def mailto(subject: str, body: str) -> str:
    """A mailto: link with no recipient (the student picks it in their own email app, so the app never
    takes a recipient from input); the body is cut to stay openable."""
    head = f"mailto:?subject={quote(subject[:200], safe='')}&body="
    if len(head) + len(quote(body, safe="")) <= MAILTO_MAX:
        return head + quote(body, safe="")
    lines = body.split("\n")
    tail = lines[-3:] if len(lines) > 3 and lines[-2] == "Best," else []    # keep the sign-off
    lines = lines[:len(lines) - len(tail)]
    room = MAILTO_MAX - len(head) - len(quote("\n".join([CUT] + tail), safe="")) - 3
    kept: list[str] = []
    for ln in lines:                            # whole lines from the top, measured encoded
        if len(quote("\n".join(kept + [ln]), safe="")) > room:
            break
        kept.append(ln)
    return head + quote("\n".join(kept + [CUT] + tail), safe="")
