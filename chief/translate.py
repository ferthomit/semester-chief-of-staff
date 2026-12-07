"""Translate text to English, so chief.guard's injection and action-claim checks are not
limited to the handful of languages whose wording happened to get hardcoded into a regex
(Dec 4 red team, item 2: "don't just do French and English; make it work for any language,
and don't hardcode the words - hook up a translator").

Not wired into the app yet: guard.set_translator() is called only by tests, so guard uses its
hardcoded rules only. If enabled, pass the student's own Parley config (llm_config()) behind the
per-run and per-visitor caps; the team key is owner-only since Dec 4.
No new dependency, no new secret: translate() reuses chief.llm. It is a
plain function, not a tool the model calls: the caller decides when translation is worth the
cost (see chief.guard.set_translator for how chief.guard uses it), and this module never
touches session state, budgets or the model's own tool loop.
"""
from __future__ import annotations

from typing import Optional

from .llm import LLMConfig, LLMError, make_provider

_SYSTEM = ("Translate the user's message to English. Reply with ONLY the translation: no "
           "quotes, no notes, no explanation, no extra text. If it is already English, reply "
           "with it unchanged.")
MAX_CHARS = 4000  # a translation call is for a scan, not a transcript: bound the cost


def translate(text: str, cfg: Optional[LLMConfig]) -> Optional[str]:
    """The English translation of `text`, or None if there is nothing to translate (empty
    text, cfg=None: no provider configured) or the call failed for any reason (bad key, rate
    limit, network, an odd provider response). Never raises: a caller can always fall back to
    treating `text` as already in whatever language its own rules understand."""
    text = (text or "").strip()
    if not text or cfg is None:
        return None
    try:
        provider = make_provider(cfg)
        provider.start(_SYSTEM, text[:MAX_CHARS])
        turn = provider.step([])
        out = (turn.text or "").strip()
        return out or None
    except LLMError:
        return None
    except Exception:
        return None
