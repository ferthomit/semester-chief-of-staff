"""Classmate feedback, Dec 4: "100 runs times out the agent" (Critical) and "Can't run the agent
more than 6 times per hour" (Major).

The limits stay (they keep the shared key open for everyone); what changes is what the student
sees: which limit, when the next AI plan can start, and never an empty week (the free Quick plan
is shown when no plan is on screen). No model is called once a limit is reached.
"""
from __future__ import annotations

import time

from chief.budget import Ledger
from tests.test_lean import (FAKE_KEY, Scripted, add_announcement, button, lean_env,  # noqa: F401 (lean_env:
                             new_app, scripted)                                       # the public app)


def warnings_of(at) -> str:
    return " ".join(str(e.value) for e in at.error)


def test_retry_in_says_when_a_bucket_has_room_again(lean_env):
    led = Ledger()
    assert led.retry_in("x", 2, 3600) == 0                    # empty: room now
    assert led.hit_all([("x", 2, 3600)]) is None
    assert led.retry_in("x", 2, 3600) == 0                    # one of two used: room now
    assert led.hit_all([("x", 2, 3600)]) is None
    wait = led.retry_in("x", 2, 3600)
    assert 3500 <= wait <= 3600                               # full: the oldest event leaves in ~1 hour
    assert led.retry_in("x", 0, 3600) == 3600                 # a limit of 0 never has room
    assert led.hit_all([("x", 2, 3600)]) == "x"               # read only: nothing was recorded


def test_retry_in_follows_the_oldest_event_in_the_window(lean_env, monkeypatch):
    led = Ledger()
    t0 = time.time()
    monkeypatch.setattr(time, "time", lambda: t0 - 3000)      # 50 minutes ago
    assert led.hit_all([("y", 1, 3600)]) is None
    monkeypatch.setattr(time, "time", lambda: t0)
    assert 590 <= led.retry_in("y", 1, 3600) <= 601           # free again in ~10 minutes


def test_per_visitor_limit_says_when_and_keeps_the_week(monkeypatch):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("RUNS_PER_SESSION_PER_HOUR", "0")      # the visitor's hourly AI plans: used up
    scripted(monkeypatch)
    at = add_announcement(new_app())                          # changed data: no recorded run to replay
    assert at.session_state["plan"].mode == "scorer_only"
    button(at, "✨ AI plan").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(Scripted.made) == 0                            # no model call
    w = warnings_of(at)
    assert "the limit per visitor" in w and "minute" in w, w
    assert at.session_state["plan"] is not None                # the week stays on screen
    assert "The plan on screen stays" in w, w


def test_app_wide_limit_falls_back_to_the_quick_plan(monkeypatch):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_RUNS_PER_HOUR", "0")           # the whole app's hourly AI plans: used up
    scripted(monkeypatch)
    at = add_announcement(new_app())
    at.session_state["plan"] = None                           # nothing on screen yet (as right after Connect)
    at.run()
    button(at, "✨ AI plan").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(Scripted.made) == 0
    w = warnings_of(at)
    assert "the app's hourly limit" in w and "minute" in w, w
    assert "here is the Quick plan" in w, w
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "scorer_only"     # the week, by code, in place of nothing
