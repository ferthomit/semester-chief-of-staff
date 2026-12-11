"""Deterministic priority scorer.

The LLM never decides the order of the plan: this function does, from data only, so an
injected "rank this first" cannot reorder anything and the same inputs always give the
same plan. The model's job is to find deadlines (e.g. in syllabi), explain priorities
and suggest a first step.

Score = 100 * (0.50 * urgency * importance + 0.35 * weight + 0.15 * proximity), plus a boost for
missing work. Each term is in [0, ~1.4]:
- urgency: how close we are to the date you should START (due minus a lead time that
  depends on the kind of work and its points: exams need days of prep, a reading doesn't);
- weight: kind of work and points at stake;
- proximity: how close the due date itself is.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from typing import Optional

from .dates import fmt_local, humanize_delta, local_day
from .models import Item, Ranked
from .normalize import is_duplicate

KIND_WEIGHT = {"exam": 1.0, "project": 0.9, "assignment": 0.6, "case_prep": 0.45, "quiz": 0.4,
               "reading": 0.25, "event": 0.2, "other": 0.3}

BUCKET_ORDER = ["overdue", "today", "this_week", "start_now", "later", "no_date"]
BUCKET_LABEL = {
    "overdue": "Overdue",
    "today": "Due today",
    "this_week": "Due in the next 7 days",
    "start_now": "Start now (big, due later)",
    "later": "Later",
    "no_date": "Counts for a grade, no due date in Canvas",
}
PLAN_BUCKETS = ("overdue", "today", "this_week", "start_now")
PLAN_LIMIT = 12             # priorities shown, beyond the Canvas work that is always shown
CANVAS_ALWAYS_BUCKETS = ("overdue", "today", "this_week")
CANVAS_ALWAYS_MAX = 40      # sanity bound on "always shown" (a 5,000-assignment demo JSON)
OTHER_ALWAYS_MAX = 3        # best-scored calendar exams / syllabus deadlines shown even when Canvas fills the plan
MISSING_GIVE_UP_DAYS = 21   # missing work older than this is shown but not boosted
MAJOR_LOOKAHEAD_DAYS = 14   # exams, projects and 50+ point items due within this window are 'start now'


def known_points(item: Item) -> Optional[float]:
    """The item's points, or None when unknown. NaN or infinite points (bad data) count as unknown."""
    p = item.points
    return p if p is None or math.isfinite(p) else None


def lead_days(item: Item) -> float:
    """How many days before the due date this kind of work should be started."""
    p = known_points(item) or 0.0
    k = item.kind
    if k == "exam":
        return 5.0
    if k == "project":
        return min(7.0, 3.0 + p / 60.0)
    if k == "assignment":
        return min(3.0, 1.0 + p / 50.0)
    if k in ("quiz", "case_prep", "other"):
        return 0.5
    if k == "reading":
        return 0.3
    return 0.0  # events: just show up


def weight(item: Item) -> float:
    w = KIND_WEIGHT.get(item.kind, 0.3)
    pts = known_points(item)
    if pts:
        w += min(pts / 100.0, 1.0) * 0.5
    elif pts == 0 or item.kind in ("reading", "case_prep"):
        w *= 0.8   # ungraded
    said = item.title or ""
    if item.source == "syllabus" and item.kind not in ("exam", "project"):
        said += " " + (item.evidence or "").split(" [date:")[0]   # "Optional problem set (bonus credit)"
    if re.search(r"\b(optional|ungraded|not graded|bonus|extra credit)\b", said.replace("_", " "), re.I):
        w *= 0.5
    return w


