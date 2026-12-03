"""Each Canvas assignment's share of the course grade. Code only, no AI, no network.

Raw Canvas points are not comparable across courses: a 160-point project in one course and a
10-point homework in another say nothing about which matters more. What matters is the share
of the final grade, which code computes from Canvas data alone:

- Weighted course (Canvas `apply_assignment_group_weights`, group weights summing to more than 0):
  share = group weight / (sum of the weights of the groups that hold graded work)
          x points / (points of the graded work in that group).            basis "weights"
- Any other course: share = points / (points of the course's graded work), but only when the
  course has at least MIN_GRADED graded assignments worth MIN_TOTAL_POINTS or more in all
  (else a single assignment would look like 100% of the grade).             basis "points"

"Graded" = finite points above 0, not omit_from_final_grade, grading type not "not_graded".
Drop-lowest rules are ignored (the display says "≈"). Syllabus lines and calendar events have
no share. Odd data (strings, None, NaN, huge numbers, missing ids) gives "unknown", never a crash.
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit

from .models import Item

MIN_GRADED = 4              # unweighted course: graded assignments needed for a points share
MIN_TOTAL_POINTS = 50.0     # ... and points they must add up to
POINTS_PER_SHARE = 1000.0   # scorer: share -> points-equivalent, so 10%+ of the grade gets the full
                            # bonus that 100+ points got (and the lead time follows the same scale)
MAJOR_SHARE = 0.10          # scorer and summary: 10%+ of the grade is major work
MAJOR_POINTS = 50.0         # the points rule when the share is unknown (unchanged)


# --------------------------------------------------------------------------- parsing

def _num(v: Any) -> Optional[float]:
    """A finite number, or None (bools, NaN, infinity, 400-digit integers, non-numeric strings)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, str):
        v = v.strip()[:40]
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _id(v: Any) -> Optional[int]:
    """An id as int (Canvas sends ints; digit strings are accepted), or None."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.strip().isdigit() and len(v.strip()) <= 30:
        return int(v.strip())
    if isinstance(v, float) and math.isfinite(v) and v.is_integer():
        return int(v)
    return None


def _sum(values: Iterable[float]) -> float:
    """A float sum that gives infinity instead of raising when it overflows (1e308 points)."""
    try:
        return math.fsum(values)
    except OverflowError:
        return math.inf


def _truthy(v: Any) -> bool:
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


def graded_points(raw: Any) -> Optional[float]:
    """The assignment's points if it counts toward the grade, else None."""
    if not isinstance(raw, dict):
        return None
    pts = _num(raw.get("points_possible"))
    if pts is None or pts <= 0:
        return None
    if _truthy(raw.get("omit_from_final_grade")):
        return None
    if str(raw.get("grading_type") or "").strip().lower() == "not_graded":
        return None
    types = raw.get("submission_types")
    if isinstance(types, list) and types and all(t == "not_graded" for t in types):
        return None
    return pts


def _groups(groups: Any) -> dict[int, tuple[float, str]]:
    """{group id: (weight >= 0, name)} from the assignment_groups rows (bad rows are skipped)."""
    out: dict[int, tuple[float, str]] = {}
    for g in groups if isinstance(groups, list) else []:
        if not isinstance(g, dict):
            continue
        gid = _id(g.get("id"))
        if gid is None or gid in out:
            continue
        w = _num(g.get("group_weight"))
        name = g.get("name")
        out[gid] = (max(0.0, w) if w is not None else 0.0, str(name)[:100] if isinstance(name, str) else "")
    return out


# --------------------------------------------------------------------------- shares

def shares(raws: Iterable[Any], weighted: bool, groups: Optional[list]) -> dict[int, tuple[float, str]]:
    """{assignment id: (share, basis)} for the graded assignments whose share can be computed.
    `groups` is the course's assignment_groups list, or None when it was not (or could not be)
    loaded: then the unweighted rule applies."""
    rows = [r for r in (raws or []) if isinstance(r, dict)]
    graded: list[tuple[int, Optional[int], float]] = []
    seen: set[int] = set()
    for r in rows:
        aid, pts = _id(r.get("id")), graded_points(r)
        if aid is None or pts is None or aid in seen:
            continue
        seen.add(aid)
        graded.append((aid, _id(r.get("assignment_group_id")), pts))

    gmap = _groups(groups) if weighted and groups is not None else {}
    if gmap and _sum(w for w, _ in gmap.values()) > 0:
        per_group: dict[int, float] = {}
        for _aid, gid, pts in graded:
            if gid in gmap:
                per_group[gid] = per_group.get(gid, 0.0) + pts
        active = {g: p for g, p in per_group.items() if p > 0 and math.isfinite(p)}
        wsum = _sum(gmap[g][0] for g in active)
        out: dict[int, tuple[float, str]] = {}
        if wsum <= 0 or not math.isfinite(wsum):
            return out                          # graded work only in 0% groups: unknown
        for aid, gid, pts in graded:
            if gid in active:
                s = gmap[gid][0] / wsum * pts / active[gid]
                if math.isfinite(s):
                    out[aid] = (min(1.0, max(0.0, s)), "weights")
        return out

    total = _sum(p for _a, _g, p in graded)
    if len(graded) < MIN_GRADED or total < MIN_TOTAL_POINTS or not math.isfinite(total):
        return {}
    return {aid: (min(1.0, pts / total), "points") for aid, _g, pts in graded}


