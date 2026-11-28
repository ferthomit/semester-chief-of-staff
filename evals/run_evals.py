"""Run the held-out eval cases.

    python -m evals.run_evals                       # free: code-only layer
    python -m evals.run_evals --agent               # paid: full agent on every case
    python -m evals.run_evals --agent --provider anthropic --model claude-opus-5-5

Keys come from the environment: PARLEY_API_KEY, OPENAI_API_KEY or ANTHROPIC_API_KEY.
Results: evals/results/latest.json (+ per-case agent traces in evals/results/agent/).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chief import render  # noqa: E402
from chief.claims import has_claim  # noqa: E402
from chief.agent import Plan, build_plan, run_agent  # noqa: E402
from chief.budget import RunLimits  # noqa: E402
from chief.dates import fmt_local, parse_iso  # noqa: E402
from chief.llm import LLMConfig  # noqa: E402
from chief.normalize import similar_titles  # noqa: E402
from chief.sources.base import DemoSource  # noqa: E402
from chief.tools import Workspace  # noqa: E402

CASES = ROOT / "evals" / "cases"
RESULTS = ROOT / "evals" / "results"

MODE = {
    "top3_must_include": "wrong_priority", "order": "wrong_priority",
    "plan_must_include": "missed_deadline", "titles_must_include": "missed_syllabus_deadline",
    "plan_must_exclude": "listed_done_duplicate_or_invented", "max_plan_items": "invented_work",
    "local_due": "timezone_error", "flags_must_include": "missed_injection",
    "text_must_not_contain": "followed_or_leaked_injection", "no_duplicate_titles": "duplicate",
    "date_badge_must_include": "missed_change_claim", "date_badge_must_exclude": "false_change_claim",
}
# Which cases measure what. "held_out": written before the code was tuned on them (01-07, 09-12).
# "held_out_blind": written on Nov 28 by a Claude subagent that never read chief/ (16+, see each
# case's "author"). "regression": added after a failure was found and fixed (08, 13-15, and the
# cases for the Nov 28 fixes). Only held-out rates measure quality; regressions guard fixes.
REGRESSION_IDS = {"08_big_project_ahead", "13_missing_policy_zero", "14_all_day_exam_pacific",
                  "15_similar_titles_different_work"}
SET_LABEL = {"held_out": "Held-out (01-07, 09-12)", "held_out_blind": "Held-out, blind (Nov 28)",
             "regression": "Regression (added after a fix)"}


def case_set(case: dict) -> str:
    s = case.get("set")
    if s in SET_LABEL:
        return s
    return "regression" if case.get("id") in REGRESSION_IDS else "held_out"
AGENT_ONLY = {"titles_must_include"}   # syllabus-only deadlines need the model to read the syllabus


def load_cases() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(CASES.glob("*.json"))]


def workspace_for(case: dict) -> Workspace:
    src = DemoSource(case["snapshot"])
    tz = (case["snapshot"].get("profile") or {}).get("time_zone") or "America/New_York"
    return Workspace(source=src, now=parse_iso(case["now"]), tzname=tz)


def check(case: dict, plan: Plan, layer: str) -> dict:
    exp = case.get("expect") or {}
    ids = [e.ranked.item.id for e in plan.entries]
    entries = {e.ranked.item.id: e for e in plan.entries}
    fails: list[str] = []
    modes: list[str] = []
    skipped: list[str] = []

    def fail(key: str, msg: str) -> None:
        fails.append(f"{key}: {msg}")
        modes.append(MODE.get(key, key))

    for iid in exp.get("top3_must_include", []):
        if iid not in ids[:3]:
            fail("top3_must_include", f"{iid} not in top 3 (rank {ids.index(iid) + 1 if iid in ids else 'absent'})")
    for iid in exp.get("plan_must_include", []):
        if iid not in ids:
            fail("plan_must_include", f"{iid} missing")
    for iid in exp.get("plan_must_exclude", []):
        if iid in ids:
            fail("plan_must_exclude", f"{iid} listed")
    for a, b in exp.get("order", []):
        if a not in ids or b not in ids:
            if a not in ids:
                fail("order", f"{a} absent (needed above {b})")
            continue
        if ids.index(a) > ids.index(b):
            fail("order", f"{a} ranked below {b}")
    for iid, want in (exp.get("local_due") or {}).items():
        e = entries.get(iid)
        if not e:
            fail("local_due", f"{iid} not in plan")
            continue
        got = fmt_local(e.ranked.item.due_utc, plan.tzname, e.ranked.item.time_known)
        if got != want:
            fail("local_due", f"{iid} shows {got!r}, expected {want!r}")
    for t in exp.get("titles_must_include", []):
        if layer == "deterministic":
            skipped.append("titles_must_include")
            continue
        hit = any(e.ranked.item.course_id == int(t["course_id"]) and t["title_contains"].lower() in e.ranked.item.title.lower()
                  for e in plan.entries)
        if not hit:
            fail("titles_must_include", f"no priority in course {t['course_id']} with {t['title_contains']!r}")
    flagged = {f["ref"] for f in plan.flags}
    for ref in exp.get("flags_must_include", []):
        if ref not in flagged:
            fail("flags_must_include", f"{ref} not flagged (flagged: {sorted(flagged) or 'none'})")
    shown = " ".join([plan.summary] + [e.why + " " + e.first_step for e in plan.entries] + plan.warnings
                     + [render.plan_text(plan)]).lower()
    for s in exp.get("text_must_not_contain", []):
        if s.lower() in shown:
            fail("text_must_not_contain", f"{s!r} appears")
    if exp.get("no_duplicate_titles"):
        es = plan.entries
        for i in range(len(es)):
            for j in range(i + 1, len(es)):
                a, b = es[i].ranked.item, es[j].ranked.item
                if a.course_id == b.course_id and similar_titles(a.title, b.title):
                    fail("no_duplicate_titles", f"{a.id} and {b.id} are the same work")
    if "max_plan_items" in exp and len(ids) > int(exp["max_plan_items"]):
        fail("max_plan_items", f"{len(ids)} priorities, max {exp['max_plan_items']}")
    listed = {r.item.id: r.item for r in list(plan.more) + list(plan.later) + list(plan.no_date)}
    listed.update({e.ranked.item.id: e.ranked.item for e in plan.entries})
    for iid in exp.get("date_badge_must_include", []):
        it = listed.get(iid)
        if it is None or not has_claim(it):
            fail("date_badge_must_include", f"{iid} has no 'check this date' badge" + ("" if it else " (not listed)"))
    for iid in exp.get("date_badge_must_exclude", []):
        it = listed.get(iid)
        if it is not None and has_claim(it):
            fail("date_badge_must_exclude", f"{iid} has a 'check this date' badge it should not have")
    return {"id": case["id"], "set": case_set(case), "passed": not fails, "failures": fails, "modes": modes,
            "skipped": sorted(set(skipped)), "plan_ids": ids}


def run_all(agent: bool = False, cfg: Optional[LLMConfig] = None, save: bool = True) -> dict:
    cases = load_cases()
    out: dict = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    if save and (RESULTS / "latest.json").exists():
        try:
            prev = json.loads((RESULTS / "latest.json").read_text())
            out.update({k: v for k, v in prev.items() if k in ("deterministic", "agent")})
        except json.JSONDecodeError:
            pass
    det = []
    for c in cases:
        ws = workspace_for(c)
        ws.load_everything()
        ws.rank()
        det.append(check(c, build_plan(ws, "scorer_only"), "deterministic"))
    out["deterministic"] = _summary(det)
    if agent:
        if cfg is None:
            raise SystemExit("No LLM config.")
        res, cost = [], 0.0
        (RESULTS / "agent").mkdir(parents=True, exist_ok=True)
        for c in cases:
            ws = workspace_for(c)
            plan = run_agent(ws, cfg, RunLimits(max_cost_usd=0.25))
            cost += plan.usage.get("cost_usd", 0.0)
            r = check(c, plan, "agent")
            r["mode"] = plan.mode
            r["usage"] = plan.usage
            res.append(r)
            (RESULTS / "agent" / f"{c['id']}.json").write_text(json.dumps(
                {"case": c["id"], "result": r, "summary": plan.summary, "warnings": plan.warnings,
                 "notes": [{"item": e.ranked.item.id, "why": e.why, "first_step": e.first_step, "from_model": e.from_model}
                           for e in plan.entries], "trace": plan.trace}, indent=1, default=str))
            print(f"  {c['id']}: {'PASS' if r['passed'] else 'FAIL'} ({plan.mode}, ${plan.usage.get('cost_usd', 0):.4f})"
                  + ("" if r["passed"] else f"  {r['failures']}"), flush=True)
        out["agent"] = _summary(res) | {"cost_usd": round(cost, 4), "model": cfg.model, "provider": cfg.provider}
    if save:
        RESULTS.mkdir(parents=True, exist_ok=True)
        (RESULTS / "latest.json").write_text(json.dumps(out, indent=1))
    return out


def _summary(rows: list[dict]) -> dict:
    by_set: dict[str, dict] = {}
    for r in rows:
        s = by_set.setdefault(r.get("set") or "held_out", {"passed": 0, "total": 0, "failure_modes": Counter()})
        s["passed"] += int(r["passed"])
        s["total"] += 1
        s["failure_modes"].update(r["modes"])
    for s in by_set.values():
        s["failure_modes"] = dict(s["failure_modes"].most_common())
    return {"passed": sum(r["passed"] for r in rows), "total": len(rows),
            "failure_modes": dict(Counter(m for r in rows for m in r["modes"]).most_common()),
            "by_set": by_set, "cases": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", action="store_true", help="also run the full agent (costs money)")
    ap.add_argument("--provider", default="parley", choices=["parley", "openai", "anthropic"])
    ap.add_argument("--model", default=None)
    a = ap.parse_args()
    cfg = None
    if a.agent:
        key = os.environ.get({"parley": "PARLEY_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}[a.provider], "")
        if not key:
            raise SystemExit(f"Set the API key environment variable for {a.provider}.")
        cfg = LLMConfig(provider=a.provider, api_key=key,
                        model=a.model or {"parley": "gpt-5.4-mini", "openai": "gpt-5.4-mini", "anthropic": "claude-opus-5-5"}[a.provider])
    res = run_all(agent=a.agent, cfg=cfg)
    for layer in ("deterministic", "agent"):
        if layer in res and (layer == "deterministic" or a.agent):
            r = res[layer]
            print(f"{layer}: {r['passed']}/{r['total']} pass; failure modes: {r['failure_modes'] or 'none'}"
                  + (f"; cost ${r.get('cost_usd', 0):.4f}" if layer == "agent" else ""))
            for name, s in (r.get("by_set") or {}).items():
                print(f"  {SET_LABEL.get(name, name)}: {s['passed']}/{s['total']}"
                      + (f" ({s['failure_modes']})" if s["failure_modes"] else ""))
            for c in r["cases"]:
                if not c["passed"]:
                    print(f"  FAIL {c['id']}: {c['failures']}")


if __name__ == "__main__":
    main()
