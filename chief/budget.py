"""Caps, so that no input and no visitor can run up the bill or hang the app.

- RunLimits: per agent run (LLM calls, tool calls, dollars, seconds).
- Ledger: a small JSON file shared by all sessions of one server. It holds spend on the
  app's shared key (daily and total caps), run counts for rate limits, and email sends.
  On Streamlit Community Cloud the disk resets when the app restarts, so the ledger is a
  speed bump, not a vault; Parley's own monthly credit limit is the hard backstop.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class RunLimits:
    max_llm_calls: int = 14
    max_tool_calls: int = 45
    max_cost_usd: float = 0.30
    max_seconds: float = 150.0


class BudgetExceeded(Exception):
    pass


def data_dir() -> Path:
    p = Path(os.environ.get("CHIEF_DATA_DIR") or (Path.home() / ".semester-chief"))
    p.mkdir(parents=True, exist_ok=True)
    return p


class Ledger:
    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "ledger.json")

    @contextmanager
    def _locked(self) -> Iterator[dict]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a+", encoding="utf-8") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.seek(0)
            try:
                data = json.loads(fh.read() or "{}")
            except json.JSONDecodeError:
                data = {}
            yield data
            fh.seek(0)
            fh.truncate()
            fh.write(json.dumps(data))
            fh.flush()
            fcntl.flock(fh, fcntl.LOCK_UN)

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # ---- shared-key spend ---------------------------------------------------
    def shared_spend(self) -> tuple[float, float]:
        with self._locked() as d:
            return float(d.get("spend_day", {}).get(self._today(), 0.0)), float(d.get("spend_total", 0.0))

    def shared_allowed(self, daily_cap: float, total_cap: float) -> tuple[bool, str]:
        day, total = self.shared_spend()
        if total >= total_cap:
            return False, f"The app's shared key has used its total budget (${total_cap:.2f}). Use your own key."
        if day >= daily_cap:
            return False, f"The app's shared key has used today's budget (${daily_cap:.2f}). Use your own key or try tomorrow (UTC)."
        return True, ""

    def add_shared_spend(self, usd: float) -> None:
        with self._locked() as d:
            sd = d.setdefault("spend_day", {})
            today = self._today()
            sd[today] = round(float(sd.get(today, 0.0)) + usd, 6)
            for k in sorted(sd)[:-14]:
                sd.pop(k, None)
            d["spend_total"] = round(float(d.get("spend_total", 0.0)) + usd, 6)

    # ---- rate limits ----------------------------------------------------------
    def hit(self, bucket: str, limit: int, window_s: int) -> bool:
        """Record one event in `bucket`; return False (and don't record) if the limit for
        the sliding window is already reached."""
        now = time.time()
        with self._locked() as d:
            rl = d.setdefault("rate", {})
            events = [t for t in rl.get(bucket, []) if now - t < window_s]
            if len(events) >= limit:
                rl[bucket] = events
                return False
            events.append(now)
            rl[bucket] = events[-500:]
            # drop stale buckets
            for k in [k for k, v in rl.items() if not v or now - max(v) > 2 * 86400]:
                rl.pop(k, None)
            return True
