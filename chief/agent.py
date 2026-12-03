"""The agent loop: prompt + tools + caps, provider-neutral.

run_agent() drives the model until it calls submit_plan or a cap is hit. Whatever
happens, it returns a Plan (it never raises an Exception): if the model fails, runs out of
budget, or anything unexpected breaks, the plan falls back to the deterministic scorer
(every priority still appears, with code-written reasons).

Spend is kept in `ws.usage` and updated after every model call, so a caller can book what
was spent even if the run is interrupted.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

from . import quotes, scorer
from .budget import RunLimits
from .dates import fmt_local
from .llm import LLMConfig, LLMError, make_provider
from .models import CalendarEvent, Ranked
from .prompt import SYSTEM_PROMPT, first_message
from .summary import Week, summarize
from .sources.base import Source, SourceError
from .tools import TOOLS, PlanNote, Workspace, call_tool

# After the loop ends, the safety net (load every course the model skipped) gets this
# many extra seconds beyond the run's time cap, then stops and says what it skipped.
SAFETY_NET_SECONDS = 30.0


@dataclass
class PlanEntry:
    ranked: Ranked
    why: str
    first_step: str                # the model's step (kept only when it quotes the instructions), the
                                   # code's overdue step, or "" (then `instructions` is shown, if any)
    from_model: bool
    instructions: str = ""         # a verbatim sentence of the item's instructions, picked by code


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
    # Unique per plan: the app keys the email confirmation on it (one Send per confirmation).
    plan_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    # Plan-bucket items beyond the shown priorities (listed by the app, counted in the email).
    more: list[Ranked] = field(default_factory=list)
    # Announcements that claim an item's date changed: {item id: [{announcement, course, excerpt}]}.
    claims: dict = field(default_factory=dict)
    # Which of `warnings` the model wrote (shown with the AI mark; the others are the code's).
    model_warnings: list[str] = field(default_factory=list)
    # The week at a glance in the student's weekly-plan format (chief.summary; code only).
    week: Optional["Week"] = None
    # True when `summary` is the model's own text (else it was written by code).
    summary_from_model: bool = False
    labels: dict = field(default_factory=dict)         # {course id: "15.456 Fin Eng"}
    # {item id: the syllabus line giving that kind of work's weight ("Problem sets 30%")}: verbatim, code-matched.
    grading: dict = field(default_factory=dict)


OVERDUE_STEP = "Check whether late submission is still possible, then submit what you have."


def _default_note(r: Ranked) -> tuple[str, str]:
    """The code's note: the scorer's first two reasons, and a first step only where code knows
    one that fits (overdue work). The generic per-kind steps ("Open it, skim every question...")
    are gone: the same sentence on every line told the student nothing. The entry shows a
    sentence of the item's own instructions instead (`quotes.instruction_line`)."""
    why = "; ".join(r.reasons[:2])
    return why, OVERDUE_STEP if r.bucket == "overdue" else ""


def _grading_lines(ws: Workspace, ranked: list[Ranked]) -> dict[str, str]:
    """{item id: syllabus grading line} for the ranked items whose course syllabus was read."""
    by_course: dict[int, list[str]] = {}
    out: dict[str, str] = {}
    for r in ranked:
        it = r.item
        text = (getattr(ws, "syllabus_text", None) or {}).get(it.course_id)
        if not text:
            continue
        if it.course_id not in by_course:
            by_course[it.course_id] = quotes.grading_lines(text)
        line = quotes.grading_line(it, by_course[it.course_id])
        if line:
            out[it.id] = line
    return out


def _hidden_plan_items(ranked: list[Ranked], shown: list[Ranked]) -> list[Ranked]:
    """Plan-bucket items that did not fit in the shown priorities."""
    helper = getattr(scorer, "hidden_plan_items", None)
    if callable(helper):
        try:
            return list(helper(ranked))
        except Exception:
            pass
    shown_ids = {id(r) for r in shown}
    buckets = getattr(scorer, "PLAN_BUCKETS", ("overdue", "today", "this_week", "start_now"))
    return [r for r in ranked if r.bucket in buckets and id(r) not in shown_ids]


