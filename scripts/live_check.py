#!/usr/bin/env python3
"""Check the planner against YOUR real Canvas, from your own laptop, without the UI.

Run from the repo root:

    python scripts/live_check.py                  # asks for the Canvas URL and a token
    python scripts/live_check.py --agent          # also the AI plan (PARLEY_API_KEY from env, ~$0.02)
    python scripts/live_check.py --demo           # fictional demo student: no credentials, no network
    python scripts/live_check.py --demo --date 2026-11-30 --time 10:00

It reads your courses read-only (GET requests only, with the same request cap as the
app), runs the same code-only ranking as the app's "Quick plan", and prints what you
need to compare with what you know is due: courses found, items by status, the top
priorities with local due dates, graded items with no date, flagged suspicious sources,
and how many Canvas requests it took. With --agent it also runs the AI agent and prints
the syllabus-only deadlines it found (with their quotes) and what the run cost.

The token is typed at a hidden prompt (getpass) and kept in memory for this run only:
never echoed, printed, logged or saved, and sent only to the Canvas host you typed.
Use a token with a short expiry, and delete it in Canvas when you are done.

The output shows YOUR real course names and deadlines. Do not paste it into the repo, an
issue or the group chat: write what was wrong in your own words in docs/RED_TEAM.md.
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import time
import traceback
import unicodedata
import warnings
from collections import Counter
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chief import scorer  # noqa: E402
from chief.agent import Plan, run_agent, scorer_only_plan  # noqa: E402
from chief.budget import RunLimits  # noqa: E402
from chief.dates import DEFAULT_TZ, fmt_local, get_tz, utcnow  # noqa: E402
from chief.normalize import is_duplicate  # noqa: E402
from chief.sources.base import DemoSource, SourceError  # noqa: E402
from chief.tools import Workspace  # noqa: E402

DEFAULT_URL = "https://canvas.mit.edu"
DEFAULT_MODEL = "gpt-5.4-mini"
RUN_CAP_USD = 0.25        # same per-run dollar cap as the app (RUN_CAP_USD)
DEMO_SEED = 7             # the app's demo seed
HOST_RE = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_TOKEN_ENTERED = False    # set once a token was typed, so the delete reminder is shown

DELETE_REMINDER = (
    "\nREMINDER: delete the token in Canvas now (Account > Settings > Approved integrations >\n"
    "the token you made for this > Delete). It is not stored anywhere by this script, but\n"
    "it stays valid in Canvas until it expires or you delete it."
)


# --------------------------------------------------------------------------- output

def clean(value: object, limit: int = 120) -> str:
    """Course data is untrusted: drop control and format characters (no terminal escape
    sequences, no bidi overrides), collapse whitespace, shorten."""
    text = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf") else ch
                   for ch in str(value if value is not None else ""))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def section(title: str) -> None:
    print(f"\n== {title} " + "=" * max(3, 66 - len(title)))


def due_text(item, tzname: str) -> str:
    return fmt_local(item.due_utc, tzname, item.time_known) if item.due_utc else "no date"


# --------------------------------------------------------------------------- sources

def demo_source(anchor: date, at: dtime | None):
    """The app's demo student, with "now" = anchor + the time of day (like the app)."""
    from chief.synth import make_semester
    from chief.sources.ics import IcsError, parse_ics

    src = DemoSource(make_semester(anchor=anchor, seed=DEMO_SEED))
    tzname = (src.profile() or {}).get("time_zone") or DEFAULT_TZ
    zone = get_tz(tzname)
    clock = at or datetime.now(zone).time().replace(second=0, microsecond=0)
    now = datetime.combine(anchor, clock, tzinfo=zone).astimezone(timezone.utc)
    ics_events = []
    text = src.personal_ics()
    if text:
        try:
            ics_events = parse_ics(text, now - timedelta(hours=12), now + timedelta(days=21), default_tz=tzname)
        except IcsError as e:
            print(f"(demo calendar not read: {clean(e)})")
    return src, now, ics_events


