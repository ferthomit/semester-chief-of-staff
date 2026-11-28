"""Record the default demo student's AI run, so the public app can replay it for $0.

    PARLEY_API_KEY=... python scripts/record_demo_run.py            # ~$0.02 on gpt-5.4-mini
    python scripts/record_demo_run.py --check                         # free: does the stored run still replay?

The app opens on the demo student at a fixed pretend moment (chief.synth.DEFAULT_ANCHOR at
9:00 AM). This script runs the real agent once on exactly that data and keeps only the
model's side of the run (its text, tool calls and token counts; no data, no key) in
recordings/demo_default.json. It refuses to write a run that did not finish as an agent run,
that had tool errors, or that a replay does not reproduce exactly.

Re-record after changing the demo generator, the tools or the prompt: tests/test_lean.py
fails when the stored run no longer replays.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from chief import replay  # noqa: E402
from chief.agent import run_agent  # noqa: E402
from chief.budget import RunLimits  # noqa: E402
from chief.llm import LLMConfig  # noqa: E402
from chief.sources.base import DemoSource  # noqa: E402
from chief.synth import DEFAULT_ANCHOR, DEFAULT_SEED, demo_now, make_semester  # noqa: E402

OUT = ROOT / "recordings" / "demo_default.json"
MODEL = "gpt-5.4-mini"        # the public app's shared model


def default_workspace():
    snap = make_semester(anchor=DEFAULT_ANCHOR, seed=DEFAULT_SEED)
    src = DemoSource(snap)
    tz = (snap.get("profile") or {}).get("time_zone") or "America/New_York"
    now = demo_now(DEFAULT_ANCHOR, tz)
    return snap, replay.demo_workspace(src, now, tz)


def check(path: Path = OUT) -> int:
    rec = replay.load_recording(path)
    if rec is None:
        print(f"No valid recording at {path}.")
        return 1
    snap, ws = default_workspace()
    want = replay.cache_key(snap, ws.now, rec.get("model") or MODEL, rec.get("provider") or "parley")
    if rec["key"] != want:
        print("The stored run was made on other data (the demo generator or the pretend date changed). Re-record.")
        return 1
    plan = replay.replay(rec, ws)
    if plan is None:
        print("The stored run no longer replays (tools, prompt or scorer changed). Re-record.")
        return 1
    print(f"OK: replays to the same {len(plan.entries)} priorities; recorded {rec.get('recorded_at')}, "
          f"${rec.get('cost_usd', 0):.4f} then, $0 now.")
    return 0


def record(allow_tool_errors: bool = False) -> int:
    key = os.environ.get("PARLEY_API_KEY", "")
    if not key:
        print("Set PARLEY_API_KEY in the environment (never paste it into a file or chat).")
        return 2
    cfg = LLMConfig(provider="parley", api_key=key, model=MODEL)
    snap, ws = default_workspace()
    recorder = replay.RecordingProvider(cfg)
    plan = run_agent(ws, cfg, RunLimits(max_cost_usd=0.10), provider=recorder)
    u = plan.usage
    print(f"Live run: mode={plan.mode}, {u.get('llm_calls')} model calls, {u.get('tool_calls')} tool calls, "
          f"${u.get('cost_usd', 0):.4f}, {u.get('seconds')} s")
    if plan.mode != "agent":
        print("Not written: the run did not finish as an agent run.", plan.warnings[:3])
        return 1
    errors = replay.tool_errors(plan)
    if errors and not allow_tool_errors:
        print(f"Not written: {errors} tool call(s) returned an error. Look at the trace, or pass --allow-tool-errors.")
        for ev in plan.trace:
            if ev.get("type") == "tool" and ev.get("is_error"):
                print("  ", ev.get("name"), str(ev.get("result_preview"))[:160])
        return 1
    rec = replay.make_recording(key=replay.cache_key(snap, ws.now, MODEL, "parley"), turns=recorder.turns, plan=plan,
                                snapshot_hash=replay.snapshot_sha(snap), now=ws.now, tzname=ws.tzname, cfg=cfg,
                                label="default demo student")
    _, ws2 = default_workspace()
    again = replay.replay(rec, ws2)
    if again is None:
        print("Not written: a replay did not reproduce the run.")
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(rec['turns'])} model turns, priorities {rec['plan_ids']}")
    print("Summary:", plan.summary)
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="free: check that the stored run still replays")
    ap.add_argument("--allow-tool-errors", action="store_true")
    a = ap.parse_args()
    raise SystemExit(check() if a.check else record(a.allow_tool_errors))


if __name__ == "__main__":
    main()
