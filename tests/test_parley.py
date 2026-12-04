"""The student's own Parley key (Dec 3): every AI feature runs on it, the app counts what it
spends with it this month and disconnects it at the student's limit (90% of the monthly credit
when the box is ticked, $10 when it is not). The team's shared key is not used."""
from __future__ import annotations

import datetime as dt

import pytest

from chief import parley, remember
from tests.test_lastplan import Browser, _canvas, _first_visit
from tests.test_lean import (FAKE_KEY, PARLEY_KEY, Scripted, button, connect_parley_ui, lean_env,  # noqa: F401
                             new_app, no_model, scripted, texts)


@pytest.fixture(autouse=True)
def students_own_key_only(monkeypatch):
    monkeypatch.setenv("ALLOW_SHARED_AI", "0")          # the public default
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)  # set on the server, and still never used


def connected(monkeypatch, browser=None):
    _canvas(monkeypatch)
    browser = browser or Browser().install(monkeypatch)
    return _first_visit(monkeypatch, browser), browser


def caption_with(at, text):
    return next((c.value for c in at.sidebar.caption if text in c.value), None)


# --- chief/parley.py -----------------------------------------------------------------------
def test_limits_and_the_monthly_count():
    assert parley.limit(True) == 27.0 and parley.limit(False) == 10.0
    nov, dec = dt.datetime(2026, 11, 30, 12, tzinfo=dt.timezone.utc), dt.datetime(2026, 12, 1, 12, tzinfo=dt.timezone.utc)
    st = parley.add(parley.add({}, 0.5, nov), 0.25, nov)
    assert parley.spent(st, nov) == 0.75
    assert parley.spent(st, dec) == 0 and parley.add(st, 0.1, dec) == {"m": "2026-12", "u": 0.1}   # a new month
    assert parley.spent({"m": "2026-11", "u": "junk"}, nov) == 0 and parley.add(None, -5, nov)["u"] == 0


@pytest.mark.parametrize("raw", ["", "   ", "short", "has a space in the middle of it 12345",
                                 "x" * (parley.KEY_MAX + 1), "key-with-newline\nInjected: header 12345",
                                 "<script>alert(1)</script>aaaaaaaa"])
def test_keys_that_cannot_be_keys_are_refused_before_asking_parley(raw):
    assert parley.clean_key(raw)[0] is None


def test_check_key_never_repeats_the_error(monkeypatch):
    import openai

    class Models:
        def __init__(self, exc):
            self.exc = exc

        def list(self):
            if self.exc:
                raise self.exc("Incorrect API key provided: test-****0000")

    def fake(exc):
        class Client:
            def __init__(self, **kw):
                self.models = Models(exc)
        return Client

    AuthenticationError = type("AuthenticationError", (Exception,), {})
    for exc, want in ((None, "ok"), (AuthenticationError, "rejected"), (TimeoutError, "unknown")):
        monkeypatch.setattr(openai, "OpenAI", fake(exc))
        assert parley.check_key(PARLEY_KEY) == want


# --- without a key ---------------------------------------------------------------------------
def test_without_a_parley_key_no_ai_runs_on_the_team_key(monkeypatch):
    no_model(monkeypatch)
    at = new_app()                                      # the demo: its recorded AI plan still replays at $0
    assert "connect your parley key" in texts(at.sidebar).lower()
    bar = next(m.value for m in at.markdown if 'class="ask-off"' in m.value)
    assert 'title="Connect your Parley key to ask questions' in bar
    at, _ = connected(monkeypatch)
    ai = next(b for b in at.button if b.key == "ai_plan")
    assert ai.disabled and "Connect your Parley key" in str(ai.help)
    box = at.sidebar.checkbox(key="auto_ai_off")
    assert box.disabled and box.value is False


# --- connecting ------------------------------------------------------------------------------
def test_connect_parley_then_everything_ai_uses_it(monkeypatch):
    at, browser = connected(monkeypatch)
    assert any(t.label == "Parley API key" for t in at.sidebar.text_input)   # in the 🔑 popover
    connect_parley_ui(at, monkeypatch)
    assert caption_with(at, "Parley connected")
    assert remember.unseal(browser.conn)["p"] == PARLEY_KEY
    assert not at.sidebar.checkbox(key="auto_ai").disabled                  # tickable now
    assert at.sidebar.checkbox(key="parley_full_box").value is True         # ticked by default
    assert caption_with(at, "App spending for the month = $0.00 (disconnects at $27.00)")
    scripted(monkeypatch)
    button(at, "✨ AI plan").click().run()
    assert at.session_state["plan"].mode == "agent"
    assert [m.cfg.api_key for m in Scripted.made] == [PARLEY_KEY]           # the student's key, not the team's
    assert caption_with(at, "App spending for the month = $0.02")
    saved = remember.unseal(browser.conn)
    assert saved["pm"] == parley.month() and saved["pu"] == pytest.approx(0.02)


