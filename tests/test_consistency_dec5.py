"""Dec 5 consistency review after the quick Dec 4 merges (#20-#27): texts that pointed to a
control that is not on screen, the owner's chat limit, and undated participation (#26) that
Checks and the chat still placed under "Everything else"."""
from __future__ import annotations

from chief import ask, checks, summary
from chief.agent import build_plan, is_standing_grade
from tests.test_feedback_participation import _ws
from tests.test_lean import FAKE_KEY, lean_env, new_app, no_model, owner_app, texts, unlock  # noqa: F401
from tests.test_redteam_dec4 import _ask


def test_the_chat_says_canvas_comes_first_when_the_parley_button_is_not_there(lean_env, monkeypatch):
    monkeypatch.delenv("ALLOW_SHARED_AI", raising=False)
    no_model(monkeypatch)
    at = new_app()                                   # the demo student, no Canvas connected: no 🔑 button yet
    assert "Parley API key" not in [str(t.label) for t in at.sidebar.text_input]
    assert "connect your Canvas in the sidebar first" in texts(at)
    assert "sidebar → 🔑 Connect to Parley API (under your Canvas connection)" not in texts(at)


def test_the_owner_chat_has_no_hourly_question_limit(lean_env, monkeypatch):
    monkeypatch.delenv("ALLOW_SHARED_AI", raising=False)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("ASK_PER_SESSION_PER_HOUR", "1")
    monkeypatch.setattr(ask, "run", lambda *a, **k: ask.Answer("PS6 is due Sunday.", status="ok"))
    no_model(monkeypatch)
    at = unlock(owner_app(monkeypatch))
    assert "no caps or hourly limits" in texts(at) and "of $3.00" not in texts(at)
    for _ in range(3):
        _ask(at)
    answers = [t.get("a") for t in at.session_state["chat"]]
    assert answers.count("PS6 is due Sunday.") == 3, answers


def test_checks_and_the_chat_do_not_send_participation_to_everything_else():
    ws = _ws()
    plan = build_plan(ws, "scorer_only")
    rep = {c.name: c for c in checks.report(ws, plan)}
    undated = rep["Graded work with no date in Canvas"]
    assert undated.found == 1 and not any("Participation" in e or "Attendance" in e for e in undated.examples)
    assert rep["Participation and attendance with no date"].found == 2
    assert summary.is_standing_grade is is_standing_grade          # one rule, shared
    r = ask.t_priorities(ask.Context(ws=ws, labels=ws.labels()), {"item": "Class Participation"})
    assert "Everything else" not in str(r.get("list")) and "participation" in str(r.get("list"))


def test_the_course_roster_cites_no_syllabus():
    calls = []

    class Ctx:
        ws = type("W", (), {"courses": {}})()

        def cite_syllabus(self, cid):
            calls.append(cid)

    import inspect
    src = inspect.getsource(ask.t_courses)
    assert "read_syllabus=False, cite=False" in src and "ctx.mark_course(cid)" in src
    assert ask.t_courses(Ctx(), {}) == {"courses": []} and calls == []
