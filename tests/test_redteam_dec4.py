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
