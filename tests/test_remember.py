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
    later = time.time() + remember.MAX_DAYS * 86400 + 60
    monkeypatch.setattr(time, "time", lambda: later)
    assert remember.unseal(value) is None


def test_no_server_secret_means_nothing_is_remembered(monkeypatch):
    monkeypatch.delenv("COOKIE_SECRET")
    assert not remember.available() and remember.seal({"u": "x", "t": TOKEN}) is None


def test_the_browser_side_never_loops_and_survives_blocked_storage():
    js = remember._JS
    assert "if (known !== saved) setStateValue" in js           # reports only what the server lacks
    assert "catch (e)" in js and "localStorage" in js and "cookie" not in js


# --- the app --------------------------------------------------------------------------------
def _canvas(monkeypatch, cls=None):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", cls or fake_canvas_class())
    no_model(monkeypatch)


class FakeBrowser:
    """The student's browser storage, as chief.remember.mount sees it."""
    def __init__(self, value=""):
        self.value = value

    def read(self):
        return self.value

    def mount(self, want, known, expect=None):
        if isinstance(want, str) and (not isinstance(expect, str) or self.value == expect):
            self.value = want                                   # like the real JS: compare-and-swap


def _browser_sends(monkeypatch, value):
    browser = FakeBrowser(value)
    monkeypatch.setattr(remember, "read", browser.read)
    monkeypatch.setattr(remember, "mount", browser.mount)
    return browser


def _token_field(at):
    return next(t for t in at.sidebar.text_input if t.label == "Canvas access token")


def test_enter_in_the_token_field_connects(monkeypatch):
    _canvas(monkeypatch)
    at = new_app(demo=False)
    connect = button(at, "Connect")
    assert connect.proto.is_form_submitter                      # Enter submits a form; a click sends the paste
    assert _token_field(at).form_id == connect.form_id


def test_connect_remembers_the_connection_on_this_browser(monkeypatch):
    _canvas(monkeypatch)
    browser = _browser_sends(monkeypatch, "")                   # a first visit: nothing stored
    at = new_app(demo=False)
    assert at.session_state["source_mode"] == "canvas"         # the app opens on My Canvas (Dec 2)
    _token_field(at).set_value(TOKEN)
    next(t for t in at.sidebar.text_input if t.label.startswith("Calendar link")).set_value("https://cal.example.com/x.ics")
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saved = remember.unseal(browser.value)
    assert saved["t"] == TOKEN and saved["c"] == "https://cal.example.com/x.ics"
    assert TOKEN not in browser.value                           # the browser holds no readable token
    assert "remembered on this browser" in texts(at)


def test_a_returning_browser_sees_its_week_without_pasting_anything(monkeypatch):
    _canvas(monkeypatch)
    ids = [c["id"] for c in fake_canvas_class()("u", "t").courses()]
    _browser_sends(monkeypatch, remember.seal({"v": 1, "u": "https://canvas.mit.edu", "t": TOKEN,
                                               "c": "https://cal.example.com/x.ics", "s": {str(ids[0]): "MyName"}}))
    at = new_app(demo=False)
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
    browser = _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app(demo=False)
    assert at.session_state["canvas"] is None and browser.value == ""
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
    browser = _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app(demo=False)
    assert len(calls) == 1 and "Could not reach" in " ".join(e.value for e in at.sidebar.error)
    assert remember.unseal(browser.value)["t"] == TOKEN         # kept
    button(at, "Connect with my saved token").click().run()
    assert len(calls) == 2


def test_disconnect_forgets_it_on_this_browser(monkeypatch):
    _canvas(monkeypatch)
    browser = _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app(demo=False)
    assert at.session_state["canvas"] is not None
    button(at, "Disconnect").click().run()
    assert at.session_state["canvas"] is None and browser.value == ""
    at.run()
    assert at.session_state["canvas"] is None                   # never reconnects by itself


def test_an_unreadable_value_is_deleted_and_the_connect_form_opens(monkeypatch):
    _canvas(monkeypatch)
    browser = _browser_sends(monkeypatch, "gAAAAA-not-a-real-value")
    at = new_app(demo=False)
    assert at.session_state["canvas"] is None and browser.value == ""
    assert "Canvas access token" in [str(t.label) for t in at.sidebar.text_input]


def test_without_a_browser_answer_the_app_waits_on_the_connect_form(monkeypatch):
    _canvas(monkeypatch)                                        # AppTest runs no JavaScript: the real mount
    at = new_app(demo=False)
    assert at.session_state["source_mode"] == "canvas" and at.session_state["canvas"] is None
    assert not at.exception


def test_short_names_and_a_late_calendar_link_are_remembered_too(monkeypatch):
    _canvas(monkeypatch)
    browser = _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app(demo=False)
    cid = at.session_state["canvas_course_rows"][0]["id"]
    at.sidebar.text_input(key="ics_url_add").set_value("https://cal.example.com/late.ics")
    button(at, "Add calendar").click().run()
    at.sidebar.text_input(key=f"short_{cid}").set_value("Mine")
    button(at, "Save names").click().run()
    saved = remember.unseal(browser.value)
    assert saved["c"] == "https://cal.example.com/late.ics" and saved["s"][str(cid)] == "Mine"
    assert saved["t"] == TOKEN