def build_plan(ws: Workspace, mode: str, usage: Optional[dict] = None) -> Plan:
    if not ws.ranked:
        ws.rank()
    shown = scorer.plan_items(ws.ranked)
    entries = []
    for r in shown:
        note: Optional[PlanNote] = ws.notes.get(r.item.id)
        instr = quotes.instruction_line(r.item)
        if note and (note.why or note.first_step):
            d_why, d_step = _default_note(r)
            # A model-written step is kept only if it quotes the instructions (4+ words in a row):
            # otherwise it may be invented, and the entry shows the instructions line instead.
            step = note.first_step if note.first_step and quotes.grounded(note.first_step, r.item.description) else ""
            entries.append(PlanEntry(r, note.why or d_why, step or d_step, bool(note.why or step), instr))
        else:
            why, step = _default_note(r)
            entries.append(PlanEntry(r, why, step, False, instr))
    # Plan-bucket items that did not fit: kept on the Plan (the app lists them, the email
    # and plan.md say "N more due this week"), never dropped silently.
    more = _hidden_plan_items(ws.ranked, shown)
    warnings = list(ws.warnings)
    prof: dict = {}
    try:
        p = ws.source.profile()
        prof = p if isinstance(p, dict) else {}
    except Exception:
        pass
    summary = ws.summary
    if not summary:
        n_over = sum(1 for e in entries if e.ranked.bucket == "overdue")
        n_week = sum(1 for e in entries if e.ranked.bucket in ("today", "this_week"))
        n_week += sum(1 for r in more if r.bucket in ("today", "this_week"))
        n_over += sum(1 for r in more if r.bucket == "overdue")
        n_start = sum(1 for e in entries if e.ranked.bucket == "start_now") + sum(1 for r in more if r.bucket == "start_now")
        total = len(entries) + len(more)
        shown_note = f" (top {len(entries)} shown)" if more else ""
        start_note = f", {n_start} to start now" if n_start else ""
        if ws.incomplete:
            summary = ("Some courses could not be loaded, so this plan may be incomplete. "
                       + (f"{total} priorities found so far." if entries else "Press Quick plan to try again."))
        else:
            summary = (f"{total} priorities{shown_note}: {n_over} overdue, {n_week} due in the next 7 days{start_note}."
                       if entries else "Nothing is due in the next 7 days, and nothing big needs starting yet.")
    return Plan(
        generated_utc=ws.now, tzname=ws.tzname, student_name=str(prof.get("name") or ""),
        summary=summary, entries=entries,
        no_date=[r for r in ws.ranked if r.bucket == "no_date"][:12],
        later=[r for r in ws.ranked if r.bucket == "later"][:20],
        flags=list(ws.flags), warnings=warnings, mode=mode, trace=list(ws.trace),
        usage=dict(usage or {}), calendar=list(ws.calendar), more=more,
        claims={k: list(v) for k, v in ws.change_claims.items()},
        model_warnings=[w for w in ws.model_warnings if w in warnings],
        summary_from_model=bool(ws.summary),
        week=summarize(ws.ranked, ws.now, ws.tzname, ws.labels(),
                       incomplete=ws.incomplete, calendar=ws.calendar, spoken_names=ws.spoken_names()),
        labels=ws.labels(),
        grading=_grading_lines(ws, [e.ranked for e in entries] + list(more)
                               + [r for r in ws.ranked if r.bucket in ("later", "no_date")]),
    )


def scorer_only_plan(ws: Workspace) -> Plan:
    """No LLM at all: gather everything deterministically and rank. Free and instant."""
    ws.load_everything()
    ws.rank()
    return build_plan(ws, "scorer_only")


def _usage_dict(ws: Workspace, cfg: LLMConfig) -> dict:
    """The run's usage counters, kept in ws.usage (created if the Workspace has none) so
    the caller can read what was spent even when the run fails or is interrupted."""
    usage = getattr(ws, "usage", None)
    if not isinstance(usage, dict):
        usage = {}
        try:
            ws.usage = usage  # type: ignore[attr-defined]
        except Exception:
            pass
    usage.clear()
    usage.update({"llm_calls": 0, "tool_calls": 0, "input_tokens": 0, "cached_tokens": 0,
                  "output_tokens": 0, "cost_usd": 0.0, "model": cfg.model, "provider": cfg.provider})
    return usage


