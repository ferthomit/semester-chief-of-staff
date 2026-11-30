"""The app as the product owner described it (Nov 27): Priorities / Calendar / Make it
automatic / Under the hood, check-ins, your own deadlines, owner mode and the email
allow-list. AppTest on the fictional demo student (and a fake Canvas); no network, no
paid calls, the ledger in a temp dir.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from chief.sources.base import DemoSource
from chief.synth import make_semester

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app.py")
PASSCODE = "test-only-passcode-0123"          # fictional, 12+ characters


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    for k in ("SHARED_LLM_API_KEY", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "CANVAS_URL",
              "CANVAS_TOKEN", "OWNER_PASSCODE", "OWNER_LLM_API_KEY", "OWNER_EMAILS"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "data"


def new_app() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def button(at, prefix):
    for b in at.button:
        if str(b.label).startswith(prefix):
            return b
    raise KeyError(prefix)


def has_button(at, prefix) -> bool:
    return any(str(b.label).startswith(prefix) for b in at.button)


def plain(s: str) -> str:
    """Markdown text with the app's escaping removed (md() escapes : . - ( ) and more)."""
    return str(s).replace("\\", "")


def texts(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                     + [s.value for s in at.success] + [e.value for e in at.error]
                     + [i.value for i in at.info] + [w.value for w in at.warning])


def entry_titles(at) -> list[str]:
    return [e.ranked.item.title for e in at.session_state["plan"].entries]


def check_in(at, text: str) -> AppTest:
    at.text_input(key="checkin_text").set_value(text)
    button(at, "Check in").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def all_text_input_labels(at) -> list[str]:
    return [str(t.label) for t in at.text_input] + [str(t.label) for t in at.sidebar.text_input]


RECIPIENT_WORDS = re.compile(r"\b(to|recipients?|address(es)?|send to|e-?mail address)\b", re.I)


def assert_no_recipient_field(at) -> None:
    """No text box anywhere could take an email address to send to."""
    labels = all_text_input_labels(at) + [str(t.label) for t in at.text_area]
    assert labels
    for label in labels:
        assert not RECIPIENT_WORDS.search(label), label


# ---------------------------------------------------------------------------
def test_app_loads_with_the_four_tabs_and_under_the_hood_subtabs():
    at = new_app()
    labels = [t.label for t in at.tabs]
    assert labels[:4] == ["Priorities", "Calendar", "Make it automatic", "Under the hood"]
    for sub in ("Trace", "Evals", "Demo data", "How it works"):
        assert sub in labels
    assert has_button(at, "Reset to generated demo")                 # Demo data renders
    assert has_button(at, "Run the free (code-only) evals now")      # Evals renders
    assert any("The problem" in m.value for m in at.markdown)        # How it works renders


def test_quick_plan_shows_the_week_in_the_weekly_plan_format():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception
    md = [m.value for m in at.markdown]
    assert any(m.startswith("**Priorities by ") for m in md) and "**Important, not urgent**" in md
    assert "Problem Set 6" in entry_titles(at)
    assert any("Problem Set 6" in plain(e.label) for e in at.expander)     # one line, details on tap


def test_check_in_done_moves_it_out_of_do_now_and_undo_brings_it_back():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    assert "Problem Set 6" in entry_titles(at)
    check_in(at, "done with problem set 6")
    assert "Problem Set 6" not in entry_titles(at)
    assert any("Marked done: Problem Set 6" in plain(s.value) for s in at.success)
    # A new plan keeps it out (the check-in lasts for the session).
    button(at, "⚡ Quick plan").click().run()
    assert "Problem Set 6" not in entry_titles(at)
    # The Calendar tab no longer lists it either.
    assert not any("Problem Set 6" in m.value and "deadline" in m.value for m in at.markdown)
    undo = next(b for b in at.button if b.label == "Undo")
    undo.click().run()
    assert "Problem Set 6" in entry_titles(at)


def test_check_in_that_could_be_several_items_asks_which():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    check_in(at, "submitted hw 7")
    assert any("Which one?" in plain(i.value) for i in at.info)
    choices = [b for b in at.button if str(b.label).startswith("Done: Homework 7")]
    assert len(choices) == 2
    choices[0].click().run()
    done = at.session_state["done_ids"]
    assert len(done) == 1                                            # only the one picked
    picked = next(iter(done))
    assert picked not in [e.ranked.item.id for e in at.session_state["plan"].entries]
    assert not [b for b in at.button if str(b.label).startswith("Done: Homework 7")]


def test_check_in_sets_your_own_deadline_and_the_calendar_shows_it():
    at = new_app()
    check_in(at, "essay draft by Friday 5pm")
    assert any("Added your own deadline: Essay draft" in plain(s.value) for s in at.success)
    cal = [m.value for m in at.markdown if "your deadline" in m.value]
    assert cal and any("Essay draft" in v for v in cal)
    own = at.session_state["own_deadlines"]
    assert len(own) == 1 and own[0]["title"] == "Essay draft"


