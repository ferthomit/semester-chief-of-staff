"""A provider outage must never turn into a false "Nothing is due".

Nov 29 (agent eval, case 06): the model provider was unreachable, the call hung for 225 s,
the code-only safety net found its deadline already passed, loaded nothing, and the plan said
"Nothing is due in the next 7 days". Now the safety net gets its own budget from the moment it
starts, and a plan built from incomplete data says so.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from chief import agent, render
from chief.agent import run_agent
from chief.budget import RunLimits
from chief.llm import LLMConfig, LLMError
from chief.sources.base import DemoSource, SourceError
from chief.synth import make_semester
from chief.tools import Workspace

NOW = datetime(2026, 12, 3, 14, 0, tzinfo=timezone.utc)


class Hangs:
    """A provider whose first call outlives the run's whole budget, then fails."""
    deadline = None

    def __init__(self, seconds):
        self.seconds = seconds

    def start(self, system, user):
        pass

    def step(self, tools):
        time.sleep(self.seconds)
        raise LLMError("Could not reach the model provider.")

    def add_tool_results(self, results):
        pass

    def nudge(self, text):
        pass


def demo_ws():
    return Workspace(source=DemoSource(make_semester(anchor=NOW.date(), seed=7)), now=NOW, tzname="America/New_York")


def test_a_hung_model_call_still_gives_the_full_code_only_plan(monkeypatch):
    monkeypatch.setattr(agent, "SAFETY_NET_SECONDS", 1.0)
    cfg = LLMConfig(provider="parley", api_key="test-not-real")
    plan = run_agent(demo_ws(), cfg, RunLimits(max_seconds=0.05), provider=Hangs(1.3))   # outlives budget + net
    assert plan.mode == "agent_fallback"
    assert plan.entries and "Nothing is due" not in plan.summary
    assert not any("Time ran out" in w for w in plan.warnings)
    assert plan.week.urgent and not plan.week.incomplete


class Broken(DemoSource):
    """A source whose assignment feed is down."""
    def assignments(self, course_id):
        raise SourceError("feed down")


def test_a_plan_from_incomplete_data_never_says_nothing_is_due(monkeypatch):
    monkeypatch.setattr(agent, "SAFETY_NET_SECONDS", 0.0)
    ws = Workspace(source=DemoSource(make_semester(anchor=NOW.date(), seed=7)), now=NOW, tzname="America/New_York")
    cfg = LLMConfig(provider="parley", api_key="test-not-real")
    plan = run_agent(ws, cfg, RunLimits(max_seconds=0.0), provider=Hangs(0.05))          # no time left at all
    if plan.week.incomplete:                                                             # nothing could be loaded
        assert "Nothing is due" not in plan.summary and "may be incomplete" in plan.summary
        txt = render.plan_text(plan)
        assert "may be incomplete" in txt and "Nothing is due in the next 7 days" not in txt
    else:                                                                                # loading was fast enough
        assert plan.entries
