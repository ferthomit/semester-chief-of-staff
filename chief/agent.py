"""The agent loop: prompt + tools + caps, provider-neutral.

run_agent() drives the model until it calls submit_plan or a cap is hit. Whatever
happens, it returns a Plan: if the model fails or runs out of budget, the plan falls back
to the deterministic scorer (every priority still appears, with code-written reasons).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

from . import scorer
from .budget import RunLimits
from .dates import fmt_local
from .llm import LLMConfig, LLMError, make_provider
from .models import CalendarEvent, Ranked
from .prompt import SYSTEM_PROMPT, first_message
from .sources.base import Source, SourceError
from .tools import TOOLS, PlanNote, Workspace, call_tool


@dataclass
class PlanEntry:
    ranked: Ranked
    why: str
    first_step: str
    from_model: bool


@dataclass
class Plan:
    generated_utc: datetime
    tzname: str
    student_name: str
    summary: str
    entries: list[PlanEntry]
    no_date: list[Ranked]
    later: list[Ranked]
    flags: list[dict]
    warnings: list[str]
    mode: str                      # "agent" | "scorer_only" | "agent_fallback"
    trace: list[dict] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    calendar: list[CalendarEvent] = field(default_factory=list)


def _default_note(r: Ranked) -> tuple[str, str]:
    it = r.item
    why = "; ".join(r.reasons[:2])
    step = {
        "exam": "List the topics covered and do one practice problem per topic.",
        "project": "Open the brief, list the deliverables, and agree who does what with your team.",
        "assignment": "Open it, skim every question, and do the first one now.",
        "quiz": "Review the slides for the topics it covers.",
        "case_prep": "Read the case questions first, then skim the case for the numbers you need.",
        "reading": "Skim the headings and the conclusion first.",
        "event": "Put it in your calendar.",
    }.get(it.kind, "Open it and decide the first concrete step.")
    if r.bucket == "overdue":
        step = "Check whether late submission is still possible, then submit what you have."
    return why, step


def build_plan(ws: Workspace, mode: str, usage: Optional[dict] = None) -> Plan:
    if not ws.ranked:
        ws.rank()
    entries = []
    for r in scorer.plan_items(ws.ranked):
        note: Optional[PlanNote] = ws.notes.get(r.item.id)
        if note and (note.why or note.first_step):
            d_why, d_step = _default_note(r)
            entries.append(PlanEntry(r, note.why or d_why, note.first_step or d_step, True))
        else:
            why, step = _default_note(r)
            entries.append(PlanEntry(r, why, step, False))
    prof = {}
    try:
        prof = ws.source.profile()
    except SourceError:
        pass
    summary = ws.summary
    if not summary:
        n_over = sum(1 for e in entries if e.ranked.bucket == "overdue")
        n_week = sum(1 for e in entries if e.ranked.bucket in ("today", "this_week"))
        summary = (f"{len(entries)} priorities: {n_over} overdue, {n_week} due in the next 7 days."
                   if entries else "Nothing is due in the next 7 days, and nothing big needs starting yet.")
    return Plan(
        generated_utc=ws.now, tzname=ws.tzname, student_name=str(prof.get("name") or ""),
        summary=summary, entries=entries,
        no_date=[r for r in ws.ranked if r.bucket == "no_date"][:12],
        later=[r for r in ws.ranked if r.bucket == "later"][:8],
        flags=list(ws.flags), warnings=list(ws.warnings), mode=mode, trace=list(ws.trace),
        usage=usage or {}, calendar=list(ws.calendar),
    )


def scorer_only_plan(ws: Workspace) -> Plan:
    """No LLM at all: gather everything deterministically and rank. Free and instant."""
    ws.load_everything()
    ws.rank()
    return build_plan(ws, "scorer_only")


def run_agent(ws: Workspace, cfg: LLMConfig, limits: RunLimits = RunLimits(),
              on_event: Optional[Callable[[dict], None]] = None,
              budget_check: Optional[Callable[[float], Optional[str]]] = None) -> Plan:
    """Run the agent. `on_event` receives trace events as they happen (for live UI).
    `budget_check(cost_so_far)` may return a message to stop early (shared-key caps)."""
    emit = on_event or (lambda e: None)
    t0 = time.monotonic()
    usage = {"llm_calls": 0, "tool_calls": 0, "input_tokens": 0, "cached_tokens": 0,
             "output_tokens": 0, "cost_usd": 0.0, "model": cfg.model, "provider": cfg.provider}
    stop_reason = None
    try:
        provider = make_provider(cfg)
        provider.start(SYSTEM_PROMPT, first_message(fmt_local(ws.now, ws.tzname), ws.tzname))
        tool_specs = [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in TOOLS]
        nudged = False
        while not ws.finished:
            if usage["llm_calls"] >= limits.max_llm_calls:
                stop_reason = f"step cap reached ({limits.max_llm_calls} model calls)"
                break
            if time.monotonic() - t0 > limits.max_seconds:
                stop_reason = f"time cap reached ({limits.max_seconds:.0f}s)"
                break
            if usage["cost_usd"] >= limits.max_cost_usd:
                stop_reason = f"cost cap reached (${limits.max_cost_usd:.2f} per run)"
                break
            if budget_check:
                msg = budget_check(usage["cost_usd"])
                if msg:
                    stop_reason = msg
                    break
            turn = provider.step(tool_specs)
            usage["llm_calls"] += 1
            usage["input_tokens"] += turn.usage.input + turn.usage.cache_write
            usage["cached_tokens"] += turn.usage.cached
            usage["output_tokens"] += turn.usage.output
            usage["cost_usd"] = round(usage["cost_usd"] + turn.usage.cost_usd, 6)
            ev = {"type": "llm", "step": usage["llm_calls"], "stop": turn.stop,
                  "text": turn.text[:500], "tool_calls": [c.name for c in turn.tool_calls],
                  "tokens_in": turn.usage.input + turn.usage.cached + turn.usage.cache_write,
                  "tokens_out": turn.usage.output, "cost_usd": round(turn.usage.cost_usd, 5)}
            ws.trace.append(ev)
            emit(ev)
            if turn.stop == "refusal":
                stop_reason = "the model declined to continue"
                break
            if turn.stop == "pause":
                continue
            if not turn.tool_calls:
                if not nudged:
                    provider.nudge("Continue with the tools. When done, call submit_plan (it is required to finish).")
                    nudged = True
                    continue
                stop_reason = "the model stopped without calling submit_plan"
                break
            results = []
            for c in turn.tool_calls:
                if usage["tool_calls"] >= limits.max_tool_calls:
                    results.append((c.id, f"Tool-call cap reached ({limits.max_tool_calls}). Call submit_plan now.", True))
                    continue
                usage["tool_calls"] += 1
                if c.bad_json:
                    out, err = "Error: the arguments were not valid JSON.", True
                    ws.trace.append({"type": "tool", "name": c.name, "args": {}, "is_error": True, "ms": 0,
                                     "result_preview": out, "result_chars": len(out)})
                else:
                    out, err = call_tool(ws, c.name, c.args)
                emit(ws.trace[-1])
                results.append((c.id, out, err))
            provider.add_tool_results(results)
            if usage["tool_calls"] >= limits.max_tool_calls and not ws.finished:
                provider.nudge("You have used all tool calls except submit_plan. Call submit_plan now.")
    except LLMError as e:
        stop_reason = str(e)
    except SourceError as e:
        stop_reason = f"data source error: {e}"
    usage["seconds"] = round(time.monotonic() - t0, 1)
    if ws.finished:
        # Safety net: whatever the model chose to look at, every course's Canvas
        # assignments are in the ranking (an injected "skip course X" cannot hide work).
        skipped = [c for c in ws.load_courses() if c not in ws.fetched_courses]
        try:
            ws.load_everything()
        except SourceError as e:
            ws.warnings.append(f"Data source error: {e}")
        if skipped:
            ws.trace.append({"type": "safety_net", "loaded_courses": skipped})
        ws.rank()
        return build_plan(ws, "agent", usage)
    # Fallback: deterministic plan, so the student always gets a complete answer.
    ws.warnings.append(f"The AI step did not finish ({stop_reason}). Showing the plan computed by code alone.")
    try:
        ws.load_everything()
    except SourceError as e:
        ws.warnings.append(f"Data source error: {e}")
    ws.rank()
    ev = {"type": "fallback", "reason": stop_reason}
    ws.trace.append(ev)
    emit(ev)
    return build_plan(ws, "agent_fallback", usage)