def test_calendar_form_adds_your_own_deadline():
    at = new_app()
    what = next(t for t in at.text_input if t.label == "What")
    what.set_value("Read chapter 4")
    button(at, "Add deadline").click().run()
    assert not at.exception
    assert any("Read chapter 4" in m.value and "your deadline" in m.value for m in at.markdown)
    assert any("Added your own deadline: Read chapter 4" in plain(s.value) for s in at.success)
    rm = next(b for b in at.button if b.label == "Remove")
    rm.click().run()
    assert at.session_state["own_deadlines"] == []


def test_check_in_never_accepts_a_past_time_or_gibberish():
    at = new_app()
    check_in(at, "blah blah")
    assert any("two kinds of check-in" in plain(i.value) for i in at.info)
    check_in(at, "outline by yesterday")
    assert at.session_state["own_deadlines"] == []


def test_make_it_automatic_shows_a_cron_and_the_workflow():
    at = new_app()
    at.text_input(key="sched_text").set_value("email me my priorities every Sunday at 6pm").run()
    assert not at.exception
    assert any("Every Sunday at 6:00 PM" in plain(s.value) for s in at.success)
    assert any("`0 23 * * 0`" in m.value for m in at.markdown)       # America/New_York, Nov-Mar
    yaml_blocks = [c.value for c in at.code if c.language == "yaml"]
    assert yaml_blocks and 'cron: "0 23 * * 0"' in yaml_blocks[0]
    assert "permissions:\n  contents: read" in yaml_blocks[0]
    prompt = [c.value for c in at.code if c.language == "text"]
    assert prompt and "--private" in prompt[0]


def test_make_it_automatic_refuses_what_a_weekly_cron_cannot_do():
    at = new_app()
    at.text_input(key="sched_text").set_value("every other month").run()
    assert any("couldn't read a weekly schedule" in plain(w.value) for w in at.warning)
    assert not [c for c in at.code if c.language == "yaml"]


def test_owner_panel_hidden_unless_a_long_passcode_is_configured(monkeypatch):
    at = new_app()
    assert "Owner passcode" not in all_text_input_labels(at)
    monkeypatch.setenv("OWNER_PASSCODE", "short")
    at = new_app()
    assert "Owner passcode" not in all_text_input_labels(at)


def test_wrong_owner_passcode_is_refused_and_the_right_one_enables_owner_mode(monkeypatch):
    monkeypatch.setenv("OWNER_PASSCODE", PASSCODE)
    monkeypatch.setenv("OWNER_LLM_API_KEY", "test-owner-key-not-real")
    at = new_app()
    box = next(t for t in at.sidebar.text_input if t.label == "Owner passcode")
    box.set_value("wrong-passcode-123456")
    next(b for b in at.sidebar.button if b.label == "Unlock").click().run()
    assert at.session_state["owner"] is False
    assert any("Wrong passcode" in plain(e.value) for e in at.sidebar.error)
    assert at.session_state["owner_pass"] == ""                      # never kept in the session
    box = next(t for t in at.sidebar.text_input if t.label == "Owner passcode")
    box.set_value(PASSCODE)
    next(b for b in at.sidebar.button if b.label == "Unlock").click().run()
    assert at.session_state["owner"] is True
    assert at.session_state["owner_pass"] == ""
    assert at.session_state["llm_mode"] == "owner"
    assert "Owner key" in at.sidebar.radio[1].options
    assert not button(at, "✨ AI plan").disabled                     # the owner key is usable
    next(b for b in at.sidebar.button if b.label == "Lock owner mode").click().run()
    assert at.session_state["owner"] is False
    assert at.session_state["llm_mode"] == "own"


def test_owner_passcode_attempts_are_rate_limited(monkeypatch):
    monkeypatch.setenv("OWNER_PASSCODE", PASSCODE)
    monkeypatch.setenv("OWNER_TRIES_PER_SESSION_PER_HOUR", "2")
    at = new_app()
    for _ in range(2):
        next(t for t in at.sidebar.text_input if t.label == "Owner passcode").set_value("nope-nope-nope-1")
        next(b for b in at.sidebar.button if b.label == "Unlock").click().run()
    next(t for t in at.sidebar.text_input if t.label == "Owner passcode").set_value(PASSCODE)
    next(b for b in at.sidebar.button if b.label == "Unlock").click().run()
    assert at.session_state["owner"] is False                       # even the right one, once limited
    assert any("Too many attempts" in plain(e.value) for e in at.sidebar.error)


def test_demo_links_are_not_clickable_and_no_free_text_recipient():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    text = texts(at)
    assert "](https://canvas.example.edu" not in text and "](http" not in text.replace(
        "](https://github.com/", "")
    assert_no_recipient_field(at)
    assert any("demo: goes to the outbox" in m.value for m in at.markdown)


