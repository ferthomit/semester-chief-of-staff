"""The student's own MIT Parley key (Dec 3): every AI feature runs on it.

Parley does not publish a way to read a key's remaining credit, so the app counts what it
spends itself with the key this month (kept with the remembered connection, encrypted) and
stops using the key at a limit: 90% of the monthly credit when the student allows it, else
$10. Spending elsewhere with the same key (Parley chat, Claude Code...) is not seen; Parley
itself refuses calls once the credit is gone.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Optional

MODEL = "gpt-5.4-mini"
MONTHLY_CREDIT = 30.0          # what MIT gives graduate students each month (IS&T, July 2026)
FULL_SHARE = 0.9               # box ticked: the app may use up to 90% of it
SAFE_LIMIT = 10.0              # box unticked: the app stops at $10 a month
KEY_MIN, KEY_MAX = 20, 300
_KEY_OK = re.compile(r"^[A-Za-z0-9._\-:+/=]+$")   # printable, no spaces: nothing else reaches a header


def limit(full: bool) -> float:
    return round(MONTHLY_CREDIT * FULL_SHARE, 2) if full else SAFE_LIMIT


def month(now: Optional[dt.datetime] = None) -> str:
    now = now or dt.datetime.now(dt.timezone.utc)
    return now.astimezone(dt.timezone.utc).strftime("%Y-%m")


def spent(state: Optional[dict], now: Optional[dt.datetime] = None) -> float:
    """Dollars the app spent with the key this month ({"m": "YYYY-MM", "u": usd}); 0 in a new month."""
    if not isinstance(state, dict) or state.get("m") != month(now):
        return 0.0
    try:
        return max(0.0, float(state.get("u") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def add(state: Optional[dict], usd: float, now: Optional[dt.datetime] = None) -> dict:
    try:
        usd = max(0.0, float(usd or 0.0))
    except (TypeError, ValueError):
        usd = 0.0
    return {"m": month(now), "u": round(spent(state, now) + usd, 6)}


def clean_key(raw: object) -> tuple[Optional[str], str]:
    """(key, "") or (None, why). Shape only: whether Parley accepts it is check_key's job."""
    key = str(raw or "").strip()
    if not key:
        return None, "Paste your Parley API key first."
    if len(key) < KEY_MIN or len(key) > KEY_MAX or not _KEY_OK.match(key):
        return None, "This doesn't look like a Parley API key (copy it again from parley.mit.edu → Parley API)."
    return key, ""


def check_key(key: str, timeout_s: float = 10.0) -> str:
    """"ok", "rejected" or "unknown" (Parley could not be reached). Lists the models: no credit used."""
    try:
        import openai
        from chief.llm import PARLEY_BASE_URL, _timeout
        client = openai.OpenAI(api_key=key, base_url=PARLEY_BASE_URL, timeout=_timeout(timeout_s), max_retries=0)
        client.models.list()
        return "ok"
    except Exception as e:                       # never shown: it may quote part of the key
        name = type(e).__name__
        return "rejected" if name in ("AuthenticationError", "PermissionDeniedError") else "unknown"