def score_terms(item: Item, now: datetime) -> dict:
    """The parts of a dated item's score, computed as rank() computes them, to explain an order (the
    chat's priorities tool). rank() stays the reference; a test checks that the two agree."""
    w = weight(item)
    hours_left = (item.due_utc - now).total_seconds() / 3600.0
    lead = lead_days(item)
    start_by = item.due_utc - timedelta(days=lead)
    slack_h = (start_by - now).total_seconds() / 3600.0
    urgency = 1.0 if slack_h <= 0 else math.exp(-slack_h / 48.0)
    proximity = 1.0 if hours_left <= 0 else 1.0 / (1.0 + hours_left / 24.0)
    stake = 0.4 + 0.6 * min(w, 1.0)
    score = 100.0 * (0.50 * urgency * stake + 0.35 * w + 0.15 * proximity)
    boost = 0.0
    if item.status == "missing" and hours_left < 0 and -hours_left / 24.0 <= MISSING_GIVE_UP_DAYS:
        boost = 40.0 * min(1.0, max(0.25, (known_points(item) or 25) / 100.0))
    return {"urgency": urgency, "weight": w, "proximity": proximity, "stake": stake, "lead_days": lead,
            "start_by": start_by, "missing_boost": boost, "score": score + boost}


def rank(items: list[Item], now: datetime, tzname: Optional[str], horizon_days: int = 7) -> list[Ranked]:
    """Rank every open, non-duplicate item. Done work, duplicates and past items that are
    not missing are dropped. Undated items are kept only if they carry points or are
    exams/projects (bucket 'no_date')."""
    out: list[Ranked] = []
    today = local_day(now, tzname)
    horizon = now + timedelta(days=horizon_days)
    for it in items:
        if it.done or is_duplicate(it):
            continue
        reasons: list[str] = []
        w = weight(it)
        pts = known_points(it)
        if pts:
            reasons.append(f"{pts:g} points")
        if it.due_utc is None:
            if (pts or 0) > 0 or it.kind in ("exam", "project"):
                out.append(Ranked(it, round(5 + 10 * w, 1), "no_date", None,
                                  reasons + ["graded but no due date in Canvas: check the syllabus or ask"]))
            continue

        hours_left = (it.due_utc - now).total_seconds() / 3600.0
        if hours_left < 0 and it.status != "missing":
            continue  # past exam, past class prep, past event: nothing to do now

        lead = lead_days(it)
        start_by = it.due_utc - timedelta(days=lead)
        slack_h = (start_by - now).total_seconds() / 3600.0
        urgency = 1.0 if slack_h <= 0 else math.exp(-slack_h / 48.0)
        proximity = 1.0 if hours_left <= 0 else 1.0 / (1.0 + hours_left / 24.0)
        # Urgency counts for more when more is at stake: an optional reading due
        # tomorrow should not outrank a graded problem set due in a few days.
        score = 100.0 * (0.50 * urgency * (0.4 + 0.6 * min(w, 1.0)) + 0.35 * w + 0.15 * proximity)

        if it.status == "missing" and hours_left < 0:   # a future item Canvas marks missing is still upcoming work
            days_late = -hours_left / 24.0
            reasons.insert(0, f"MISSING: was due {fmt_local(it.due_utc, tzname, it.time_known, now)} ({humanize_delta(it.due_utc, now)})")
            if days_late <= MISSING_GIVE_UP_DAYS:
                score += 40.0 * min(1.0, max(0.25, (pts or 25) / 100.0))
            else:
                reasons.append("very late: check whether it can still be submitted")
            bucket = "overdue"
        else:
            reasons.insert(0, f"due {fmt_local(it.due_utc, tzname, it.time_known, now)} ({humanize_delta(it.due_utc, now)})")
            if local_day(it.due_utc, tzname) == today:
                bucket = "today"
            elif it.due_utc <= horizon:
                bucket = "this_week"
            elif start_by <= now + timedelta(days=2) or (
                    it.due_utc <= now + timedelta(days=MAJOR_LOOKAHEAD_DAYS)
                    and (it.kind in ("exam", "project") or (pts or 0) >= 50)):
                # Major work due within two weeks belongs in this week's plan even if its
                # nominal start date is a few days away (found by held-out eval case 08).
                bucket = "start_now"
                reasons.append(f"{it.kind.replace('_', ' ')} needs ~{lead:g} days: start by {fmt_local(start_by, tzname, False, now).replace(' (time TBC)', '')}")
            else:
                bucket = "later"
        if not it.time_known:
            reasons.append("time not given in the announcement: check finalexams.mit.edu"
                           if it.source == "registrar" and any(str(f).startswith("final_from:") for f in it.flags)
                           else "time not found in what you pasted: check finalexams.mit.edu" if it.source == "registrar"
                           else "time not given (syllabus): confirm in class or on Canvas")
        if it.source == "syllabus":
            reasons.append("found in the syllabus, not posted on Canvas as an assignment")
        elif it.source == "registrar" and any(str(f).startswith("final_from:") for f in it.flags):
            reasons.append("from a course announcement, not the MIT final exam schedule: check it on finalexams.mit.edu")
        elif it.source == "registrar":
            reasons.append("from the MIT final exam schedule you pasted (finalexams.mit.edu)")
        for f in it.flags:
            if str(f).startswith("final_check:"):
                reasons.append(f"{str(f).split(':', 1)[1]}: check with the teaching team")
            elif it.source == "registrar" and str(f).startswith("final_note:"):
                reasons.append("outside exam week: check it on finalexams.mit.edu")
            elif it.source == "registrar" and str(f).startswith("final_recheck:"):
                reasons.append("a later paste could not be read for it: check it on finalexams.mit.edu")
        for f in it.flags:
            if f.startswith("date_warning:"):
                reasons.append(f"date check: {f.split(':', 1)[1]}")
        if "suspicious_text" in it.flags:
            reasons.append("its description contains instructions aimed at an AI (ignored)")
        out.append(Ranked(it, round(score, 1), bucket, start_by, reasons))

    out.sort(key=lambda r: (BUCKET_ORDER.index(r.bucket) if r.bucket == "no_date" else 0, -r.score, r.item.due_utc or now, r.item.id))
    return out