# --------------------------------------------------------------------------- live Canvas (fake)
def fake_canvas_class(email="riley@example.edu"):
    class FakeCanvas(DemoSource):
        kind = "canvas"

        def __init__(self, url, token, **kw):
            snap = make_semester(seed=7)
            snap["profile"] = {"id": 1, "name": "Riley Student", "primary_email": email,
                               "time_zone": "America/New_York"}
            super().__init__(snap)
            self.request_log = []

        def reset_request_budget(self):
            pass

        def personal_ics(self):
            return None
    return FakeCanvas


def connect(at) -> AppTest:
    at.sidebar.radio[0].set_value("My Canvas").run()
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("fake-token")
    next(b for b in at.sidebar.button if b.label == "Connect").click().run()   # a form: sent with the click
    assert at.session_state["canvas"] is not None
    return at


def smtp_env(monkeypatch):
    for k, v in (("SMTP_HOST", "smtp.example.com"), ("SMTP_USER", "sender@example.com"),
                 ("SMTP_PASSWORD", "not-a-real-password"), ("SMTP_FROM", "sender@example.com")):
        monkeypatch.setenv(k, v)


def test_live_canvas_links_are_clickable_but_email_needs_the_allow_list(monkeypatch):
    import chief.mailer as mailer
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    smtp_env(monkeypatch)
    sent = []
    monkeypatch.setattr(mailer, "send", lambda *a, **k: sent.append((a, k)) or "<id@example.com>")
    at = connect(new_app())
    button(at, "⚡ Quick plan").click().run()
    assert "](https://canvas.example.edu" in texts(at)                # live data: real links
    assert not any(b.label == "Send" for b in at.button)             # not on the allow-list
    assert any("only emails its owner's addresses" in c.value for c in at.caption)
    assert sent == []


def test_allow_listed_canvas_address_can_send_once_with_the_ics_attached(monkeypatch):
    import chief.mailer as mailer
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class("riley@example.edu"))
    monkeypatch.setenv("OWNER_EMAILS", "riley@example.edu, other@example.com")
    smtp_env(monkeypatch)
    sent = []
    monkeypatch.setattr(mailer, "send", lambda *a, **k: sent.append((a, k)) or "<id@example.com>")
    at = connect(new_app())
    button(at, "⚡ Quick plan").click().run()
    pid = at.session_state["plan"].plan_id
    at.checkbox(key=f"confirm_{pid}_0").check().run()
    at.button(key=f"send_{pid}").click().run()
    assert len(sent) == 1
    args, kwargs = sent[0]
    assert args[0] == "riley@example.edu"
    atts = kwargs.get("attachments") or []
    assert atts and atts[0][0] == "deadlines.ics" and b"BEGIN:VCALENDAR" in atts[0][1]
    assert at.button(key=f"send_{pid}").disabled


def test_owner_mode_picks_the_recipient_from_the_allow_list_only(monkeypatch):
    import chief.mailer as mailer
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class("stranger@example.org"))
    monkeypatch.setenv("OWNER_PASSCODE", PASSCODE)
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com,owner.two@example.edu,not-an-address")
    smtp_env(monkeypatch)
    sent = []
    monkeypatch.setattr(mailer, "send", lambda *a, **k: sent.append((a, k)) or "<id@example.com>")
    at = new_app()
    next(t for t in at.sidebar.text_input if t.label == "Owner passcode").set_value(PASSCODE)
    next(b for b in at.sidebar.button if b.label == "Unlock").click().run()
    connect(at)
    button(at, "⚡ Quick plan").click().run()
    pid = at.session_state["plan"].plan_id
    to = at.selectbox(key=f"to_{pid}")
    assert list(to.options) == ["owner@example.com", "owner.two@example.edu"]
    assert_no_recipient_field(at)
    to.set_value("owner.two@example.edu").run()
    at.checkbox(key=f"confirm_{pid}_0").check().run()
    at.button(key=f"send_{pid}").click().run()
    assert [a[0] for a, _ in sent] == ["owner.two@example.edu"]



def test_owner_can_email_the_demo_plan_to_an_allowlisted_address(monkeypatch):
    """Owner mode sends the DEMO plan for real, but only to an allow-listed address."""
    import chief.mailer as mailer
    monkeypatch.setenv("OWNER_PASSCODE", PASSCODE)
    monkeypatch.setenv("OWNER_EMAILS", "owner@example.com")
    smtp_env(monkeypatch)
    sent = []
    monkeypatch.setattr(mailer, "send", lambda *a, **k: sent.append((a, k)) or "<id@example.com>")
    at = new_app()
    next(t for t in at.sidebar.text_input if t.label == "Owner passcode").set_value(PASSCODE)
    next(b for b in at.sidebar.button if b.label == "Unlock").click().run()
    button(at, "⚡ Quick plan").click().run()          # demo data
    pid = at.session_state["plan"].plan_id
    assert list(at.selectbox(key=f"to_{pid}").options) == ["owner@example.com"]
    assert_no_recipient_field(at)
    at.checkbox(key=f"confirm_{pid}_0").check().run()
    at.button(key=f"send_{pid}").click().run()
    assert [a[0] for a, _ in sent] == ["owner@example.com"]
    assert not at.session_state["outbox"]               # really sent, not the demo outbox
    assert not at.exception
