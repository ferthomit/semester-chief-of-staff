"""Caps, so that no input and no visitor can run up the bill or hang the app.

- RunLimits: per agent run (LLM calls, tool calls, dollars, seconds).
- Ledger: a small JSON file shared by all sessions of one server. It holds spend on the
  app's shared key (daily and total caps, and per user since Dec 3), in-flight reservations (a run reserves its
  per-run cap before it starts, so concurrent runs cannot overshoot the caps), run counts
  for rate limits, and email sends (keyed by a salted hash, never by address).
  On Streamlit Community Cloud the disk resets when the app restarts, so the ledger is a
  speed bump, not a vault; Parley's own monthly credit limit is the hard backstop.
"""
from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


# Key for hashing client identifiers (e.g. the visitor's IP) into rate-limit bucket names.
# Lives in this module (imported once per process), not in app.py (re-run on every click).
_CLIENT_SALT = (os.environ.get("CLIENT_HASH_SALT") or "").encode("utf-8") or os.urandom(32)


def client_key(raw: str) -> str:
    """Salted hash of a client identifier: rate limits per visitor without storing the IP."""
    return hmac.new(_CLIENT_SALT, str(raw).strip().lower().encode("utf-8"), hashlib.sha256).hexdigest()[:24]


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
    max_cost_usd: float = 0.25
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

    def shared_allowed(self, daily_cap: float, total_cap: float, need: float = 0.0) -> tuple[bool, str]:
        """True if today's and the total spend leave at least `need` dollars (pass the
        per-run cap before starting a run; 0 just checks the caps are not reached)."""
        day, total = self.shared_spend()
        if total >= total_cap or (need and total + need > total_cap + 1e-9):
            return False, f"The app's shared key has used its total budget (${total_cap:.2f}). Use your own key."
        if day >= daily_cap or (need and day + need > daily_cap + 1e-9):
            return False, f"The app's shared key has used today's budget (${daily_cap:.2f}). Use your own key or try tomorrow (UTC)."
        return True, ""

    # ---- per-user spend (Dec 3: $5 per user, no global cap by default) ----------
    USER_KEEP = 5000   # most recent users kept; older ones are dropped (the ledger stays small)

    def user_spend(self, user: str) -> float:
        with self._locked() as d:
            us = d.get("spend_user")
            return float(us.get(user, 0.0)) if isinstance(us, dict) and user else 0.0

    def user_allowed(self, user: str, user_cap: float) -> bool:
        """True while this user's booked spend is under their cap (checked during a run)."""
        return not user or self.user_spend(user) < user_cap

    def add_shared_spend(self, usd: float, run_id: str | None = None, user: str | None = None) -> None:
        """Book spend (call it after every model call, not after the run). With `run_id`,
        the same amount is taken off that run's reservation, so it is not counted twice.
        The spend also counts against `user` (or the user the reservation was made for)."""
        try:
            usd = max(0.0, float(usd))
        except (TypeError, ValueError):
            return
        with self._locked() as d:
            res0 = d.get("reserved")
            if not user and run_id and isinstance(res0, dict) and isinstance(res0.get(run_id), list) \
                    and len(res0[run_id]) >= 3:
                user = str(res0[run_id][2] or "")
            if user:
                us = d.get("spend_user")
                us = us if isinstance(us, dict) else {}
                us[user] = round(float(us.pop(user, 0.0)) + usd, 6)      # re-inserted: most recent last
                while len(us) > self.USER_KEEP:
                    us.pop(next(iter(us)))
                d["spend_user"] = us
            sd = d.setdefault("spend_day", {})
            today = self._today()
            sd[today] = round(float(sd.get(today, 0.0)) + usd, 6)
            for k in sorted(sd)[:-14]:
                sd.pop(k, None)
            d["spend_total"] = round(float(d.get("spend_total", 0.0)) + usd, 6)
            res = d.get("reserved")
            if run_id and isinstance(res, dict) and run_id in res:
                amount, started = res[run_id][0], res[run_id][1]
                res[run_id] = [round(max(0.0, float(amount) - usd), 6), started] + list(res[run_id][2:3])

    # ---- reservations (concurrent runs) ----------------------------------------
    RESERVATION_TTL_S = 900  # a run that died without releasing stops holding budget after this

    def _live_reservations(self, d: dict, now: float) -> dict:
        res = d.get("reserved")
        res = res if isinstance(res, dict) else {}
        live = {k: v for k, v in res.items()
                if isinstance(v, list) and len(v) in (2, 3) and now - float(v[1]) < self.RESERVATION_TTL_S}
        d["reserved"] = live
        return live

    def reserve_shared(self, run_id: str, amount: float, daily_cap: float, total_cap: float,
                       user: str | None = None, user_cap: float = float("inf")) -> tuple[bool, str]:
        """Reserve `amount` (the per-run cap) before a run starts. Refused unless today's and
        the total spend, plus every other run's reservation, plus `amount` fit in the caps,
        and (with `user`) unless that user's spend plus their runs in progress fit in `user_cap`."""
        now = time.time()
        with self._locked() as d:
            live = self._live_reservations(d, now)
            held = sum(float(v[0]) for k, v in live.items() if k != run_id)
            day = float(d.get("spend_day", {}).get(self._today(), 0.0))
            total = float(d.get("spend_total", 0.0))
            if total + held + amount > total_cap + 1e-9:
                return False, (f"The app's shared key has used its total budget (${total_cap:.2f}), "
                               "counting runs in progress. Use your own key.")
            if day + held + amount > daily_cap + 1e-9:
                return False, (f"The app's shared key has used today's budget (${daily_cap:.2f}), "
                               "counting runs in progress. Use your own key or try tomorrow (UTC).")
            if user:
                us = d.get("spend_user")
                mine = float(us.get(user, 0.0)) if isinstance(us, dict) else 0.0
                mine_held = sum(float(v[0]) for k, v in live.items() if k != run_id and len(v) >= 3 and v[2] == user)
                if mine + mine_held + amount > user_cap + 1e-9:
                    return False, (f"You have used this app's AI budget for one person (${user_cap:.2f}). "
                                   "The Quick plan still works.")
            live[run_id] = [round(float(amount), 6), now] + ([user] if user else [])
            return True, ""

    def release_shared(self, run_id: str) -> None:
        with self._locked() as d:
            self._live_reservations(d, time.time()).pop(run_id, None)

    def reserved_total(self) -> float:
        with self._locked() as d:
            return round(sum(float(v[0]) for v in self._live_reservations(d, time.time()).values()), 6)

    # ---- rate limits ----------------------------------------------------------
    def hit_all(self, buckets: list[tuple[str, int, int]]) -> str | None:
        """Atomically check several (bucket, limit, window_s) limits and record one event in
        each only if ALL pass. Returns None, or the name of the first bucket that is full
        (and then records nothing, so a refused request uses up no other limit)."""
        now = time.time()
        with self._locked() as d:
            rl = d.setdefault("rate", {})
            fresh = {}
            for bucket, limit, window_s in buckets:
                events = [t for t in rl.get(bucket, []) if now - t < window_s]
                if len(events) >= limit:
                    return bucket
                fresh[bucket] = events
            for bucket, events in fresh.items():
                events.append(now)
                rl[bucket] = events[-500:]
            for k in [k for k, v in rl.items() if not v or now - max(v) > 2 * 86400]:
                rl.pop(k, None)
            return None

    def retry_in(self, bucket: str, limit: int, window_s: int) -> int:
        """Seconds until `bucket` has room again (0 if it has room now). Read only."""
        now = time.time()
        with self._locked() as d:
            events = sorted(t for t in d.get("rate", {}).get(bucket, []) if now - t < window_s)
        if limit <= 0:
            return int(window_s)
        if len(events) < limit:
            return 0
        return max(1, int(window_s - (now - events[len(events) - limit]) + 0.999))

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
