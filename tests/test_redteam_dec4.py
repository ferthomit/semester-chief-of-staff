"""Red-team findings on Dec 4 (live, during the hackathon): the UI ones."""
from __future__ import annotations

import inspect
import tomllib
from pathlib import Path

import pytest

from tests.test_lean import FAKE_KEY, button, has_button, lean_env, new_app, no_model, texts  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _lean(lean_env, monkeypatch):
    no_model(monkeypatch)
    yield


def test_1_the_chat_shows_no_suggested_prompts():
    import app
    at = new_app()
    assert "Try:" not in texts(at) and not hasattr(app, "CHAT_EXAMPLES")
    assert "FIN 520 slides" not in texts(at)                  # demo course names were in the suggestions


def test_2_the_demo_says_these_are_not_your_classes_and_one_click_opens_your_canvas():
    at = new_app()
    assert any("These are not your classes" in i.value for i in at.info)
    assert any("fictional demo student" in m.value for m in at.markdown)   # in the week's title
    button(at, "Use my Canvas").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["source_mode"] == "canvas" and "Connect your Canvas" in texts(at)


def test_4_quick_plan_says_what_it_did_and_what_it_adds():
    at = new_app()                                            # the demo opens on the recorded AI plan
    assert at.session_state["plan"].mode == "agent"
    button(at, "⚡ Quick plan").click().run()
    assert at.session_state["plan"].mode == "scorer_only"
    toasts = " ".join(t.value for t in at.toast)
    assert "Quick plan" in toasts and "what to start first" in toasts and "duplicates merged" in toasts
    assert "only in a syllabus" in toasts                      # after the AI plan: why the midterm is gone
    assert "Same order" not in toasts                          # review: not true after a restored AI plan
    assert "by what to start first, with start-by dates" in texts(at)
    button(at, "⚡ Quick plan").click().run()                  # again: no AI plan before, no syllabus note
    assert "only in a syllabus" not in " ".join(t.value for t in at.toast)
    assert "what to start first" in button(at, "⚡ Quick plan").help


def test_5_light_and_dark_themes_are_both_defined_and_none_is_pinned():
    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text())
    theme = cfg["theme"]
    assert "base" not in theme and "backgroundColor" not in theme and "textColor" not in theme
    for mode in ("light", "dark"):
        assert {"primaryColor", "backgroundColor", "secondaryBackgroundColor", "textColor"} <= set(theme[mode])
    assert theme["dark"]["backgroundColor"] != theme["light"]["backgroundColor"]


def test_6_the_ai_run_shows_one_updating_line_not_every_step():
    import app
    src = inspect.getsource(app.do_agent_run)
    assert 'st.status("The agent is reading your courses…", expanded=False)' in src
    assert "status.update(label=" in src and "so far" in src


# --- The other red-team findings, Dec 4 (Thom: fix the logs; visitors use their own Parley key) ---
PRIVATE = "SECRET course text https://calendar.example.com/private-SECRET.ics"


def _ask(at, q="What's due this week?"):
    at.chat_input(key="chat_in").set_value(q).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_7_a_failing_chat_logs_its_type_and_frames_never_the_message(monkeypatch, capsys):
    from chief import ask
    monkeypatch.setenv("ALLOW_SHARED_AI", "1")
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ask, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(PRIVATE)))
    _ask(new_app())
    log = capsys.readouterr().err
    assert "[semester-chief] ask_run failed: RuntimeError at " in log
    assert "SECRET" not in log and "calendar.example.com" not in log


def test_8_the_apps_key_is_off_for_visitors_by_default(monkeypatch):
    monkeypatch.delenv("ALLOW_SHARED_AI", raising=False)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    at = new_app()
    side = " ".join(c.value for c in at.sidebar.caption)
    assert "on the app's key" not in side and "connect your Parley key" in side


def test_9_on_their_own_parley_key_a_student_has_no_question_limit(monkeypatch):
    from chief import ask
    monkeypatch.delenv("ALLOW_SHARED_AI", raising=False)
    monkeypatch.setenv("ASK_PER_SESSION_PER_HOUR", "1")
    monkeypatch.setattr(ask, "run", lambda *a, **k: ask.Answer("PS6 is due Sunday.", status="ok"))
    at = new_app()
    at.session_state["parley_key"] = "sk-test-not-real"
    at.run()
    for _ in range(3):
        _ask(at)
    answers = [t.get("a") for t in at.session_state["chat"]]
    assert answers.count("PS6 is due Sunday.") == 3, answers
    assert not any("many questions" in str(a) for a in answers)
