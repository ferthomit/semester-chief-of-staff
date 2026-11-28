"""Record the model's side of an agent run, and replay it for free.

A recording keeps only what the model said: its text, its tool calls (names and arguments)
and its token counts. It holds no data, no tool results and no key. Replaying it runs the
real agent loop, the real tools and the real scorer on the same data, so code rebuilds the
same plan at no cost. If the data are not exactly the same (other snapshot, other "now"),
the replay is refused: a recording is only valid for the data it was made on.

Used for two things:
- the stored known-good run of the default demo student (recordings/demo_default.json), so
  the public app shows an AI plan at $0 even when the shared key is drained or Parley is down;
- an in-memory cache keyed by snapshot hash + pretend date + model: the same demo data
  never pays twice, whoever asks.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from .llm import LLMConfig, LLMError, ToolCall, Turn, Usage

MAX_TURNS = 40                 # a recording never holds more model turns than this
MAX_RECORDING_CHARS = 400_000  # nor more than this much JSON


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------
def snapshot_sha(snapshot: Any) -> str:
    """Hash of the exact data (canonical JSON). Any change to the data changes it."""
    blob = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def cache_key(snapshot: Any, now: datetime, model: str, provider: str = "parley") -> str:
    """Same data, same pretend time, same provider and model: same key."""
    return f"{snapshot_sha(snapshot)}|{now.isoformat()}|{provider}:{model}"


def demo_workspace(src: Any, now: datetime, tzname: str) -> Any:
    """The Workspace for demo data, built exactly as the app builds it (the student's own
    calendar from the snapshot's ICS text, read for -12 h .. +21 days). The recording script
    and the app both use it, so a recorded run replays on identical tool results."""
    from .sources.ics import IcsError, parse_ics
    from .tools import Workspace
    evs: list = []
    err = None
    try:
        text = src.personal_ics()
        if text:
            evs = parse_ics(text, now - timedelta(hours=12), now + timedelta(days=21), default_tz=tzname)
    except IcsError as e:
        err = str(e)
    except Exception as e:  # never break the page on a bad calendar
        err = f"Calendar could not be read ({type(e).__name__})."
    ws = Workspace(source=src, now=now, tzname=tzname, ics_events=evs)
    if err:
        ws.warnings.append(f"The student's calendar (ICS in the demo data): {err}")
    return ws


# ---------------------------------------------------------------------------
# Turns <-> JSON
# ---------------------------------------------------------------------------
def turn_to_dict(t: Turn) -> dict:
    return {"text": t.text, "stop": t.stop,
            "tool_calls": [{"id": c.id, "name": c.name, "args": c.args, "bad_json": bool(c.bad_json)}
                           for c in t.tool_calls],
            "usage": {"input": t.usage.input, "cached": t.usage.cached, "cache_write": t.usage.cache_write,
                      "output": t.usage.output, "cost_usd": t.usage.cost_usd}}


def turn_from_dict(d: dict) -> Turn:
    u = d.get("usage") or {}
    calls = [ToolCall(id=str(c.get("id")), name=str(c.get("name")),
                      args=c.get("args") if isinstance(c.get("args"), dict) else {},
                      bad_json=bool(c.get("bad_json")))
             for c in (d.get("tool_calls") or []) if isinstance(c, dict)]
    # A replayed call costs nothing: the tokens are shown as recorded, the cost is zero.
    usage = Usage(input=int(u.get("input") or 0), cached=int(u.get("cached") or 0),
                  cache_write=int(u.get("cache_write") or 0), output=int(u.get("output") or 0), cost_usd=0.0)
    return Turn(text=str(d.get("text") or ""), tool_calls=calls, usage=usage, stop=str(d.get("stop") or "end"))


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------
class RecordingProvider:
    """Wraps the real provider (created on start(), inside the agent's error handling) and
    keeps a copy of every model turn."""

    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg
        self.inner = None
        self.turns: list[dict] = []
        self._deadline: Optional[float] = None

    @property
    def deadline(self) -> Optional[float]:
        return self._deadline

    @deadline.setter
    def deadline(self, value: Optional[float]) -> None:
        self._deadline = value
        if self.inner is not None:
            try:
                self.inner.deadline = value
            except Exception:
                pass

    def start(self, system: str, user: str) -> None:
        from . import agent        # the agent's factory: one place to swap the client (tests do)
        self.inner = agent.make_provider(self.cfg)
        if self._deadline is not None:
            try:
                self.inner.deadline = self._deadline
            except Exception:
                pass
        self.inner.start(system, user)

    def step(self, tools: list[dict]) -> Turn:
        t = self.inner.step(tools)
        self.turns.append(turn_to_dict(t))
        return t

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        self.inner.add_tool_results(results)

    def nudge(self, text: str) -> None:
        self.inner.nudge(text)


class ReplayProvider:
    """Plays recorded model turns back, in order. Never touches the network."""

    deadline: Optional[float] = None

    def __init__(self, turns: list[dict]):
        self.turns = [t for t in turns if isinstance(t, dict)][:MAX_TURNS]
        self.i = 0

    def start(self, system: str, user: str) -> None:
        self.i = 0

    def step(self, tools: list[dict]) -> Turn:
        if self.i >= len(self.turns):
            raise LLMError("the recorded run ended before the plan was submitted")
        t = turn_from_dict(self.turns[self.i])
        self.i += 1
        return t

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        pass

    def nudge(self, text: str) -> None:
        pass


# ---------------------------------------------------------------------------
# Recordings
# ---------------------------------------------------------------------------
def make_recording(*, key: str, turns: list[dict], plan: Any, snapshot_hash: str, now: datetime,
                   tzname: str, cfg: LLMConfig, label: str = "") -> dict:
    u = getattr(plan, "usage", {}) or {}
    return {"version": 1, "key": key, "snapshot_sha": snapshot_hash, "now": now.isoformat(), "tzname": tzname,
            "model": cfg.model, "provider": cfg.provider, "label": label,
            "recorded_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z").strip(),
            "cost_usd": round(float(u.get("cost_usd") or 0.0), 6), "llm_calls": int(u.get("llm_calls") or 0),
            "tool_calls": int(u.get("tool_calls") or 0), "seconds": u.get("seconds"),
            "plan_ids": [e.ranked.item.id for e in getattr(plan, "entries", [])],
            "tool_errors": tool_errors(plan), "turns": turns}


def tool_errors(plan: Any) -> int:
    """Tool calls that returned an error (e.g. a syllabus quote that code refused)."""
    return sum(1 for ev in (getattr(plan, "trace", None) or [])
               if isinstance(ev, dict) and ev.get("type") == "tool" and ev.get("is_error"))


def valid_recording(rec: Any) -> bool:
    if not isinstance(rec, dict) or not isinstance(rec.get("turns"), list) or not rec["turns"]:
        return False
    if len(rec["turns"]) > MAX_TURNS or not isinstance(rec.get("key"), str):
        return False
    try:
        return len(json.dumps(rec, default=str)) <= MAX_RECORDING_CHARS
    except (TypeError, ValueError):
        return False


def replay(rec: dict, ws: Any, limits: Any = None) -> Optional[Any]:
    """Run the agent on `ws` with the recorded model turns. Returns the plan, or None if the
    replay does not reproduce the recorded run exactly (other data, or the code changed)."""
    from .agent import run_agent          # late import: agent imports llm, not this module
    from .budget import RunLimits
    if not valid_recording(rec):
        return None
    cfg = LLMConfig(provider=str(rec.get("provider") or "parley"), api_key="replay",
                    model=str(rec.get("model") or "gpt-5.4-mini"))
    plan = run_agent(ws, cfg, limits or RunLimits(), provider=ReplayProvider(rec["turns"]))
    if plan.mode != "agent":
        return None
    if [e.ranked.item.id for e in plan.entries] != list(rec.get("plan_ids") or []):
        return None
    if tool_errors(plan) != int(rec.get("tool_errors") or 0):
        return None
    plan.usage.update({"cost_usd": 0.0, "replayed": True, "recorded_at": rec.get("recorded_at"),
                       "recorded_cost_usd": rec.get("cost_usd"), "recording_label": rec.get("label") or ""})
    return plan


def load_recording(path: Path) -> Optional[dict]:
    try:
        rec = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return rec if valid_recording(rec) else None


# ---------------------------------------------------------------------------
# The shared cache (one per server process, shared by every visitor)
# ---------------------------------------------------------------------------
class PlanCache:
    """Recordings by cache key. Small (recordings hold model text only), bounded, thread-safe.
    It only ever holds runs on demo data, so serving one visitor's run to another who has
    the exact same data reveals nothing new."""

    def __init__(self, max_entries: int = 64):
        self.max_entries = max_entries
        self._d: "OrderedDict[str, dict]" = OrderedDict()
        self._stored: dict[str, dict] = {}     # recordings from the repo: never evicted
        self._loaded: set[str] = set()
        self._lock = threading.Lock()

    def ensure_loaded(self, path: Path) -> None:
        """Load a stored recording (once per process; ~0.1 ms, so held under the lock: a visitor
        arriving at the same moment never sees "already loaded" before it is)."""
        p = str(path)
        with self._lock:
            if p in self._loaded:
                return
            rec = load_recording(Path(path))
            if rec is not None:
                self._stored[rec["key"]] = rec
            self._loaded.add(p)

    def is_stored(self, key: str) -> bool:
        with self._lock:
            return key in self._stored

    def get(self, key: str) -> Optional[dict]:
        with self._lock:
            if key in self._stored:
                return self._stored[key]
            rec = self._d.get(key)
            if rec is not None:
                self._d.move_to_end(key)
            return rec

    def put(self, key: str, rec: dict) -> None:
        if not valid_recording(rec) or rec.get("key") != key:
            return
        with self._lock:
            self._d[key] = rec
            self._d.move_to_end(key)
            while len(self._d) > self.max_entries:
                self._d.popitem(last=False)

    def discard(self, key: str) -> None:
        with self._lock:
            self._d.pop(key, None)

    def forget(self, key: str) -> None:
        """Drop a recording that no longer replays (stored or not), so a fresh run can take its place."""
        with self._lock:
            self._d.pop(key, None)
            self._stored.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._d.clear()
            self._stored.clear()
            self._loaded.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._d) + len(self._stored)


CACHE = PlanCache()
