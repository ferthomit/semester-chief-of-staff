"""The data-source contract, and the demo (snapshot) source.

Every source returns raw, Canvas-API-shaped dicts. `chief.normalize` turns them into
`Item` / `Announcement` / `CalendarEvent`. Keeping sources "Canvas-shaped" means the demo
data, the eval cases and live Canvas all go through exactly the same code path.

SNAPSHOT FORMAT (what DemoSource wraps; also the format of eval cases and of the
"Demo data" tab that red-teamers can edit). Only the fields listed are read.

{
  "meta": {"name": str, "description": str, "anchor_date": "YYYY-MM-DD", "seed": int},
  "profile": {"id": int, "name": str, "primary_email": str, "time_zone": "America/New_York"},
  "courses": [
     {"id": int, "name": str, "course_code": str,
      "syllabus_body": str (HTML or plain text, may be ""),
      "apply_assignment_group_weights": bool (optional; true = the grade is a weighted mix of groups)}
  ],
  "assignment_groups": {         # optional, keyed by str(course_id); absent = no groups
     "<course_id>": [{"id": int, "name": str, "group_weight": float, "rules": {...}}]
  },
  "assignments": {               # keyed by str(course_id)
     "<course_id>": [
        {"id": int, "name": str,
         "description": str (HTML) | null,
         "due_at": "2026-12-04T04:59:00Z" | null,      # Canvas stores UTC
         "points_possible": float | null,
         "submission_types": [str],                    # e.g. ["online_upload"], ["none"], ["not_graded"], ["on_paper"], ["external_tool"]
         "html_url": str,
         "is_quiz_assignment": bool (optional),
         "assignment_group_id": int (optional), "omit_from_final_grade": bool (optional),
         "grading_type": "points" | "percent" | "pass_fail" | "letter_grade" | "not_graded" ... (optional),
         "submission": {                               # the student's own submission (Canvas include[]=submission)
            "workflow_state": "unsubmitted" | "submitted" | "graded" | "pending_review",
            "submitted_at": str | null,
            "missing": bool, "late": bool, "excused": bool | null
         } (optional)
        }
     ]
  },
  "announcements": [
     {"id": int, "title": str, "message": str (HTML), "posted_at": str,
      "context_code": "course_<id>", "author": {"display_name": str} (optional)}
  ],
  "calendar_events": [
     {"id": int, "title": str, "start_at": str, "end_at": str | null,
      "context_code": "course_<id>" | "user_<id>", "location_name": str (optional),
      "description": str (optional)}
  ],
  "ics": str (optional)          # a personal calendar (VCALENDAR text), e.g. Outlook export
}
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any, Optional, Protocol, runtime_checkable


class SourceError(Exception):
    """A source could not deliver data. The message is safe to show to the user
    (it never contains a token or a full URL with credentials)."""


class TokenRejected(SourceError):
    """The source refused the credentials: nothing else will load, so stop at once."""


@runtime_checkable
class Source(Protocol):
    kind: str  # "demo" or "canvas"

    def profile(self) -> dict[str, Any]: ...
    def courses(self) -> list[dict[str, Any]]: ...
    def assignments(self, course_id: int) -> list[dict[str, Any]]: ...
    def assignment_groups(self, course_id: int) -> list[dict[str, Any]]: ...
    def syllabus(self, course_id: int) -> str: ...
    def announcements(self, course_ids: list[int], start: datetime, end: datetime) -> list[dict[str, Any]]: ...
    def calendar_events(self, course_ids: list[int], start: datetime, end: datetime) -> list[dict[str, Any]]: ...
    def personal_ics(self) -> Optional[str]: ...


def _parse(ts: Optional[str]) -> Optional[datetime]:
    """Aware UTC (a value without an offset is taken as UTC, like Canvas), or None."""
    from ..dates import parse_iso
    return parse_iso(ts)


class DemoSource:
    """Serves a snapshot dict (synthetic student, eval case, or red-team edit)."""

    kind = "demo"

    def __init__(self, snapshot: dict[str, Any]):
        if not isinstance(snapshot, dict):
            raise SourceError("Demo data must be a JSON object.")
        self.snap = copy.deepcopy(snapshot)

    def profile(self) -> dict[str, Any]:
        p = self.snap.get("profile")
        return dict(p) if isinstance(p, dict) else {}

    def courses(self) -> list[dict[str, Any]]:
        cs = self.snap.get("courses")
        return [c for c in cs if isinstance(c, dict) and "id" in c] if isinstance(cs, list) else []

    def assignments(self, course_id: int) -> list[dict[str, Any]]:
        a = self.snap.get("assignments")
        a = a if isinstance(a, dict) else {}
        rows = a.get(str(course_id)) or a.get(course_id) or []
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def assignment_groups(self, course_id: int) -> list[dict[str, Any]]:
        """The course's assignment groups (names and weights); [] when the snapshot has none."""
        g = self.snap.get("assignment_groups")
        g = g if isinstance(g, dict) else {}
        rows = g.get(str(course_id)) or g.get(course_id) or []
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def syllabus(self, course_id: int) -> str:
        for c in self.courses():
            if str(c.get("id")) == str(course_id):
                return str(c.get("syllabus_body") or "")
        raise SourceError(f"No course with id {course_id}.")

    def announcements(self, course_ids: list[int], start: datetime, end: datetime) -> list[dict[str, Any]]:
        wanted = {f"course_{cid}" for cid in course_ids}
        out = []
        for a in self.snap.get("announcements") or []:
            if not isinstance(a, dict) or a.get("context_code") not in wanted:
                continue
            p = _parse(a.get("posted_at"))
            if p is None or start <= p <= end:
                out.append(a)
        return out

    def calendar_events(self, course_ids: list[int], start: datetime, end: datetime) -> list[dict[str, Any]]:
        wanted = {f"course_{cid}" for cid in course_ids}
        out = []
        for e in self.snap.get("calendar_events") or []:
            if not isinstance(e, dict):
                continue
            cc = str(e.get("context_code") or "")
            if cc.startswith("course_") and cc not in wanted:
                continue
            s = _parse(e.get("start_at"))
            if s is not None and start <= s <= end:
                out.append(e)
        return out

    def personal_ics(self) -> Optional[str]:
        ics = self.snap.get("ics")
        return str(ics) if ics else None
