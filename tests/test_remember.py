"""Paste the Canvas token once (Thom, Nov 29: "It should be a once-and-for-all thing until the
token expires"): Enter connects, and the browser remembers the connection, encrypted, until the
token expires or the student disconnects. The server stores nothing."""
from __future__ import annotations

import time

import pytest

from chief import remember
from chief.sources.base import SourceError, TokenRejected
from tests.test_lean import button, has_button, lean_env, new_app, no_model, texts  # noqa: F401 (lean_env: the public app)
from tests.test_redteam_app import fake_canvas_class

SECRET = "test-cookie-secret-not-real-0123456789"
TOKEN = "1234~test-token-not-real"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    for k in remember._SECRETS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("COOKIE_SECRET", SECRET)


# --- the sealed cookie --------------------------------------------------------------------
def test_the_cookie_holds_no_readable_token_and_only_this_server_can_open_it(monkeypatch):
    value = remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN, "c": "", "s": {}})
    assert value and TOKEN not in value and "canvas.mit.edu" not in value
    assert remember.unseal(value)["t"] == TOKEN
    tampered = value[:-6] + ("A" if value[-6] != "A" else "B") + value[-5:]
    assert remember.unseal(tampered) is None
    monkeypatch.setenv("COOKIE_SECRET", "another-server-secret-0123456789")
    assert remember.unseal(value) is None                       # another key: nothing


def test_the_cookie_expires_with_the_longest_token_mit_allows(monkeypatch):
    value = remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN})
    later = time.time() + remember.COOKIE_DAYS * 86400 + 60
    monkeypatch.setattr(time, "time", lambda: later)
    assert remember.unseal(value) is None


def test_no_server_secret_means_nothing_is_remembered(monkeypatch):
    monkeypatch.delenv("COOKIE_SECRET")
    assert not remember.available() and remember.seal({"u": "x", "t": TOKEN}) is None


def test_the_cookie_script_cannot_be_broken_out_of():
    js = remember.cookie_script('abc"</script><script>alert(1)')
    assert "alert" not in js and "Max-Age=0" in js               # anything odd: delete, never inject
    ok = remember.cookie_script("gAAAA-_=")
    assert "cos_canvas=gAAAA-_=" in ok and "Secure" in ok and "SameSite=Strict" in ok
    assert js.count("<script>") == 1 and ok.count("<script>") == 1


# --- the app --------------------------------------------------------------------------------
def _canvas(monkeypatch, cls=None):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", cls or fake_canvas_class())
    no_model(monkeypatch)


def _browser_sends(monkeypatch, value):
    monkeypatch.setattr(remember, "request_cookie", lambda name=remember.COOKIE: value)


def _token_field(at):
    return next(t for t in at.sidebar.text_input if t.label == "Canvas access token")


def test_enter_in_the_token_field_connects(monkeypatch):
    _canvas(monkeypatch)
    at = new_app()
    next(r for r in at.sidebar.radio if r.label == "Your data").set_value("My Canvas").run()
    connect = button(at, "Connect")
    assert connect.proto.is_form_submitter                      # Enter submits a form; a click sends the paste
    assert _token_field(at).form_id == connect.form_id


def test_connect_remembers_the_connection_on_this_browser(monkeypatch):
    _canvas(monkeypatch)
    at = new_app()
    next(r for r in at.sidebar.radio if r.label == "Your data").set_value("My Canvas").run()
    _token_field(at).set_value(TOKEN)
    next(t for t in at.sidebar.text_input if t.label.startswith("Calendar link")).set_value("https://cal.example.com/x.ics")
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["cookie_op"] == "set"
    saved = remember.unseal(at.session_state["cookie_value"])
    assert saved["t"] == TOKEN and saved["c"] == "https://cal.example.com/x.ics"
    assert TOKEN not in at.session_state["cookie_value"]
    assert "remembered on this browser" in texts(at)


def test_a_returning_browser_sees_its_week_without_pasting_anything(monkeypatch):
    _canvas(monkeypatch)
    ids = [c["id"] for c in fake_canvas_class()("u", "t").courses()]
    _browser_sends(monkeypatch, remember.seal({"v": 1, "u": "https://canvas.mit.edu", "t": TOKEN,
                                               "c": "https://cal.example.com/x.ics", "s": {str(ids[0]): "MyName"}}))
    at = new_app()
    assert at.session_state["source_mode"] == "canvas"          # opens on My Canvas, not the demo
    assert at.session_state["canvas"] is not None               # connected by itself
    assert at.session_state["plan"] is not None                 # and the week is built
    assert at.session_state["ics_link"] == "https://cal.example.com/x.ics"
    assert at.session_state["short_names"] == {ids[0]: "MyName"}
    assert "Riley" in texts(at)


def test_an_expired_token_is_forgotten_and_the_student_is_told(monkeypatch):
    def rejected(*a, **k):
        raise TokenRejected("Canvas rejected the token (expired, revoked, or for a different school?).")
    _canvas(monkeypatch, rejected)
    _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app()
    assert at.session_state["canvas"] is None and at.session_state["cookie_op"] == "clear"
    assert "no longer works" in texts(at)
    assert any(t.label == "Canvas access token" for t in at.sidebar.text_input)
    assert not has_button(at, "Connect with my saved token")
    at.run()
    assert "no longer works" not in texts(at)                   # tried once per visit


def test_canvas_down_keeps_the_saved_token_and_offers_one_click(monkeypatch):
    calls = []

    def down(*a, **k):
        calls.append(1)
        raise SourceError("Could not reach canvas.mit.edu (timed out). Try again in a minute.")
    _canvas(monkeypatch, down)
    _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app()
    assert len(calls) == 1 and "Could not reach" in " ".join(e.value for e in at.sidebar.error)
    assert "cookie_op" not in at.session_state or at.session_state["cookie_op"] != "clear"   # kept
    button(at, "Connect with my saved token").click().run()
    assert len(calls) == 2


def test_disconnect_forgets_it_on_this_browser(monkeypatch):
    _canvas(monkeypatch)
    _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app()
    assert at.session_state["canvas"] is not None
    button(at, "Disconnect").click().run()
    assert at.session_state["canvas"] is None and at.session_state["cookie_op"] == "clear"
    at.run()                                                    # the browser still sends the old cookie
    assert at.session_state["canvas"] is None                   # until the reload: never reconnects


def test_an_unreadable_cookie_is_deleted_and_the_demo_opens(monkeypatch):
    _canvas(monkeypatch)
    _browser_sends(monkeypatch, "gAAAAA-not-a-real-cookie")
    at = new_app()
    assert at.session_state["source_mode"] == "demo" and at.session_state["cookie_op"] == "clear"


def test_short_names_and_a_late_calendar_link_are_remembered_too(monkeypatch):
    _canvas(monkeypatch)
    _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app()
    cid = at.session_state["canvas_course_rows"][0]["id"]
    at.sidebar.text_input(key="ics_url_add").set_value("https://cal.example.com/late.ics")
    button(at, "Add calendar").click().run()
    at.sidebar.text_input(key=f"short_{cid}").set_value("Mine")
    button(at, "Save names").click().run()
    saved = remember.unseal(at.session_state["cookie_value"])
    assert saved["c"] == "https://cal.example.com/late.ics" and saved["s"][str(cid)] == "Mine"
    assert saved["t"] == TOKEN