def test_a_new_connection_reaches_the_browser_before_the_slow_work(monkeypatch):
    """Dec 2 (Thom: "it asks for my token again"): the save used to be sent at the END of the run
    after Connect, i.e. after Canvas loading and the AI plan; a student who left or whose phone
    slept in that minute was never remembered. It is now sent at the start of that run."""
    _canvas(monkeypatch)
    browser = _browser_sends(monkeypatch, "")
    events = []
    real_mount = browser.mount

    def mount(want, known, expect=None):
        events.append(("mount", want))
        real_mount(want, known, expect)
    monkeypatch.setattr(remember, "mount", mount)
    import chief.tools as tools
    real_load = tools.Workspace.load_assignments

    def load(self, cid):
        events.append(("canvas", cid))
        return real_load(self, cid)
    monkeypatch.setattr(tools.Workspace, "load_assignments", load)
    at = new_app(demo=False)
    _token_field(at).set_value(TOKEN)
    events.clear()
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    saves = [i for i, (kind, want) in enumerate(events) if kind == "mount" and isinstance(want, str) and want]
    loads = [i for i, (kind, _) in enumerate(events) if kind == "canvas"]
    assert saves and loads, events
    assert saves[0] < loads[0], events                          # sent before the plan loads Canvas
    assert remember.unseal(browser.value)["t"] == TOKEN


# --- Dec 1 security review (Alexandre's fork) ---------------------------------------------
def test_unticking_remember_me_stores_nothing_and_deletes_an_older_value(monkeypatch):
    """A shared computer: the next person must not open the student's courses."""
    _canvas(monkeypatch)
    browser = _browser_sends(monkeypatch, "")
    at = new_app(demo=False)
    _token_field(at).set_value(TOKEN)
    next(c for c in at.sidebar.checkbox if c.label == "Remember me on this browser").uncheck()
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["canvas"] is not None              # connected for this tab
    assert browser.value == ""                                  # nothing kept on the browser
    assert "remembered on this browser" not in texts(at)


def test_remember_me_is_ticked_by_default_so_the_paste_once_path_is_unchanged(monkeypatch):
    _canvas(monkeypatch)
    at = new_app(demo=False)
    box = next(c for c in at.sidebar.checkbox if c.label == "Remember me on this browser")
    assert box.value is True and box.form_id == button(at, "Connect").form_id


def test_ninety_days_count_from_the_paste_not_from_the_last_visit(monkeypatch):
    """Re-sealing on every visit must not keep a copied value alive forever."""
    pasted = time.time() - (remember.MAX_DAYS - 1) * 86400
    first = remember.unseal(remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN, "i": int(pasted)}))
    assert first is not None
    resealed = remember.seal(first)                             # what a visit does
    later = time.time() + 2 * 86400
    monkeypatch.setattr(time, "time", lambda: later)
    assert remember.unseal(resealed) is None


def test_a_returning_visit_keeps_the_first_paste_time(monkeypatch):
    _canvas(monkeypatch)
    pasted = int(time.time()) - 10 * 86400
    browser = _browser_sends(monkeypatch, remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN, "i": pasted}))
    at = new_app(demo=False)
    assert at.session_state["canvas"] is not None
    assert remember.unseal(browser.value)["i"] == pasted


def test_a_dedicated_secret_comes_first(monkeypatch):
    value = remember.seal({"u": "https://canvas.mit.edu", "t": TOKEN})   # COOKIE_SECRET only
    monkeypatch.setenv("REMEMBER_SECRET", "a-dedicated-remember-secret-0123456789")
    assert remember.unseal(value) is None                       # REMEMBER_SECRET is now the key
    assert remember.unseal(remember.seal({"u": "x", "t": TOKEN}))["t"] == TOKEN


# --- the demo student on a browser that remembers Canvas (Thom, Dec 3: "I am not able to use the demo data") ---
def test_a_demo_link_shows_the_demo_on_a_browser_that_remembers_canvas(monkeypatch):
    _canvas(monkeypatch)
    _browser_sends(monkeypatch, remember.seal({"v": 1, "u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app(demo=True)                                      # the link says ?demo
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["source_mode"] == "demo"
    assert "fictional demo student" in texts(at)
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "agent"             # the recorded AI run, at no cost
    assert at.session_state["canvas"] is not None                # the connection is kept...
    button(at, "← Back to my Canvas").click().run()              # ...for one click back
    assert at.session_state["source_mode"] == "canvas" and "Riley" in texts(at)


def test_a_connected_student_opens_the_demo_from_the_sidebar_and_comes_back(monkeypatch):
    _canvas(monkeypatch)
    _browser_sends(monkeypatch, remember.seal({"v": 1, "u": "https://canvas.mit.edu", "t": TOKEN}))
    at = new_app(demo=False)
    assert at.session_state["source_mode"] == "canvas" and "Riley" in texts(at)
    side = next(b for b in at.sidebar.button if b.label == "👀 Show the demo student")
    side.click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["source_mode"] == "demo" and "fictional demo student" in texts(at)
    assert at.session_state["plan"] is not None and "Riley" not in texts(at)
    at.run()
    assert at.session_state["source_mode"] == "demo"              # stays on the demo
    button(at, "← Back to my Canvas").click().run()
    assert at.session_state["source_mode"] == "canvas" and "Riley" in texts(at)
