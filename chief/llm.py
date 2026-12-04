"""LLM providers behind one small interface, so the same agent loop, caps and trace work
with MIT Parley (OpenAI-compatible; serves GPT, Claude and Gemini models), OpenAI, or a
user's own Anthropic (Claude) key.

Each provider keeps the conversation in its own native format:
    p = make_provider(cfg); p.start(system, user_text)
    turn = p.step(tools)          -> Turn(text, tool_calls, usage, stop)
    p.add_tool_results([(call_id, text, is_error), ...])
API keys live only in the provider object (in memory). They are never logged or traced.

The agent may set `p.deadline` (a time.monotonic() value): each model call's HTTP timeout
and retries are then cut to the time left, so one slow call cannot run far past the run's
time cap.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Optional

PARLEY_BASE_URL = "https://parley.api.mit.edu/v1"

# USD per million tokens: (input, cached input read, output). Unknown models are priced
# pessimistically so spend caps still bite.
PRICES = {
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
    "gpt-5.4-nano": (0.20, 0.02, 1.25),
    "gpt-5.4": (2.50, 0.25, 15.00),
    "claude-opus-5-5": (4.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.01, 0.50),
}
UNKNOWN_PRICE = (10.0, 1.0, 40.0)
CACHE_WRITE_MULT = 1.25  # Anthropic prompt-cache writes


def price_for(model: str) -> tuple[float, float, float]:
    m = (model or "").lower()
    for k, v in PRICES.items():
        if m == k or m.startswith(k + "-"):
            return v
    return UNKNOWN_PRICE


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict
    bad_json: bool = False


@dataclass
class Usage:
    input: int = 0          # uncached input tokens
    cached: int = 0         # cache-read input tokens
    cache_write: int = 0    # cache-write input tokens (Anthropic)
    output: int = 0
    cost_usd: float = 0.0


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    stop: str               # "tool_calls" | "end" | "max_tokens" | "refusal" | "pause"


@dataclass
class LLMConfig:
    provider: str           # "parley" | "openai" | "anthropic"
    api_key: str = field(repr=False)
    model: str = "gpt-5.4-mini"
    base_url: Optional[str] = None
    effort: str = "medium"  # Anthropic only
    max_output_tokens: int = 4000

    def __repr__(self) -> str:  # never show the key
        return f"LLMConfig(provider={self.provider!r}, model={self.model!r})"


class LLMError(Exception):
    """Safe-to-show error (no key, no request body)."""


CALL_GRACE_S = 15.0     # a model call may run this long past the run's deadline
MIN_CALL_TIMEOUT_S = 10.0
CONNECT_TIMEOUT_S = 10.0  # an unreachable provider fails fast (Nov 29: a hung connection used 225 s)


def _timeout(seconds: float) -> Any:
    """Read timeout `seconds`, but at most CONNECT_TIMEOUT_S to connect.

    Built with the HTTP library the SDKs actually use (openai and anthropic import httpx2).
    Dec 3: an httpx (0.x) Timeout passed to httpx2 2.17 raised TypeError when the client was
    made, so every AI call on the live app failed; a plain number always works."""
    for mod in ("httpx2", "httpx"):
        try:
            lib = __import__(mod)
            return lib.Timeout(float(seconds), connect=min(CONNECT_TIMEOUT_S, float(seconds)))
        except Exception:
            continue
    return float(seconds)


def _client_for_call(client: Any, deadline: Optional[float], default_timeout: float) -> Any:
    """The SDK client with this call's timeout and retries cut to the time left before
    `deadline` (plus a short grace). Without a deadline: the client as configured."""
    if deadline is None:
        return client
    try:
        remaining = float(deadline) - time.monotonic()
    except (TypeError, ValueError):
        return client
    timeout = max(MIN_CALL_TIMEOUT_S, min(default_timeout, remaining + CALL_GRACE_S))
    retries = 1 if remaining >= 2 * timeout else 0
    if timeout >= default_timeout and retries == 1:
        return client
    try:
        return client.with_options(timeout=_timeout(timeout), max_retries=retries)
    except Exception:  # an SDK without with_options: keep the configured client
        return client


def _cost(model: str, u: Usage) -> float:
    pin, pcache, pout = price_for(model)
    return (u.input * pin + u.cached * pcache + u.cache_write * pin * CACHE_WRITE_MULT + u.output * pout) / 1e6


# ---------------------------------------------------------------------------
# OpenAI-compatible (Parley, OpenAI)
# ---------------------------------------------------------------------------

class OpenAICompatProvider:
    TIMEOUT_S = 90.0

    def __init__(self, cfg: LLMConfig):
        from openai import OpenAI
        base = cfg.base_url or (PARLEY_BASE_URL if cfg.provider == "parley" else None)
        self.cfg = cfg
        self.client = OpenAI(api_key=cfg.api_key, base_url=base, timeout=_timeout(self.TIMEOUT_S), max_retries=1)
        self.messages: list[dict] = []
        self.deadline: Optional[float] = None

    def start(self, system: str, user: str) -> None:
        self.messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def step(self, tools: list[dict]) -> Turn:
        import openai
        spec = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                  "parameters": t["parameters"]}} for t in tools]
        try:
            client = _client_for_call(self.client, self.deadline, self.TIMEOUT_S)
            r = client.chat.completions.create(model=self.cfg.model, messages=self.messages, tools=spec,
                                               max_completion_tokens=self.cfg.max_output_tokens)
        except openai.AuthenticationError:
            raise LLMError("The API key was rejected (check it, or that it belongs to this provider).")
        except openai.RateLimitError:
            raise LLMError("The model provider is rate-limiting or out of credit. Try again later.")
        except openai.NotFoundError:
            raise LLMError(f"Model {self.cfg.model!r} is not available on this provider.")
        except openai.APIConnectionError:
            raise LLMError("Could not reach the model provider.")
        except openai.APIStatusError as e:
            raise LLMError(f"The model provider returned an error (HTTP {e.status_code}).")
        if not r.choices:
            raise LLMError("The model returned no answer.")
        ch = r.choices[0]
        msg = ch.message
        self.messages.append(msg.model_dump(exclude_none=True, exclude={"audio", "refusal", "annotations"}))
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
                bad = not isinstance(args, dict)
                args = args if isinstance(args, dict) else {}
            except json.JSONDecodeError:
                args, bad = {}, True
            calls.append(ToolCall(tc.id, tc.function.name, args, bad))
        u = Usage()
        if r.usage:
            details = getattr(r.usage, "prompt_tokens_details", None)
            cached = 0
            if details is not None:
                cached = (getattr(details, "cached_tokens", None) or getattr(details, "cache_read_input_tokens", None) or 0)
            u.cached = int(cached)
            u.input = max(0, int(r.usage.prompt_tokens or 0) - u.cached)
            u.output = int(r.usage.completion_tokens or 0)
        u.cost_usd = _cost(self.cfg.model, u)
        stop = {"tool_calls": "tool_calls", "length": "max_tokens", "content_filter": "refusal"}.get(ch.finish_reason or "", "end")
        if calls:
            stop = "tool_calls"
        return Turn(msg.content or "", calls, u, stop)

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        for call_id, text, is_error in results:
            self.messages.append({"role": "tool", "tool_call_id": call_id,
                                  "content": ("ERROR: " if is_error else "") + text})

    def nudge(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})


# ---------------------------------------------------------------------------
# Anthropic (a user's own Claude key)
# ---------------------------------------------------------------------------

class AnthropicProvider:
    TIMEOUT_S = 120.0

    def __init__(self, cfg: LLMConfig):
        import anthropic
        self.cfg = cfg
        self.client = anthropic.Anthropic(api_key=cfg.api_key, timeout=_timeout(self.TIMEOUT_S), max_retries=1)
        self.system = ""
        self.messages: list[dict] = []
        self.deadline: Optional[float] = None

    def start(self, system: str, user: str) -> None:
        self.system = system
        self.messages = [{"role": "user", "content": user}]

    def step(self, tools: list[dict]) -> Turn:
        import anthropic
        spec = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        try:
            client = _client_for_call(self.client, self.deadline, self.TIMEOUT_S)
            r = client.beta.messages.create(
                model=self.cfg.model,
                max_tokens=max(self.cfg.max_output_tokens, 8000),
                system=self.system,
                tools=spec,
                messages=self.messages,
                output_config={"effort": self.cfg.effort},
                cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError:
            raise LLMError("The Anthropic API key was rejected.")
        except anthropic.NotFoundError:
            raise LLMError(f"Model {self.cfg.model!r} is not available for this key.")
        except anthropic.RateLimitError:
            raise LLMError("Anthropic is rate-limiting this key or it is out of credit. Try again later.")
        except anthropic.BadRequestError as e:
            raise LLMError(f"Anthropic rejected the request (HTTP 400): {str(getattr(e, 'message', ''))[:160]}")
        except anthropic.APIConnectionError:
            raise LLMError("Could not reach Anthropic.")
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic returned an error (HTTP {e.status_code}).")
        # Pass the full content back unchanged (thinking blocks must be preserved).
        self.messages.append({"role": "assistant", "content": r.content})
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        calls = [ToolCall(b.id, b.name, b.input if isinstance(b.input, dict) else {}, not isinstance(b.input, dict))
                 for b in r.content if getattr(b, "type", "") == "tool_use"]
        u = Usage(input=int(r.usage.input_tokens or 0),
                  cached=int(getattr(r.usage, "cache_read_input_tokens", 0) or 0),
                  cache_write=int(getattr(r.usage, "cache_creation_input_tokens", 0) or 0),
                  output=int(r.usage.output_tokens or 0))
        u.cost_usd = _cost(self.cfg.model, u)
        stop = {"tool_use": "tool_calls", "end_turn": "end", "max_tokens": "max_tokens",
                "refusal": "refusal", "pause_turn": "pause"}.get(r.stop_reason or "", "end")
        return Turn(text, calls, u, stop)

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        # All results of one turn go back in ONE user message.
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": cid, "content": text, "is_error": bool(err)}
            for cid, text, err in results]})

    def nudge(self, text: str) -> None:
        last = self.messages[-1] if self.messages else None
        if last and last["role"] == "user" and isinstance(last["content"], list):
            last["content"].append({"type": "text", "text": text})
        else:
            self.messages.append({"role": "user", "content": text})


def make_provider(cfg: LLMConfig):
    if not cfg.api_key:
        raise LLMError("No API key.")
    if cfg.provider == "anthropic":
        return AnthropicProvider(cfg)
    if cfg.provider in ("parley", "openai"):
        return OpenAICompatProvider(cfg)
    raise LLMError(f"Unknown provider {cfg.provider!r}.")