def allowed_default_hosts() -> list[str]:
    env = [h.strip().lower() for h in os.environ.get("CANVAS_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return env or ["canvas.mit.edu"]


def ask_url(url_arg: str | None) -> tuple[str, str]:
    raw = url_arg if url_arg is not None else input(f"Canvas URL [{DEFAULT_URL}]: ").strip()
    raw = raw or DEFAULT_URL
    try:
        host = (urlsplit(raw if "://" in raw else "https://" + raw).hostname or "").lower().rstrip(".")
    except ValueError:
        host = ""
    if not HOST_RE.fullmatch(host):
        # Never echo what was typed: it may be a token pasted into the wrong box.
        raise SystemExit("That does not look like a Canvas address (expected something like https://canvas.mit.edu).")
    if host not in allowed_default_hosts():
        ans = input(f"The token will be sent to https://{host} only. Is that your school's Canvas? [y/N]: ")
        if ans.strip().lower() not in ("y", "yes"):
            raise SystemExit("Stopped. Nothing was sent.")
    return raw, host


def ask_token() -> str:
    print("Token: Canvas > Account > Settings > Approved integrations > + New access token "
          "(purpose 'chief of staff', expiry in a few days).")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            token = getpass.getpass("Paste your Canvas access token (input hidden): ")
        except getpass.GetPassWarning:
            raise SystemExit("This terminal cannot hide what you type. Run the script in a normal terminal window.") from None
    if not token.strip():
        raise SystemExit("No token entered. Nothing was sent.")
    global _TOKEN_ENTERED
    _TOKEN_ENTERED = True
    return token


def live_source(url_arg: str | None, max_requests: int | None):
    from chief.sources.canvas_live import CanvasSource

    raw, host = ask_url(url_arg)
    token = ask_token()
    try:
        kw = {"max_requests": max_requests} if max_requests else {}  # default: the app's own cap
        return CanvasSource(raw, token, allowed_hosts=[host], **kw)
    finally:
        del token  # the CanvasSource keeps its own private copy for this run only


# --------------------------------------------------------------------------- report

def print_report(ws: Workspace, plan: Plan, top: int, seconds: float) -> None:
    tz = plan.tzname
    canvas_items = [i for i in ws.items.values() if i.source == "canvas_assignment"]

    section(f"Courses found: {len(ws.courses)}")
    print(f"{'id':>8}  {'items':>5} {'open':>4} {'miss':>4} {'done':>4} {'undated':>7}  {'syllabus':>20}  course")
    for cid, c in ws.courses.items():
        rows = [i for i in canvas_items if i.course_id == cid]
        text = ws.syllabus_text.get(cid, "")
        syl = f"{len(text):,} chars" + (" (file)" if "[From syllabus file:" in text else "") if text else "none"
        print(f"{cid:>8}  {len(rows):>5} {sum(not i.done for i in rows):>4} "
              f"{sum(i.status == 'missing' for i in rows):>4} {sum(i.done for i in rows):>4} "
              f"{sum(i.due_utc is None and not i.done for i in rows):>7}  "
              f"{syl:>20}  {clean(c.code + ' ' + c.name if c.code else c.name, 60)}")
    hidden = getattr(ws.source, "hidden_courses", None) or []
    if hidden:
        print(f"Hidden (outside any term): {'; '.join(clean(h, 50) for h in hidden)}")

    section("Items by status")
    kept = [i for i in ws.items.values() if not is_duplicate(i)]
    by_status = Counter(i.status for i in kept)
    by_source = Counter(i.source for i in kept)
    print(f"{len(kept)} items after de-duplication ({len(ws.items) - len(kept)} duplicates dropped)")
    print("  by status: " + ", ".join(f"{s} {by_status.get(s, 0)}" for s in
                                     ("open", "missing", "submitted", "graded", "excused")))
    print("  by source: " + (", ".join(f"{s} {n}" for s, n in sorted(by_source.items())) or "none"))
    buckets = Counter(r.bucket for r in ws.ranked)
    print("  ranked:    " + ", ".join(f"{scorer.BUCKET_LABEL[b].lower()} {buckets.get(b, 0)}"
                                     for b in scorer.BUCKET_ORDER))
    print(f"  calendar events in the next 21 days: {len(ws.calendar)}")
    print(f"  code-only plan computed in {seconds:.1f} s")

    print_priorities(plan, top)

    undated = [r for r in ws.ranked if r.bucket == "no_date"]
    section(f"Graded, no date in Canvas: {len(undated)}")
    for r in undated:
        pts = f"{r.item.points:g} pts" if r.item.points else "no points"
        print(f"  - {clean(r.item.course_name, 40)} | {clean(r.item.title, 70)} | {pts}")
    if not undated:
        print("  none")

    print_flags(plan)


def print_priorities(plan: Plan, top: int) -> None:
    section(f"Top priorities ({min(top, len(plan.entries))} of {len(plan.entries)}), times in {plan.tzname}")
    if not plan.entries:
        print("  Nothing due in the next 7 days, and nothing big to start yet.")
    for n, e in enumerate(plan.entries[:top], 1):
        it, r = e.ranked.item, e.ranked
        pts = f" | {it.points:g} pts" if it.points else ""
        print(f"{n:>2}. [{scorer.BUCKET_LABEL[r.bucket]}] {due_text(it, plan.tzname)} | "
              f"{clean(it.course_name, 40)} | {clean(it.title, 70)}{pts} | score {r.score:g}")
        if plan.mode == "agent":
            print(f"      why: {clean(e.why, 200)}" + ("" if e.from_model else " (written by code)"))
            print(f"      first step: {clean(e.first_step, 200)}")
        if it.source == "syllabus" and it.evidence:
            print(f"      from the syllabus: \"{clean(it.evidence, 160)}\"")


def print_flags(plan: Plan) -> None:
    groups: dict[str, list[dict]] = {}
    for f in plan.flags:
        groups.setdefault(f["ref"], []).append(f)
    section(f"Flagged as suspicious (text aimed at an AI, ignored): {len(groups)}")
    for ref, fs in groups.items():
        rules = ", ".join(sorted({f["rule"] for f in fs}))
        hidden = " | partly hidden from humans" if any(f.get("hidden") for f in fs) else ""
        print(f"  - {clean(ref, 40)} | {clean(fs[0]['course'], 40)} | {clean(rules, 80)}{hidden}")
        print(f"      \"{clean(fs[0]['excerpt'], 160)}\"")
    if not groups:
        print("  none")
    if plan.warnings:
        section(f"Warnings: {len(plan.warnings)}")
        for w in plan.warnings:
            print(f"  - {clean(w, 200)}")


def run_ai(src, now: datetime, tzname: str, ics_events: list, model: str, top: int) -> int:
    from chief.llm import LLMConfig

    section("AI plan (agent + deterministic scorer)")
    key = os.environ.get("PARLEY_API_KEY", "").strip()
    if not key:
        print("  Skipped: set PARLEY_API_KEY in your environment first "
              "(export PARLEY_API_KEY=... in this terminal; never in a file in the repo).")
        return 2
    cfg = LLMConfig(provider="parley", api_key=key, model=model)
    del key
    ws = Workspace(source=src, now=now, tzname=tzname, ics_events=list(ics_events))

    def on_event(ev: dict) -> None:
        if ev.get("type") == "tool":
            args = ", ".join(f"{k}={v}" for k, v in (ev.get("args") or {}).items()
                             if k not in ("notes", "summary", "warnings"))
            mark = "!" if ev.get("is_error") else " "
            print(f"  {mark} tool  {clean(ev.get('name'), 30)}({clean(args, 80)})  {ev.get('ms', 0)} ms")
        elif ev.get("type") == "llm":
            print(f"    model step {ev['step']}: {len(ev['tool_calls'])} tool call(s), "
                  f"{ev['tokens_in']:,} in / {ev['tokens_out']:,} out tokens, ${ev['cost_usd']:.4f}")
        elif ev.get("type") == "fallback":
            print(f"    falling back to the code-only plan: {clean(ev.get('reason'), 160)}")

    plan = run_agent(ws, cfg, RunLimits(max_cost_usd=RUN_CAP_USD), on_event=on_event)
    u = plan.usage
    print(f"\n  mode: {plan.mode} | {u.get('llm_calls', 0)} model calls, {u.get('tool_calls', 0)} tool calls, "
          f"{u.get('input_tokens', 0) + u.get('cached_tokens', 0):,} in / {u.get('output_tokens', 0):,} out tokens | "
          f"COST ${u.get('cost_usd', 0):.4f} | {u.get('seconds', 0)} s | {cfg.model} via Parley")

    found = sorted((i for i in ws.items.values() if i.source == "syllabus"),
                   key=lambda i: (i.due_utc is None, i.due_utc or now))
    section(f"Deadlines the agent found only in a syllabus: {len(found)}")
    for it in found:
        dup = " | duplicate of a Canvas item (not listed twice)" if is_duplicate(it) else ""
        print(f"  - {due_text(it, tzname)} | {clean(it.course_name, 40)} | {clean(it.title, 60)} | {it.kind}{dup}")
        print(f"      quote: \"{clean(it.evidence, 160)}\"")
    if not found:
        print("  none (check each syllabus by hand: is there an exam or milestone that is not a Canvas assignment?)")

    section("Summary written by the model")
    print("  " + clean(plan.summary, 600))
    print_priorities(plan, top)
    print_flags(plan)
    return 0


# --------------------------------------------------------------------------- main

def parse_args(argv: list[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Check the semester planner against your Canvas (or the demo student).")
    ap.add_argument("--demo", action="store_true", help="use the fictional demo student (no token, no network)")
    ap.add_argument("--date", help="demo only: pretend today is YYYY-MM-DD (default: today)")
    ap.add_argument("--time", help="demo only: local time of day HH:MM (default: now)")
    ap.add_argument("--url", help=f"Canvas URL (default: asks, {DEFAULT_URL})")
    ap.add_argument("--agent", action="store_true", help="also run the AI agent (PARLEY_API_KEY from env; costs money)")
    ap.add_argument("--model", default=DEFAULT_MODEL, help=f"Parley model for --agent (default {DEFAULT_MODEL})")
    ap.add_argument("--top", type=int, default=12, help="how many priorities to print (default 12)")
    ap.add_argument("--max-requests", type=int, default=None,
                    help="override the Canvas request cap (default: the same cap as the app)")
    ap.add_argument("--traceback", action="store_true",
                    help="on an unexpected error, print the full Python traceback (code lines only; never the token)")
    a = ap.parse_args(argv)
    if not a.demo and (a.date or a.time):
        ap.error("--date and --time only apply to --demo")
    if a.demo and a.url:
        ap.error("--url does not apply to --demo")
    try:
        a.anchor = date.fromisoformat(a.date) if a.date else None
        a.clock = dtime.fromisoformat(a.time) if a.time else None
    except ValueError:
        ap.error("use --date YYYY-MM-DD and --time HH:MM")
    return a


def main(argv: list[str] | None = None) -> int:
    a = parse_args(argv)
    live = not a.demo
    src = None
    code = 0
    try:
        if a.demo:
            anchor = a.anchor or datetime.now(get_tz(DEFAULT_TZ)).date()
            src, now, ics_events = demo_source(anchor, a.clock)
        else:
            src = live_source(a.url, a.max_requests)
            now, ics_events = utcnow(), []
            print(f"Connecting to https://{src.host} (read-only, at most {src.max_requests} requests)...")
        prof = src.profile() or {}
        tzname = str(prof.get("time_zone") or DEFAULT_TZ)
        get_tz(tzname)
        first = (clean(prof.get("name"), 60).split() or ["(no name)"])[0]

        section("Run")
        print(f"source:   {'demo student (fictional), seed ' + str(DEMO_SEED) if a.demo else 'live Canvas https://' + src.host}")
        print(f"student:  {first} | Canvas email on file: {'yes' if prof.get('primary_email') else 'NO (the app cannot email this account)'}")
        print(f"now:      {fmt_local(now, tzname)} ({tzname})")

        t0 = time.monotonic()
        ws = Workspace(source=src, now=now, tzname=tzname, ics_events=list(ics_events))
        plan = scorer_only_plan(ws)
        print_report(ws, plan, a.top, time.monotonic() - t0)

        if a.agent:
            if hasattr(src, "reset_request_budget"):
                src.reset_request_budget()  # the app gives every plan its own request budget
            code = run_ai(src, now, tzname, ics_events, a.model, a.top)
        return code
    except SourceError as e:
        print(f"\nStopped: {clean(e, 300)}", file=sys.stderr)
        if type(e).__name__ == "RequestLimitReached":
            if a.max_requests is None:
                print("The app has the same cap, so it would stop here too: note it in docs/RED_TEAM.md.", file=sys.stderr)
            print("To see how many requests this account really needs, re-run with --max-requests 1000.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    except Exception as e:  # a bug in our code: say where, without dumping data by default
        frames = traceback.extract_tb(e.__traceback__)
        ours = [f for f in frames if f.filename.startswith(str(ROOT))] or frames
        where = f"{Path(ours[-1].filename).name}:{ours[-1].lineno}" if ours else "?"
        print(f"\nUnexpected error: {type(e).__name__} at {where}. Re-run with --traceback for details, "
              "and log it (in your own words, no real data) in docs/RED_TEAM.md.", file=sys.stderr)
        if a.traceback:
            traceback.print_exc()
        return 3
    finally:
        if live and src is not None:
            log = getattr(src, "request_log", [])
            errors = sum(1 for r in log if r.get("status") != 200)
            section("Canvas requests")
            print(f"{len(log)} GET requests in this run (cap {src.max_requests} per plan"
                  f"{'; the AI plan reuses cached answers' if a.agent else ''}); {errors} without a 200 answer")
            for status, n in sorted(Counter(str(r.get("status")) for r in log).items()):
                print(f"  status {status}: {n}")
            # Which endpoints did not answer 200 (ids replaced by :id; no query strings).
            odd = Counter(f"{r.get('status')} {re.sub(r'/[0-9]+', '/:id', str(r.get('path') or '?'))}"
                          for r in log if r.get("status") != 200)
            for what, n in sorted(odd.items()):
                print(f"    {what}  x{n}")
            src.close()
        if live and _TOKEN_ENTERED:
            print(DELETE_REMINDER)
            print("The output above shows your real courses: do not commit it or paste it in the group chat.")


if __name__ == "__main__":
    sys.exit(main())