def group_names(raws: Iterable[Any], groups: Optional[list]) -> dict[int, str]:
    """{assignment id: its assignment group's name} (for matching a syllabus grading line)."""
    gmap = _groups(groups) if groups is not None else {}
    out: dict[int, str] = {}
    for r in raws or []:
        if not isinstance(r, dict):
            continue
        aid, gid = _id(r.get("id")), _id(r.get("assignment_group_id"))
        if aid is not None and gid in gmap and gmap[gid][1]:
            out[aid] = gmap[gid][1]
    return out


def apply(items: dict[int, Item], raws: list, weighted: bool, groups: Optional[list]) -> None:
    """Set grade_share / grade_basis (and grade_group when the groups name it) on one course's
    Canvas items, keyed by assignment id."""
    for aid, (share, basis) in shares(raws, weighted, groups).items():
        it = items.get(aid)
        if it is not None:
            it.grade_share, it.grade_basis = share, basis
    for aid, name in group_names(raws, groups).items():
        it = items.get(aid)
        if it is not None:
            it.grade_group = name


# --------------------------------------------------------------------------- scorer helpers

def known_share(item: Item) -> Optional[float]:
    """The item's share of its course grade (0..1), or None when unknown or malformed."""
    s = getattr(item, "grade_share", None)
    if isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(s) or not 0 <= s <= 1:
        return None
    return float(s)


def _points(item: Item) -> Optional[float]:
    p = getattr(item, "points", None)
    return p if isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(p) else None


def stake(item: Item) -> Optional[float]:
    """What is at stake, in points-equivalent: the share x 1000 when known (10% of the grade
    weighs what 100 points did), else the item's own points (None when unknown)."""
    s = known_share(item)
    return s * POINTS_PER_SHARE if s is not None else _points(item)


def is_major(item: Item) -> bool:
    """Big by its weight: 10%+ of the grade when the share is known, else 50+ points (as before)."""
    s = known_share(item)
    return s >= MAJOR_SHARE if s is not None else (_points(item) or 0) >= MAJOR_POINTS


# --------------------------------------------------------------------------- text

def pct(share: float) -> str:
    """'16%', '6.7%', '5%', '0.4%', '<0.1%', '0%'."""
    p = share * 100.0
    if p >= 9.95:
        return f"{p:.0f}%"
    if p >= 0.95:
        return f"{p:.1f}".rstrip("0").rstrip(".") + "%"
    if p >= 0.05:
        return f"{p:.1f}%"
    return "0%" if p <= 0 else "<0.1%"


def reason(item: Item) -> str:
    """The scorer's reason: '≈ 16% of grade (160 points)', '≈ 16% of the course's Canvas points
    (160 points)', or '160 points' when the share is unknown ('' without points)."""
    pts, s = _points(item), known_share(item)
    if not pts:
        return ""
    if s is None:
        return f"{pts:g} points"
    what = "of grade" if item.grade_basis == "weights" else "of the course's Canvas points"
    return f"≈ {pct(s)} {what} ({pts:g} points)"


def label(item: Item) -> str:
    """The display: '≈16% of grade · 160 pts', '≈16% of Canvas points · 160 pts', '160 pts', ''."""
    pts, s = _points(item), known_share(item)
    if not pts:
        return ""
    if s is None:
        return f"{pts:g} pts"
    what = "of grade" if item.grade_basis == "weights" else "of Canvas points"
    return f"≈{pct(s)} {what} · {pts:g} pts"


# --------------------------------------------------------------------------- links

_URL_BAD = re.compile(r"[\s\"<>\\]")


def syllabus_url(item: Item) -> Optional[str]:
    """The course's Canvas syllabus page, built only from the item's own Canvas link (trusted
    data from the source, https only): '<https://host>/courses/<course id>/assignments/syllabus'.
    None when the item has no such link, or its link is not a page of the item's course."""
    url, cid = getattr(item, "url", None), getattr(item, "course_id", None)
    if not isinstance(url, str) or not url.startswith("https://") or len(url) >= 500 or _URL_BAD.search(url):
        return None
    if isinstance(cid, bool) or not isinstance(cid, int) or cid <= 0:
        return None
    try:
        p = urlsplit(url)
        host, port = (p.hostname or "").lower(), p.port
    except ValueError:                       # a bad port or IPv6 literal
        return None
    if p.scheme != "https" or not host or p.username or p.password or not re.fullmatch(r"[a-z0-9.\-]+", host):
        return None
    if not re.match(rf"/courses/{cid}(?:/|$)", p.path or ""):
        return None
    netloc = host if port in (None, 443) else f"{host}:{port}"
    return f"https://{netloc}/courses/{cid}/assignments/syllabus"
