"""Dec 6 (Thom): the email box drafts a weekly priorities email for the student to finish in
their own words and send from their own email app. Nothing is sent; no AI writes it."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import unquote

from chief import mailer, summary, weekmail
from chief.summary import Line, Week
from tests.test_lean import button, lean_env, new_app, no_model  # noqa: F401

NOW = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)


def _week():
    return Week(urgent_title="Priorities by Mon 12/14",
                urgent=[Line("a", "FIN 556: Problem Set 6 – Thu 12/10, 1pm", ""),
                        Line("b", "FIN 520: Case write-up – Fri 12/11", "")],
                important=[Line("c", "FIN 531: Final project – Fri 12/18", "")],
                exams=["FIN 556 Final exam Tue 12/15 (9am)"])


def test_the_draft_follows_the_template_and_leaves_the_words_to_the_student():
    subject, body = weekmail.draft(_week(), "Thom", NOW, "America/New_York")
    assert subject == "My priorities this week (Dec 7–14)"         # the same 8 days as "Priorities by Mon 12/14"
    lines = body.splitlines()
    assert lines[0] == "Hi [name]," and lines[-2:] == ["Best,", "Thom"]
    assert "• FIN 556: Problem Set 6 – Thu 12/10, 1pm: [where I am, what is left]" in lines
    assert "Also on my radar:" in lines and "Exams coming up:" in lines
    assert body.index("My key priorities") < body.index("Also on my radar") < body.index("Exams coming up")


def test_an_empty_week_still_gives_a_starting_point():
    subject, body = weekmail.draft(Week("Priorities by Mon 12/14", [], [], []), "", NOW, "America/New_York")
    assert "Nothing is due this week" in body and body.endswith("[your name]")


def test_a_plan_that_failed_never_gives_an_all_clear():
    _, body = weekmail.draft(None, "Thom", NOW, "America/New_York")    # agent._finish's fallback: week=None
    assert "Nothing is due" not in body and "may be incomplete" in body


def test_courses_that_did_not_load_never_give_an_all_clear():
    empty = Week("Priorities by Mon 12/14", [], [], [], incomplete=True)
    _, body = weekmail.draft(empty, "Thom", NOW, "America/New_York")
    assert "Nothing is due" not in body and "may be incomplete" in body
    some = _week()
    some.incomplete = True
    _, body = weekmail.draft(some, "Thom", NOW, "America/New_York")
    assert "may be incomplete" in body.split("My key priorities this week:", 1)[1].split("•", 1)[0]


def test_every_important_line_the_page_shows_is_in_the_email():
    important = [Line(str(i), f"FIN 5{i}0: Project {i} – Fri 12/{18 + i}", "") for i in range(1, 4)]
    important.insert(3, Line("x", "FIN 556 DFE: Final exam – Tue 12/22, 9am", ""))
    important.append(Line("y", "CS 576 ADL: Final exam – Wed 12/23", ""))
    exams = [f"EX{i} Final exam Mon 12/{14 + i}" for i in range(summary.MAX_EXAMS)]
    w = Week("Priorities by Mon 12/14", [], important, exams=exams)   # exams under Important are not in week.exams
    _, body = weekmail.draft(w, "Thom", NOW, "America/New_York")
    assert "FIN 556 DFE: Final exam" in body and "CS 576 ADL: Final exam" in body
    assert all(f"• {e}" in body for e in exams)                       # every exam the page lists


def test_canvas_text_is_defanged_like_every_other_email():
    w = Week("Priorities by Mon 12/14", [Line("a", "FIN 556: PS 9 (submit at canvas-mit.edu.evil.example/pay or ta@evil.example) – Thu", "")],
             [], exams=["Final at evil.example/exam"])
    _, body = weekmail.draft(w, "Thom", NOW, "America/New_York")
    assert "evil[.]example/pay" in body and "ta@evil" not in body and "evil[.]example/exam" in body
    assert "evil.example" not in body


def test_the_mailto_link_has_no_recipient_is_bounded_and_carries_no_extra_headers():
    url = weekmail.mailto("Hi & bye?bcc=x@evil.test", "x\n" * 2000 + "&cc=y@evil.test")
    assert url.startswith("mailto:?subject=Hi%20%26%20bye%3Fbcc%3Dx%40evil.test&body=")
    assert url.count("?") == 1 and url.count("&") == 1 and "&bcc" not in url and "&cc" not in url
    assert len(url) <= weekmail.MAILTO_MAX and unquote(url).endswith("paste the rest from the page]")
    _, long_body = weekmail.draft(_week(), "Thom", NOW, "America/New_York")
    long_body = long_body.replace("Hope you are well.", "Hope you are well. " + "Lots to say. " * 200)
    cut = unquote(weekmail.mailto("s", long_body))
    assert cut.endswith("[…cut here: paste the rest from the page]\n\nBest,\nThom")        # the sign-off stays
    assert len(weekmail.mailto("s", long_body)) <= weekmail.MAILTO_MAX
    huge_name = weekmail.mailto(*weekmail.draft(None, "Ä" * 400, NOW, "America/New_York"))
    assert len(huge_name) <= weekmail.MAILTO_MAX                                 # a pasted profile name cannot break the cap
    assert len(weekmail.mailto("Ä" * 300, "x")) <= weekmail.MAILTO_MAX         # nor a long subject
    short = weekmail.mailto("s", "Hi,\n• FIN 556 – Thu")
    assert unquote(short.split("&body=", 1)[1]) == "Hi,\n• FIN 556 – Thu"      # short bodies are whole


def test_the_box_is_on_the_page_opens_the_draft_in_your_email_app_and_sends_nothing(lean_env, monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent email")))
    no_model(monkeypatch)
    at = new_app()
    assert "📧 Weekly email: your priorities, in your words" in [str(e.label) for e in at.expander]
    preview = next(c.value for c in at.code if str(c.value).startswith("Subject: My priorities this week"))
    assert "\n\nHi [name]," in preview and preview.rstrip().endswith("Jordan")   # the demo student's name
    link = next(b for b in at.get("link_button") if str(b.label) == "Open in my email app")
    url = link.proto.url
    assert url.startswith("mailto:?subject=My%20priorities") and "Hi%20%5Bname%5D" in url
    assert not any("To" in str(t.label) for t in at.text_input)     # never a recipient typed into the app
    assert at.session_state["outbox"] == []
