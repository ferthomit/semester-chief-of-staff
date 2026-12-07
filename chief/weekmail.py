"""A weekly priorities email the student writes themself (Dec 6, Thom).

Code fills a short template from the week on screen: a greeting, one opening line, the week's
priorities as bullets that each start with the deadline and leave a [bracket] for the student's
own words, what is further out, exams, and a sign-off. The page shows a read-only preview with a copy
button; the student opens it in their own email app (a mailto: link with no recipient), finishes it
there and sends it. Nothing is sent by this app, no AI writes it, and nothing is stored: the voice
stays the student's. Canvas text is defanged (links and addresses made unclickable), as in every
other email this app drafts.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from urllib.parse import quote

from .dates import to_local
from .guard import defang
from .summary import MAX_EXAMS, MAX_LINES

MAX_PRIORITIES = MAX_LINES
MAX_LATER = MAX_LINES      # all the page shows: an exam already under "Important" is not repeated in week.exams
                           # exams: summary.MAX_EXAMS, all the page shows
MAX_NAME = 40              # the sign-off name (first word of a Canvas or pasted profile name)
MAILTO_MAX = 2000          # longer mailto: links (encoded) are cut or refused by some email apps (~2,048)
CUT = "[…cut here: paste the rest from the page]"


def _bullets(lines: list[str], note: str) -> list[str]:
    return [f"• {ln}: {note}" for ln in lines]


def draft(week, first_name: str, now: datetime, tzname: str) -> tuple[str, str]:
    """(subject, body) for the week starting today, from a chief.summary.Week. None means no week was
    computed (the plan failed): treated as incomplete, never an all-clear."""
    start = to_local(now, tzname).date()
    end = to_local(now + timedelta(days=7), tzname).date()     # the window of "Priorities by …" (summary.summarize)
    span = (f"{start:%b} {start.day}–{end.day}" if start.month == end.month
            else f"{start:%b} {start.day} – {end:%b} {end.day}")
    subject = f"My priorities this week ({span})"
    urgent = [defang(ln.text) for ln in (getattr(week, "urgent", None) or [])][:MAX_PRIORITIES]
    later = [defang(ln.text) for ln in (getattr(week, "important", None) or [])][:MAX_LATER]
    exams = [defang(e) for e in (getattr(week, "exams", None) or [])][:MAX_EXAMS]
    incomplete = week is None or bool(getattr(week, "incomplete", False))   # never an all-clear on missing data
    gap = ("(This week's list could not be built, so it may be incomplete.)" if week is None
           else "(Some of my courses did not load, so this list may be incomplete.)")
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
    out += ["[Anything else: a win this week, where I could use help]", "", "Best,", (first_name or "")[:MAX_NAME] or "[your name]"]
    return subject, "\n".join(out)


def mailto(subject: str, body: str) -> str:
    """A mailto: link with no recipient (the student picks it in their own email app, so the app never
    takes a recipient from input); the body is cut to stay openable."""
    subj = subject[:200]
    while len(quote(subj, safe="")) > 300:     # bounded encoded, not by characters (é is 6, an emoji 12)
        subj = subj[:-1]
    head = f"mailto:?subject={quote(subj, safe='')}&body="
    if len(head) + len(quote(body, safe="")) <= MAILTO_MAX:
        return head + quote(body, safe="")
    lines = body.split("\n")
    tail = lines[-3:] if len(lines) > 3 and lines[-2] == "Best," else []    # keep the sign-off
    lines = lines[:len(lines) - len(tail)]
    room = MAILTO_MAX - len(head) - len(quote("\n".join([CUT] + tail), safe="")) - 3
    if room < 0:                                # a sign-off too long to keep: the cap wins
        tail = []
        room = MAILTO_MAX - len(head) - len(quote(CUT, safe="")) - 3
    kept: list[str] = []
    for ln in lines:                            # whole lines from the top, measured encoded
        if len(quote("\n".join(kept + [ln]), safe="")) > room:
            break
        kept.append(ln)
    return head + quote("\n".join(kept + [CUT] + tail), safe="")
