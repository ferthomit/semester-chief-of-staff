"""Dec 6 (Thom): the email box drafts a weekly priorities email for the student to finish in
their own words and send from their own email app. Nothing is sent; no AI writes it."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import unquote

from chief import mailer, weekmail
from chief.summary import Line, Week
from tests.test_lean import button, lean_env, new_app, no_model  # noqa: F401

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)


def _week():
    return Week(urgent_title="Priorities by Sun 12/13",
                urgent=[Line("a", "FIN 556: Problem Set 6 – Thu 12/10, 1pm", ""),
                        Line("b", "FIN 520: Case write-up – Fri 12/11", "")],
                important=[Line("c", "FIN 531: Final project – Fri 12/18", "")],
                exams=["FIN 556 Final exam Tue 12/15 (9am)"])


def test_the_draft_follows_the_template_and_leaves_the_words_to_the_student():
    subject, body = weekmail.draft(_week(), "Thom", NOW, "America/New_York")
    assert subject == "My priorities this week (Dec 7–13)"
    lines = body.splitlines()
    assert lines[0] == "Hi [name]," and lines[-2:] == ["Best,", "Thom"]
    assert "• FIN 556: Problem Set 6 – Thu 12/10, 1pm: [where I am, what is left]" in lines
    assert "Also on my radar:" in lines and "Exams coming up:" in lines
    assert body.index("My key priorities") < body.index("Also on my radar") < body.index("Exams coming up")


def test_an_empty_week_still_gives_a_starting_point():
    subject, body = weekmail.draft(None, "", NOW, "America/New_York")
    assert "Nothing is due this week" in body and body.endswith("[your name]")


def test_the_mailto_link_is_bounded_and_carries_no_extra_headers():
    url = weekmail.mailto("a@example.com?bcc=x@evil.test", "Hi & bye", "x\n" * 2000)
    assert url.startswith("mailto:a@example.combccx@evil.test?subject=Hi%20%26%20bye&body=")
    assert url.count("?") == 1 and "&bcc" not in url
    assert len(unquote(url.split("&body=", 1)[1])) < weekmail.MAILTO_MAX + 60


def test_the_box_is_on_the_page_keeps_edits_and_sends_nothing(lean_env, monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent email")))
    no_model(monkeypatch)
    at = new_app()
    assert "📧 Weekly email: your priorities, in your words" in [str(e.label) for e in at.expander]
    box = at.text_area(key="wm_body")
    assert box.value.startswith("Hi [name],") and box.value.rstrip().endswith("Jordan")
    box.set_value("Hi Ana,\n\nMy own words.\n\nBest,\nJordan").run()
    button(at, "⚡ Quick plan").click().run()                      # a new plan does not overwrite what I wrote
    assert at.text_area(key="wm_body").value.startswith("Hi Ana,")
    button(at, "↺ Start again from this week").click().run()
    assert at.text_area(key="wm_body").value.startswith("Hi [name],")
    assert at.session_state["outbox"] == []