def test_a_rejected_or_malformed_key_is_not_connected(monkeypatch):
    at, browser = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch, answer="rejected")
    assert "Parley rejected this key" in texts(at.sidebar) and not at.session_state["parley_key"]
    called = []
    monkeypatch.setattr(parley, "check_key", lambda k, timeout_s=10.0: called.append(k) or "ok")
    next(t for t in at.sidebar.text_input if t.label == "Parley API key").set_value("not a key")
    button(at, "Connect Parley").click().run()
    assert not called and "doesn't look like a Parley API key" in texts(at.sidebar)
    assert not remember.unseal(browser.conn).get("p")


def test_key_attempts_are_rate_limited(monkeypatch):
    monkeypatch.setenv("PARLEY_TRIES_PER_SESSION_PER_HOUR", "2")
    at, _ = connected(monkeypatch)
    for _ in range(3):
        connect_parley_ui(at, monkeypatch, answer="rejected")
    assert "Too many Parley key attempts" in texts(at.sidebar)


def test_a_returning_browser_brings_the_key_and_the_months_spend_back(monkeypatch):
    at, browser = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch)
    at.session_state["parley_spend"] = {"m": parley.month(), "u": 3.5}
    at.sidebar.checkbox(key="parley_full_box").uncheck().run()              # saves the box and the spend
    at = new_app(demo=False)                                                # next visit
    assert at.session_state["parley_key"] == PARLEY_KEY
    assert at.sidebar.checkbox(key="parley_full_box").value is False
    assert caption_with(at, "App spending for the month = $3.50 (disconnects at $10.00)")


def test_canvas_disconnect_forgets_the_parley_key(monkeypatch):
    at, browser = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch)
    next(b for b in at.sidebar.button if str(b.label) == "Disconnect").click().run()
    assert not at.session_state["parley_key"] and not browser.conn


def test_disconnect_parley(monkeypatch):
    at, browser = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch)
    button(at, "Disconnect Parley").click().run()
    assert not at.session_state["parley_key"] and remember.unseal(browser.conn)["p"] == ""
    assert any(t.label == "Parley API key" for t in at.sidebar.text_input)


# --- the limit -------------------------------------------------------------------------------
def test_crossing_the_limit_disconnects_parley_during_a_run(monkeypatch):
    at, browser = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch)
    scripted(monkeypatch, turns=[[("list_courses", {})], [("list_courses", {})], [("list_courses", {})]])
    at.session_state["parley_spend"] = {"m": parley.month(), "u": 26.97}   # enough to start ($0.03 left)
    button(at, "✨ AI plan").click().run()
    assert len(Scripted.made) == 1 and Scripted.made[0].n <= 3              # stopped at the limit
    assert not at.session_state["parley_key"] and remember.unseal(browser.conn)["p"] == ""
    assert "Parley was disconnected" in texts(at.sidebar)
    assert at.session_state["plan"] is not None                             # the week is still there


def test_no_run_starts_at_the_limit_and_unticking_lowers_it(monkeypatch):
    no_model(monkeypatch)
    at, browser = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch)
    at.session_state["parley_spend"] = {"m": parley.month(), "u": 12.0}
    at.run()
    assert at.session_state["parley_key"]                                   # $12 < $27: still connected
    at.sidebar.checkbox(key="parley_full_box").uncheck().run()              # limit now $10: cut at once
    assert not at.session_state["parley_key"] and "Parley was disconnected" in texts(at.sidebar)
    connect_parley_ui(at, monkeypatch)                                      # over the limit: refused
    assert not at.session_state["parley_key"] and "already spent $12.00" in texts(at.sidebar)
    at.sidebar.checkbox(key="parley_full_box").check().run()                # back to $27
    connect_parley_ui(at, monkeypatch)
    assert at.session_state["parley_key"]


def test_a_question_is_counted_and_refused_at_the_limit(monkeypatch):
    from chief import llm
    from tests.test_ask import Fake
    at, _ = connected(monkeypatch)
    connect_parley_ui(at, monkeypatch)
    scripted(monkeypatch)
    button(at, "⚡ Quick plan (free)").click().run()
    monkeypatch.setattr(llm, "make_provider", Fake([[("courses", {})], "You have these courses."]))
    at.text_input(key="ask_q").set_value("Which courses do I have?")
    button(at, "Ask").click().run()
    assert at.session_state["ask_last"]["status"] == "ok"
    assert parley.spent(at.session_state["parley_spend"]) == pytest.approx(0.002)
    at.session_state["parley_spend"] = {"m": parley.month(), "u": 26.99}
    at.text_input(key="ask_q").set_value("And my exams?")
    button(at, "Ask").click().run()
    assert at.session_state["ask_last"]["status"] == "limit" and "Parley limit" in at.session_state["ask_last"]["a"]