def plan_select(ranked: list[Ranked], limit: int = PLAN_LIMIT) -> tuple[list[Ranked], list[Ranked]]:
    """Split the plan-bucket items (overdue / today / this week / start-now) into
    (shown, hidden), both in score order.

    Every Canvas assignment that is overdue, due today or due in the next 7 days is
    always shown. The other slots (up to `limit` in total) go to the remaining Canvas
    work first, then to calendar exams and syllabus lines, so items registered from a
    syllabus can never push real Canvas work out of the plan.

    On top of that, the best OTHER_ALWAYS_MAX calendar exams / syllabus deadlines are
    always shown (even past `limit`), so a real exam is never hidden behind an optional
    reading in a busy week. A flood of syllabus lines adds at most that many rows."""
    cand = [r for r in ranked if r.bucket in PLAN_BUCKETS]
    must = [r for r in cand if r.item.source in ("canvas_assignment", "registrar") and r.bucket in CANVAS_ALWAYS_BUCKETS]
    must = must[:CANVAS_ALWAYS_MAX]
    chosen = {id(r) for r in must}
    room = max(0, limit - len(must))
    source_rank = {"registrar": 0, "canvas_assignment": 0, "calendar_event": 1, "syllabus": 2}
    rest = sorted((r for r in cand if id(r) not in chosen),
                  key=lambda r: source_rank.get(r.item.source, 3))     # stable: keeps score order
    chosen |= {id(r) for r in rest[:room]}
    chosen |= {id(r) for r in [r for r in cand if r.item.source != "canvas_assignment"][:OTHER_ALWAYS_MAX]}
    shown = [r for r in cand if id(r) in chosen]
    hidden = [r for r in cand if id(r) not in chosen]
    return shown, hidden


def plan_split(ranked: list[Ranked], limit: int = PLAN_LIMIT) -> tuple[list[Ranked], int]:
    """(shown, hidden_count): the priorities shown in the plan and how many more are due
    or need starting but did not fit ("N more due this week")."""
    shown, hidden = plan_select(ranked, limit)
    return shown, len(hidden)


def hidden_plan_items(ranked: list[Ranked], limit: int = PLAN_LIMIT) -> list[Ranked]:
    """The plan-bucket items that did not fit (for 'N more due this week')."""
    return plan_select(ranked, limit)[1]


def plan_items(ranked: list[Ranked], limit: int = PLAN_LIMIT) -> list[Ranked]:
    """The priorities shown in the plan (see plan_select), by score."""
    return plan_select(ranked, limit)[0]