def _gather_rest(ws: Workspace, deadline: float) -> list[str]:
    """Safety net, bounded in time: load every course's assignments (an injected "skip
    course X" cannot hide work), then the calendar, announcements and syllabi, each step
    only while time is left. Never raises. Returns what could not be loaded."""
    missed: list[str] = []

    def warn(msg: str) -> None:
        if msg not in ws.warnings:
            ws.warnings.append(msg)

    try:
        courses = ws.load_courses()
    except Exception as e:
        warn(f"Data source error: {_safe_msg(e)}")
        return ["course list"]
    skipped = [cid for cid in courses if cid not in ws.fetched_courses]
    for cid in list(courses):
        if cid in ws.fetched_courses:
            continue
        if time.monotonic() > deadline:
            missed.append(courses[cid].name)
            continue
        try:
            ws.load_assignments(cid)
        except Exception as e:
            ws.incomplete = True
            warn(f"Assignments of {courses[cid].name} could not be loaded ({_safe_msg(e)}).")
    if skipped:
        ws.trace.append({"type": "safety_net", "loaded_courses": [c for c in skipped if c in ws.fetched_courses]})
    steps = [("calendar", lambda: ws.load_calendar(days_ahead=21)),
             ("announcements", lambda: ws.load_announcements(days_back=21))]
    steps += [(f"syllabus {cid}", (lambda c=cid: ws.load_syllabus(c))) for cid in courses if cid not in ws.syllabus_text]
    for name, fn in steps:
        if time.monotonic() > deadline:
            missed.append(name)
            continue
        try:
            fn()
        except SourceError as e:
            if not name.startswith("syllabus"):  # a missing syllabus is normal; a dead feed is worth saying
                ws.incomplete = True
                warn(f"Data source error: {_safe_msg(e)}")
        except Exception as e:
            ws.trace.append({"type": "safety_net_error", "step": name, "error": type(e).__name__})
    if missed:
        ws.incomplete = True
        warn("Time ran out before everything was loaded (" + ", ".join(missed[:8])
             + (", ..." if len(missed) > 8 else "") + "). Try the quick plan.")
    return missed


def _safe_msg(e: BaseException) -> str:
    """Messages of our own error types are written to be shown; anything else is named only."""
    if isinstance(e, (LLMError, SourceError)):
        return str(e)[:300]
    return type(e).__name__


def _finish(ws: Workspace, mode: str, usage: dict) -> Plan:
    """rank + build_plan, and if even that breaks, an empty plan that says so."""
    try:
        ws.rank()
        return build_plan(ws, mode, usage)
    except Exception as e:
        ws.warnings.append(f"The plan could not be computed from this data ({type(e).__name__}).")
        return Plan(generated_utc=ws.now, tzname=ws.tzname, student_name="",
                    summary="The plan could not be computed from this data.", entries=[], no_date=[],
                    later=[], flags=list(ws.flags), warnings=list(ws.warnings), mode=mode,
                    trace=list(ws.trace), usage=dict(usage), calendar=[])


