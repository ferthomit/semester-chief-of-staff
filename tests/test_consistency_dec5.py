"""Dec 5 consistency review after the quick Dec 4 merges (#20-#27): texts that pointed to a
control that is not on screen, the owner's chat limit, and undated participation (#26) that
Checks and the chat still placed under "Everything else"."""
from __future__ import annotations

import pytest

from chief import ask, checks, replay, summary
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


def test_the_course_roster_cites_no_syllabus_but_marks_the_courses_it_names(lean_env, monkeypatch):
    no_model(monkeypatch)
    ws = new_app().session_state["plan_ws"]
    ctx = ask.Context(ws=ws, labels=ws.labels())
    rows = ask.t_courses(ctx, {})["courses"]
    assert rows and not any(k == "syllabus" for k, _ in ctx.sources)       # no syllabus links crowd the answer
    found = {ask._norm(r["course"]) for r in rows if r["teaching_staff"]["found"]}
    assert found and found <= ctx.courses                                  # no false "not looked up" note
    one = ask.Context(ws=ws, labels=ws.labels())
    cid = next(c for c, lab in ws.labels().items() if lab.startswith("MGT 590"))   # its syllabus names no staff
    ask.t_courses(one, {"course": "MGT 590"})
    assert ("syllabus", cid) not in one.sources and ask._norm(ws.labels()[cid]) in one.courses   # marked by the lookup itself
    two = ask.Context(ws=ws, labels=ws.labels())
    cid = next(c for c, lab in ws.labels().items() if lab.startswith("FIN 520"))
    ask.t_courses(two, {"course": "FIN 520"})
    assert ("syllabus", cid) in two.sources and ask._norm(ws.labels()[cid]) in two.courses


def test_with_the_connectors_switched_off_no_text_points_to_a_missing_button(lean_env, monkeypatch):
    monkeypatch.delenv("ALLOW_SHARED_AI", raising=False)
    monkeypatch.setenv("PUBLIC_CONNECT", "0")                 # the kill switch: no Canvas form, so no 🔑 button
    no_model(monkeypatch)
    at = new_app()
    page = texts(at) + " ".join(str(c.value) for c in at.sidebar.caption)
    assert "Connect to Parley API" not in page and "connect your Canvas in the sidebar first" not in page
    assert "The AI is not available on this server right now." in page


def test_how_it_works_follows_the_parley_switch_and_the_shared_key():
    import app
    doc = (app.ROOT / "docs" / "HOW_IT_WORKS.md").read_text()
    both = app.how_it_works_text(doc, True, True)
    no_parley = app.how_it_works_text(doc, True, False)                   # PUBLIC_OWN_PARLEY=0
    shared = app.how_it_works_text(doc, True, True, True)                 # ALLOW_SHARED_AI=1
    assert "Connect to Parley API" in both and "Connect to Parley API" not in no_parley
    assert "cannot connect a Parley key" in no_parley and "with your own Parley key" not in no_parley
    assert "app's key" in shared and "app's key" not in both
    assert all("<!--" not in t for t in (both, no_parley, shared, app.how_it_works_text(doc, False)))


@pytest.mark.parametrize("pc", ["0", "1"])
def test_the_app_key_limit_message_points_only_to_a_drawn_button(pc, lean_env, monkeypatch):
    replay.CACHE.clear()
    monkeypatch.setenv("PUBLIC_CONNECT", pc)
    monkeypatch.setenv("ALLOW_SHARED_AI", "1")
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_USER_CAP_USD", "0.0001")                  # below one question's cost cap
    monkeypatch.setattr(ask, "run", lambda *a, **k: pytest.fail("over the cap: no model call"))
    no_model(monkeypatch)
    at = new_app()
    _ask(at)
    said = " ".join(str(t.get("a")) for t in at.session_state["chat"])
    assert "Not enough is left" in said and "under your Canvas connection" not in said
    if pc == "0":                                                         # no Canvas form, so no 🔑 button
        assert "Parley" not in said
    else:                                                                 # the demo, Canvas not connected
        assert "connect your Canvas in the sidebar first" in said
