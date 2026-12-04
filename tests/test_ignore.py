"""Overdue work the student gives up for good (Dec 2, Alexandre): "Ignore" takes it off the plan
and the "missing" line; "Restore" brings it back; with Remember me, the browser keeps the list
with the connection (ids only, encrypted like the token)."""
from __future__ import annotations

import pytest

from chief import remember
from tests.test_lean import button, lean_env, new_app, no_model, texts  # noqa: F401 (lean_env: the public app)
from tests.test_remember import FakeBrowser, TOKEN, _canvas, _token_field

SECRET = "test-remember-secret-not-real-0123456789"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in remember._SECRETS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("REMEMBER_SECRET", SECRET)
    no_model(monkeypatch)


def overdue_buttons(at):
    return [b for b in at.button if str(b.key or "").startswith("ignore_")]


def ranked_ids(at):
    return {r.item.id for r in at.session_state["plan_ws"].ranked}


def test_ignore_takes_overdue_work_off_the_plan_and_restore_brings_it_back():
    at = new_app()                                               # the demo student
    btns = overdue_buttons(at)
    assert btns, "the demo has overdue work"
    iid = str(btns[0].key)[len("ignore_"):]
    assert iid in ranked_ids(at)
    btns[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert iid not in ranked_ids(at)
    assert not any(ln.item_id == iid for ln in at.session_state["plan"].week.past)   # not in the missing line
    assert any(str(e.label) == "Ignored (1)" for e in at.expander)
    button(at, "Restore").click().run()
    assert iid in ranked_ids(at) and not any(str(e.label).startswith("Ignored (") for e in at.expander)


def test_only_overdue_lines_can_be_ignored():
    at = new_app()
    ids = {str(b.key)[len("ignore_"):] for b in overdue_buttons(at)}
    buckets = {r.item.id: r.bucket for r in at.session_state["plan_ws"].ranked}
    assert ids and all(buckets[i] == "overdue" for i in ids)


def _connect(monkeypatch, browser):
    monkeypatch.setattr(remember, "read", browser.read)
    monkeypatch.setattr(remember, "mount", browser.mount)
    at = new_app(demo=False)
    _token_field(at).set_value(TOKEN)
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_the_browser_remembers_what_was_ignored_and_disconnect_forgets_it(monkeypatch):
    _canvas(monkeypatch)
    browser = FakeBrowser("")
    at = _connect(monkeypatch, browser)
    btns = overdue_buttons(at)
    assert btns, "the fake Canvas has overdue work"
    iid = str(btns[0].key)[len("ignore_"):]
    btns[0].click().run()
    assert remember.unseal(browser.value)["x"] == [iid]
    assert TOKEN not in browser.value and iid not in browser.value        # encrypted

    at = new_app(demo=False)                                     # next visit, same browser
    assert at.session_state["canvas"] is not None
    assert iid not in ranked_ids(at)
    assert any(str(e.label) == "Ignored (1)" for e in at.expander)

    button(at, "Disconnect").click().run()
    assert browser.value == "" and not at.session_state["ignored"].get("canvas")


def test_without_remember_me_the_list_lasts_for_the_session_only(monkeypatch):
    _canvas(monkeypatch)
    browser = FakeBrowser("")
    monkeypatch.setattr(remember, "read", browser.read)
    monkeypatch.setattr(remember, "mount", browser.mount)
    at = new_app(demo=False)
    _token_field(at).set_value(TOKEN)
    next(c for c in at.sidebar.checkbox if c.label == "Remember me on this browser").uncheck()
    button(at, "Connect").click().run()
    btn = overdue_buttons(at)[0]
    iid = str(btn.key)[len("ignore_"):]
    btn.click().run()
    assert iid not in ranked_ids(at) and browser.value == ""


def test_the_missing_count_drops_with_each_ignore(monkeypatch):
    import re
    _canvas(monkeypatch)
    at = _connect(monkeypatch, FakeBrowser(""))

    def count():
        m = re.search(r"Canvas marks (\d+) past deadline", texts(at))
        return int(m.group(1)) if m else 0

    n = count()
    assert n >= 1 and len(overdue_buttons(at)) == n               # every missing line can be ignored
    for k in range(1, min(n, 3) + 1):
        overdue_buttons(at)[0].click().run()
        assert not at.exception, [e.value for e in at.exception]
        assert count() == n - k