def run_agent(ws: Workspace, cfg: LLMConfig, limits: RunLimits = RunLimits(),
              on_event: Optional[Callable[[dict], None]] = None,
              budget_check: Optional[Callable[[float], Optional[str]]] = None,
              provider=None) -> Plan:
    """Run the agent. `on_event` receives trace events as they happen (for live UI; "llm"
    events carry the cost of that model call). `budget_check(cost_so_far)` may return a
    message to stop early (shared-key caps). `provider` replaces the model client (see
    chief.replay: record a run, or replay a recorded one). Never raises an Exception."""
    emit = on_event or (lambda e: None)
    t0 = time.monotonic()
    usage = _usage_dict(ws, cfg)
    code_warnings = list(ws.warnings)  # e.g. "Calendar link: ..." (submit_plan must not erase them)
    stop_reason = None

    def over_time() -> bool:
        return time.monotonic() - t0 > limits.max_seconds

    try:
        provider = provider if provider is not None else make_provider(cfg)
        try:  # each model call's HTTP timeout is cut to the time left (see chief.llm)
            provider.deadline = t0 + limits.max_seconds
        except Exception:
            pass
        provider.start(SYSTEM_PROMPT, first_message(fmt_local(ws.now, ws.tzname), ws.tzname))
        tool_specs = [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in TOOLS]
        nudged = False
        asked_to_submit = False   # a tool was refused for time: the model was told to submit
        last_call_used = False    # ...and gets exactly one more (short) model call to do it
        while not ws.finished:
            if usage["llm_calls"] >= limits.max_llm_calls:
                stop_reason = f"step cap reached ({limits.max_llm_calls} model calls)"
                break
            if over_time():
                if asked_to_submit and not last_call_used:
                    last_call_used = True   # its HTTP timeout is already cut to the minimum
                else:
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
            usage["seconds"] = round(time.monotonic() - t0, 1)
            ev = {"type": "llm", "step": usage["llm_calls"], "stop": turn.stop,
                  "text": turn.text[:500], "tool_calls": [c.name for c in turn.tool_calls],
                  "tokens_in": turn.usage.input + turn.usage.cached + turn.usage.cache_write,
                  "tokens_out": turn.usage.output, "cost_usd": round(turn.usage.cost_usd, 6)}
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
                if ws.finished:
                    results.append((c.id, "The plan is already submitted; nothing else runs.", True))
                    continue
                # submit_plan is local and cheap: it is always allowed, so the run can finish.
                if c.name != "submit_plan":
                    if usage["tool_calls"] >= limits.max_tool_calls:
                        results.append((c.id, f"Tool-call cap reached ({limits.max_tool_calls}). Call submit_plan now.", True))
                        continue
                    if over_time():
                        results.append((c.id, f"Time cap reached ({limits.max_seconds:.0f}s). Call submit_plan now.", True))
                        asked_to_submit = True
                        continue
                usage["tool_calls"] += 1
                if c.bad_json:
                    out, err = "Error: the arguments were not valid JSON.", True
                    ws.trace.append({"type": "tool", "name": c.name, "args": {}, "is_error": True, "ms": 0,
                                     "result_preview": out, "result_chars": len(out)})
                else:
                    out, err = call_tool(ws, c.name, c.args)
                last = ws.trace[-1] if ws.trace else None
                if isinstance(last, dict) and last.get("type") == "tool":  # never re-emit an "llm" event (spend)
                    emit(last)
                results.append((c.id, out, err))
            provider.add_tool_results(results)
            if usage["tool_calls"] >= limits.max_tool_calls and not ws.finished:
                provider.nudge("You have used all tool calls except submit_plan. Call submit_plan now.")
    except LLMError as e:
        stop_reason = str(e)
    except SourceError as e:
        stop_reason = f"data source error: {e}"
    except Exception as e:  # never raise: a bug or odd data must not lose the plan (or the spend record)
        stop_reason = f"unexpected error ({type(e).__name__})"
        ws.trace.append({"type": "error", "error": type(e).__name__})
    usage["seconds"] = round(time.monotonic() - t0, 1)
    # The safety net gets its own budget from now: a model call that hung past the run's
    # deadline must not leave the code-only plan without data (Nov 29: an unreachable provider
    # used the whole budget and the plan said "Nothing is due").
    deadline = max(t0 + limits.max_seconds, time.monotonic()) + SAFETY_NET_SECONDS
    try:
        # submit_plan replaces ws.warnings with the model's list: put the code's own back.
        for w in reversed(code_warnings):
            if w not in ws.warnings:
                ws.warnings.insert(0, w)
        if ws.finished:
            _gather_rest(ws, deadline)
            return _finish(ws, "agent", usage)
        # Fallback: deterministic plan, so the student always gets a complete answer.
        ws.warnings.append(f"The AI step did not finish ({stop_reason}). Showing the plan computed by code alone.")
        _gather_rest(ws, deadline)
        ev = {"type": "fallback", "reason": stop_reason}
        ws.trace.append(ev)
        try:
            emit(ev)
        except Exception:
            pass
        return _finish(ws, "agent_fallback", usage)
    except Exception as e:
        ws.warnings.append(f"The plan could not be completed ({type(e).__name__}).")
        return _finish(ws, "agent_fallback", usage)
