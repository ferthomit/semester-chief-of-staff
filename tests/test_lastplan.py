"""The AI plan no longer runs by itself after Connect (Dec 1): the app shows this browser's last
AI plan if it is under 24 h old (replayed at $0 from what Canvas answered then), else a free
Quick plan; the student presses AI plan, or ticks "Run the AI plan automatically"."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from chief import lastplan, remember
from chief.sources.base import DemoSource, SourceError
from chief.synth import make_semester
from tests.test_lean import FAKE_KEY, PARLEY_KEY, Scripted, connect_parley_ui, button, lean_env, new_app, no_model, scripted, texts  # noqa: F401
from tests.test_redteam_app import fake_canvas_class

SECRET = "test-remember-secret-not-real-0123456789"
TOKEN = "1234~test-token-not-real"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    for k in remember._SECRETS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("REMEMBER_SECRET", SECRET)


class Browser:
    """One browser's local storage, for both entries (the connection and the last plan)."""
    def __init__(self, conn="", plan=""):
        self.conn, self.plan = conn, plan

    def install(self, monkeypatch):
        monkeypatch.setattr(remember, "read", lambda: self.conn)
        monkeypatch.setattr(remember, "mount", lambda want, known, expect=None: setattr(self, "conn", want)
                            if isinstance(want, str) and (not isinstance(expect, str) or self.conn == expect) else None)
        monkeypatch.setattr(lastplan, "read", lambda: self.plan)
        monkeypatch.setattr(lastplan, "mount", lambda want, known: setattr(self, "plan", want) if isinstance(want, str) else None)
        return self


def _canvas(monkeypatch):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())


def _first_visit(monkeypatch, browser, remember_me=True):
    at = new_app(demo=False)
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value(TOKEN)
    if not remember_me:
        next(c for c in at.sidebar.checkbox if c.label == "Remember me on this browser").uncheck()
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


# --- the tape -----------------------------------------------------------------------------
def test_the_tape_answers_exactly_what_canvas_answered():
    src = DemoSource(make_semester(seed=7))
    rec = lastplan.TapeRecorder(src)
    cid = src.courses()[0]["id"]
    start, end = datetime(2026, 11, 20, tzinfo=timezone.utc), datetime(2026, 12, 4, tzinfo=timezone.utc)
    rec.courses(), rec.assignments(cid), rec.syllabus(cid), rec.announcements([cid], start, end)
    with pytest.raises(SourceError):
        rec.syllabus(999999)
    tape = lastplan.TapeSource(rec.tape)
    assert tape.assignments(cid) == src.assignments(cid)
    assert tape.announcements([cid], start, end) == src.announcements([cid], start, end)
    with pytest.raises(SourceError):
        tape.syllabus(999999)                                   # the same refusal, replayed
    with pytest.raises(SourceError):
        tape.announcements([cid], start, end + timedelta(days=1))   # never asked: no made-up answer


def test_a_saved_plan_opens_only_for_its_owner_and_only_for_24_hours(monkeypatch):
    value = lastplan.seal({"v": lastplan.VERSION, "owner": "me", "made": int(time.time())})
    assert value and lastplan.unseal(value, "me") is not None
    assert lastplan.unseal(value, "someone else") is None
    assert lastplan.unseal(value[:-5] + "AAAAA", "me") is None
    later = time.time() + lastplan.MAX_AGE_HOURS * 3600 + 60
    monkeypatch.setattr(time, "time", lambda: later)
    assert lastplan.unseal(value, "me") is None


def test_the_browser_and_the_server_compute_the_same_fingerprint():
    assert lastplan.fingerprint("") == ""
    assert lastplan.fingerprint("gAAAAABabc") == lastplan.fingerprint("gAAAAABabc") != lastplan.fingerprint("gAAAAABabd")
    assert "Math.imul(h, 0x01000193)" in lastplan._JS and "0x811c9dc5" in lastplan._JS


# --- the app ------------------------------------------------------------------------------
def test_connect_no_longer_runs_the_ai_by_itself(monkeypatch):
    _canvas(monkeypatch)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    Browser().install(monkeypatch)
    at = _first_visit(monkeypatch, None)
    box = at.sidebar.checkbox(key="auto_ai")
    assert box.value is False and not box.disabled              # off by default; the app's key enables it (Dec 3)
    assert at.session_state["plan"].mode == "scorer_only" and not Scripted.made
    assert "✨ AI plan also reads your syllabi, announcements and instructions" in texts(at)


def test_a_recent_ai_plan_is_shown_again_at_no_cost(monkeypatch):
    _canvas(monkeypatch)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    browser = Browser().install(monkeypatch)
    at = _first_visit(monkeypatch, browser)
    button(at, "✨ AI plan").click().run()
    first = at.session_state["plan"]
    assert first.mode == "agent" and len(Scripted.made) == 1
    assert browser.plan and TOKEN not in browser.plan and "Riley" not in browser.plan   # encrypted

    no_model(monkeypatch)                                       # the next visit must not call the model
    at = new_app(demo=False)                                              # a new visit, same browser
    plan = at.session_state["plan"]
    assert at.session_state["canvas"] is not None and plan.mode == "agent"
    assert plan.usage.get("restored_made") and plan.usage["cost_usd"] == 0
    assert [e.ranked.item.id for e in plan.entries] == [e.ranked.item.id for e in first.entries]
    assert "Your last AI plan, made" in texts(at)


def test_an_old_ai_plan_gives_way_to_a_fresh_quick_plan(monkeypatch):
    _canvas(monkeypatch)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    browser = Browser().install(monkeypatch)
    at = _first_visit(monkeypatch, browser)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() - 25 * 3600)    # this AI plan was made 25 h ago
    button(at, "✨ AI plan").click().run()
    monkeypatch.setattr(time, "time", real)
    assert browser.plan
    no_model(monkeypatch)
    at = new_app(demo=False)
    assert at.session_state["plan"].mode == "scorer_only"


def test_no_plan_is_kept_without_remember_me_and_disconnect_deletes_it(monkeypatch):
    _canvas(monkeypatch)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    browser = Browser().install(monkeypatch)
    at = _first_visit(monkeypatch, browser, remember_me=False)
    button(at, "✨ AI plan").click().run()
    assert at.session_state["plan"].mode == "agent" and browser.plan == ""

    at = _first_visit(monkeypatch, browser)
    button(at, "✨ AI plan").click().run()
    assert browser.plan
    button(at, "Disconnect").click().run()
    assert browser.plan == "" and browser.conn == ""


def test_the_auto_ai_choice_is_remembered_with_the_connection(monkeypatch):
    _canvas(monkeypatch)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    browser = Browser().install(monkeypatch)
    at = _first_visit(monkeypatch, browser)
    connect_parley_ui(at, monkeypatch)
    assert at.sidebar.checkbox(key="auto_ai").value is False      # tickable now, still off by default
    at.sidebar.checkbox(key="auto_ai").check().run()
    saved = remember.unseal(browser.conn)
    assert saved["a"] is True and saved["p"] == PARLEY_KEY       # the key is remembered with the connection
    Scripted.made.clear()
    at = new_app(demo=False)                                              # next visit: connects and runs the AI itself
    assert at.sidebar.checkbox(key="auto_ai").value is True
    assert at.session_state["plan"].mode == "agent" and len(Scripted.made) == 1
