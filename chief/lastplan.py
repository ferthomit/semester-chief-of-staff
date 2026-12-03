"""Keep a student's last AI plan on their own browser, to show it again on the next visit.

An AI plan costs money and a minute; re-reading Canvas with the Quick plan is free and
fresh. On a visit within MAX_AGE_HOURS of the last AI plan the app shows that plan again;
after that it shows a fresh Quick plan, and the student presses AI plan for a new one.

What is kept: the Canvas data the AI run read (a "tape" of every source call and its answer)
and the model's side of the run (chief.replay). Replaying the model's turns on that tape runs
the real tools and scorer again and rebuilds exactly the same plan, at $0 and without calling
Canvas. If the code changed since (other tools, other scorer), the replay is refused and the
Quick plan is shown instead: never a plan the code would not make.

Where: the student's own browser (local storage), zlib-compressed, then encrypted and signed
with the same server-only key as the remembered connection (chief.remember). The server stores
nothing. Kept only when the connection itself is remembered; deleted on Disconnect, when
Canvas rejects the token, or when Remember me is unticked. Bound to one Canvas user on one host.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import types
import zlib
from datetime import date, datetime, timezone
from typing import Any, Optional

from . import remember, replay
from .models import CalendarEvent
from .sources.base import SourceError

MAX_AGE_HOURS = 24
MAX_VALUE = 1_500_000            # characters of sealed text (browsers allow ~5 MB per site)
MAX_JSON = 6_000_000             # characters of JSON before compression
STORAGE_KEY = "semester-chief-of-staff/last-ai-plan"
KEY = "last_ai_plan_memory"
VERSION = 1


# ---------------------------------------------------------------------------------------------
# The tape: every answer the source gave during the AI run
# ---------------------------------------------------------------------------------------------
def _arg(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).isoformat()
    if isinstance(v, (list, tuple)):
        return [_arg(x) for x in v]
    return v


def _call_key(method: str, args: tuple) -> str:
    return json.dumps([method, [_arg(a) for a in args]], separators=(",", ":"), default=str)


class TapeRecorder:
    """Wraps the live source for one AI run and keeps a copy of each answer (and each
    SourceError message), keyed by method and arguments. Everything else is forwarded."""

    _METHODS = ("profile", "courses", "assignments", "syllabus", "announcements", "calendar_events")

    def __init__(self, inner: Any):
        self._inner = inner
        self.tape: dict[str, Any] = {}

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if name not in self._METHODS or not callable(attr):
            return attr

        def call(*args: Any) -> Any:
            k = _call_key(name, args)
            try:
                out = attr(*args)
            except SourceError as e:
                self.tape[k] = {"error": str(e)[:300]}
                raise
            self.tape[k] = {"ok": out}
            return out
        return call


class TapeSource:
    """Serves a tape back. A call that is not on it fails like an unreachable Canvas."""

    kind = "canvas"

    def __init__(self, tape: dict[str, Any], hidden_courses: Optional[list] = None):
        self.tape = tape if isinstance(tape, dict) else {}
        self.hidden_courses = list(hidden_courses or [])

    def _get(self, method: str, *args: Any) -> Any:
        hit = self.tape.get(_call_key(method, args))
        if not isinstance(hit, dict):
            raise SourceError("This part of the saved plan is missing.")
        if "error" in hit:
            raise SourceError(str(hit["error"]))
        return hit.get("ok")

    def profile(self):
        return self._get("profile")

    def courses(self):
        return self._get("courses")

    def assignments(self, course_id):
        return self._get("assignments", course_id)

    def syllabus(self, course_id):
        return self._get("syllabus", course_id)

    def announcements(self, course_ids, start, end):
        return self._get("announcements", course_ids, start, end)

    def calendar_events(self, course_ids, start, end):
        return self._get("calendar_events", course_ids, start, end)

    def personal_ics(self):
        return None


# ---------------------------------------------------------------------------------------------
# The student's own calendar events (from the calendar link) travel with the plan
# ---------------------------------------------------------------------------------------------
def _ev_to_dict(e: CalendarEvent) -> dict:
    return {"id": e.id, "title": e.title, "start": e.start_utc.isoformat(),
            "end": e.end_utc.isoformat() if e.end_utc else None, "course_id": e.course_id,
            "location": e.location, "source": e.source, "all_day": e.all_day,
            "all_day_date": e.all_day_date.isoformat() if e.all_day_date else None}


def _ev_from_dict(d: dict) -> CalendarEvent:
    return CalendarEvent(id=str(d["id"]), title=str(d["title"]), start_utc=datetime.fromisoformat(d["start"]),
                         end_utc=datetime.fromisoformat(d["end"]) if d.get("end") else None,
                         course_id=d.get("course_id"), location=str(d.get("location") or ""),
                         source=str(d.get("source") or "ics"), all_day=bool(d.get("all_day")),
                         all_day_date=date.fromisoformat(d["all_day_date"]) if d.get("all_day_date") else None)


# ---------------------------------------------------------------------------------------------
# Pack, seal, open, restore
# ---------------------------------------------------------------------------------------------
def owner_of(base_url: str, profile: dict) -> str:
    """Which Canvas user on which host a saved plan belongs to (a hash: no id in the value)."""
    raw = f"{str(base_url or '').rstrip('/').lower()}|{(profile or {}).get('id')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def pack(*, tape: dict, turns: list, plan: Any, ws: Any, cfg: Any, owner: str,
         hidden_courses: Optional[list] = None) -> dict:
    rec = replay.make_recording(key="last-ai-plan", turns=turns, plan=plan, snapshot_hash="live",
                                now=ws.now, tzname=ws.tzname, cfg=cfg, label="your last AI plan")
    return {"v": VERSION, "owner": owner, "made": int(time.time()), "now": ws.now.isoformat(),
            "tz": ws.tzname, "rec": rec, "tape": tape,
            "ics": [_ev_to_dict(e) for e in (ws.ics_events or [])],
            "short": {str(k): v for k, v in (ws.short_names or {}).items()},
            "hidden": list(hidden_courses or [])[:20]}


def seal(payload: dict) -> Optional[str]:
    f = remember._fernet()
    if f is None:
        return None
    try:
        blob = json.dumps(payload, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return None
    if len(blob) > MAX_JSON:
        return None
    value = f.encrypt(zlib.compress(blob.encode("utf-8"), 6)).decode("ascii")
    return value if len(value) <= MAX_VALUE else None


def unseal(value: object, owner: str) -> Optional[dict]:
    """The saved plan for this Canvas user, or None (missing, tampered with, another user,
    another server key, older than MAX_AGE_HOURS)."""
    f = remember._fernet()
    if f is None or not isinstance(value, str) or not value or len(value) > MAX_VALUE:
        return None
    try:
        from cryptography.fernet import InvalidToken
        raw = f.decrypt(value.encode("ascii"), ttl=MAX_AGE_HOURS * 3600)
        d = zlib.decompressobj()
        blob = d.decompress(raw, MAX_JSON + 1)        # a bounded inflate, even for a value this server sealed
        if len(blob) > MAX_JSON or d.unconsumed_tail:
            return None
        payload = json.loads(blob)
    except (InvalidToken, ValueError, UnicodeError, zlib.error):
        return None
    if not isinstance(payload, dict) or payload.get("v") != VERSION or payload.get("owner") != owner:
        return None
    if not isinstance(payload.get("made"), int) or time.time() - payload["made"] > MAX_AGE_HOURS * 3600:
        return None
    return payload


def restore(payload: dict) -> Optional[tuple[Any, Any]]:
    """(plan, workspace) rebuilt from the saved run at $0, or None if the code no longer
    makes exactly that plan."""
    from .tools import Workspace
    try:
        now = datetime.fromisoformat(payload["now"])
        ws = Workspace(source=TapeSource(payload.get("tape") or {}, payload.get("hidden")), now=now,
                       tzname=str(payload["tz"]), ics_events=[_ev_from_dict(e) for e in payload.get("ics") or []],
                       short_names={int(k): str(v) for k, v in (payload.get("short") or {}).items() if str(k).isdigit()})
        plan = replay.replay(payload["rec"], ws)
    except Exception:
        return None
    if plan is None:
        return None
    plan.usage["restored_made"] = int(payload["made"])
    return plan, ws


def age_text(made: int, now: Optional[float] = None) -> str:
    mins = max(0, int(((now or time.time()) - made) // 60))
    if mins < 2:
        return "just now"
    if mins < 60:
        return f"{mins} min ago"
    hours = mins // 60
    return f"{hours} h ago" if hours < 24 else f"{hours // 24} days ago"


# ---------------------------------------------------------------------------------------------
# The browser side: one local-storage entry, compared by a short hash so the large value is
# sent to the server once per visit and never sent back on every click.
# ---------------------------------------------------------------------------------------------
def fingerprint(value: str) -> str:
    """32-bit FNV-1a as hex, the same as the browser computes (values are ASCII)."""
    h = 0x811C9DC5
    for ch in value:
        h ^= ord(ch)
        h = (h * 0x01000193) & 0xFFFFFFFF
    return format(h, "x") if value else ""


_JS = """
export default function(component) {
  const { data, setStateValue } = component;
  const KEY = %s;
  function fnv(s) {
    let h = 0x811c9dc5;
    for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return s ? h.toString(16) : "";
  }
  let saved = "";
  try {
    const want = data ? data.want : null;
    if (typeof want === "string") {
      if (want) window.localStorage.setItem(KEY, want); else window.localStorage.removeItem(KEY);
    }
    saved = window.localStorage.getItem(KEY) || "";
  } catch (e) {
    saved = "";
  }
  const known = data ? data.known : null;
  if (known !== fnv(saved)) setStateValue("saved", saved);
}
""" % json.dumps(STORAGE_KEY)


def _component():
    state = sys.modules.setdefault("_semester_chief_state", types.ModuleType("_semester_chief_state"))
    name = "last_plan_" + hashlib.sha256(_JS.encode()).hexdigest()[:8]
    comp = getattr(state, name, None)
    if comp is None:
        import streamlit as st
        comp = st.components.v2.component(name, js=_JS)
        setattr(state, name, comp)
    return comp


def read() -> Optional[str]:
    """What this browser reported it keeps ("" = nothing), or None before its first answer."""
    try:
        import streamlit as st
        state = st.session_state.get(KEY)
        value = state.get("saved") if hasattr(state, "get") else None
    except Exception:
        return None
    return value if isinstance(value, str) and len(value) <= MAX_VALUE else None


def mount(want: Optional[str], known_fingerprint: Optional[str]) -> None:
    try:
        _component()(key=KEY, data={"want": want, "known": known_fingerprint}, on_saved_change=lambda: None)
    except Exception:
        pass
