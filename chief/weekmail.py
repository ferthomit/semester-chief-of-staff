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

MAX_PRIORITIES = 5
MAX_LATER = 3
MAX_EXAMS = 3
MAILTO_MAX = 1800          # longer mailto: links are cut or refused by some email apps


def _bullets(lines: list[str], note: str) -> list[str]:
    return [f"• {ln}: {note}" for ln in lines]


def draft(week, first_name: str, now: datetime, tzname: str) -> tuple[str, str]:
    """(subject, body) for the week starting today, from a chief.summary.Week (None: empty week)."""
    start = to_local(now, tzname).date()
    end = start + timedelta(days=6)
    span = (f"{start:%b} {start.day}–{end.day}" if start.month == end.month
            else f"{start:%b} {start.day} – {end:%b} {end.day}")
    subject = f"My priorities this week ({span})"
    urgent = [ln.text for ln in (getattr(week, "urgent", None) or [])][:MAX_PRIORITIES]
    later = [ln.text for ln in (getattr(week, "important", None) or [])][:MAX_LATER]
    exams = list(getattr(week, "exams", None) or [])[:MAX_EXAMS]
    out = ["Hi [name],", "", "Hope you are well. A quick note on where my week stands.", ""]
    if urgent:
        out += ["My key priorities this week:"] + _bullets(urgent, "[where I am, what is left]") + [""]
    else:
        out += ["Nothing is due this week on Canvas. My focus: [what you are working on]", ""]
    if later:
        out += ["Also on my radar:"] + _bullets(later, "[next step]") + [""]
    if exams:
        out += ["Exams coming up:"] + [f"• {e}" for e in exams] + [""]
    out += ["[Anything else: a win this week, where I could use help]", "", "Best,", first_name or "[your name]"]
    return subject, "\n".join(out)


def mailto(to: str, subject: str, body: str) -> str:
    """A mailto: link the student's own email app opens; the body is cut to stay openable."""
    if len(body) > MAILTO_MAX:
        body = body[:MAILTO_MAX].rsplit("\n", 1)[0] + "\n[…cut: paste the rest from the page]"
    to = "".join(ch for ch in (to or "") if ch.isalnum() or ch in "@.+-_,")   # an address list, nothing else
    return f"mailto:{to}?subject={quote(subject)}&body={quote(body)}"
