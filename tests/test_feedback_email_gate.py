"""Classmate feedback, Dec 4 (Critical): "Email connection shown in video is not showing up on app".

The video records the email approval gate on the demo student. On a student's own Canvas the
public app sends no email, and the gate used to be simply absent. Now a short line says where
it is and why; still no Send button, no preview and no outbox for live data.
"""
from __future__ import annotations

from chief import mailer
from tests.test_lean import button, lean_env, new_app, no_model, to_my_canvas  # noqa: F401 (lean_env)


def expander_labels(at) -> list[str]:
    return [str(e.label) for e in at.expander]


def test_own_canvas_says_where_the_email_gate_is_and_sends_nothing(monkeypatch):
    import chief.sources.canvas_live as cl
    from tests.test_redteam_app import fake_canvas_class
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent real email")))
    no_model(monkeypatch)
    at = to_my_canvas(new_app())
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("test-token-not-real")
    button(at, "Connect").click().run()
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception, [e.value for e in at.exception]
    labels = expander_labels(at)
    # Dec 6: the weekly email draft (you send it yourself) replaced the "shown on the demo student only" line.
    assert "📧 Weekly email: your priorities, in your words" in labels, labels
    assert not any("Email this plan" in lab for lab in labels)          # no gate for live data
    assert not any(str(b.label) == "Send" for b in at.button)
    page = " ".join(str(c.value) for c in at.caption)
    assert "never emails your own Canvas data" in page and "demo student" in page
    assert at.session_state["outbox"] == []


def test_demo_student_keeps_the_real_gate(monkeypatch):
    no_model(monkeypatch)
    at = new_app()
    labels = expander_labels(at)
    assert "📧 Email this plan (approval gate)" in labels
    assert "📧 Weekly email: your priorities, in your words" in labels
