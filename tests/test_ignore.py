"""Past-due work with no submission on Canvas asks "Submitted? Yes / No" (Dec 4; was "Ignore", Dec 2):
Yes takes it off the plan and the "missing" line; No keeps it overdue and stops asking; "Restore"
brings it back; with Remember me, the browser keeps both lists with the connection (ids only,
encrypted like the token). Canvas always wins: submitted or graded work never asks."""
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


def overdue_buttons(at, answer="yes"):
    return [b for b in at.button if f"_{answer}_" in str(b.key or "")
            and str(b.key).split("_", 1)[0] in ("week", "rest")]


def key_id(b):
    return str(b.key).split("_", 2)[2]


def ranked_ids(at):
    return {r.item.id for r in at.session_state["plan_ws"].ranked}


def test_ignore_takes_overdue_work_off_the_plan_and_restore_brings_it_back():
    at = new_app()                                               # the demo student
    btns = overdue_buttons(at)
    assert btns, "the demo has overdue work"
    iid = key_id(btns[0])
    assert iid in ranked_ids(at)
    btns[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert iid not in ranked_ids(at)
    assert not any(ln.item_id == iid for ln in at.session_state["plan"].week.past)   # not in the missing line
    assert any(str(e.label) == "Submitted (1)" for e in at.expander)
    button(at, "Restore").click().run()
    assert iid in ranked_ids(at) and not any(str(e.label).startswith("Submitted (") for e in at.expander)


def test_only_overdue_lines_can_be_ignored():
    at = new_app()
    ids = {key_id(b) for b in overdue_buttons(at)}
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
    iid = key_id(btns[0])
    btns[0].click().run()
    assert remember.unseal(browser.value)["x"] == [iid]
    assert TOKEN not in browser.value and iid not in browser.value        # encrypted

    at = new_app(demo=False)                                     # next visit, same browser
    assert at.session_state["canvas"] is not None
    assert iid not in ranked_ids(at)
    assert any(str(e.label) == "Submitted (1)" for e in at.expander)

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
    iid = key_id(btn)
    btn.click().run()
    assert iid not in ranked_ids(at) and browser.value == ""


def test_the_missing_count_drops_with_each_yes(monkeypatch):
    import re
    _canvas(monkeypatch)
    at = _connect(monkeypatch, FakeBrowser(""))

    def count():
        m = re.search(r"Past due, no submission on Canvas \((\d+)\)", texts(at))
        return int(m.group(1)) if m else 0

    n = count()
    assert n >= 1 and len(overdue_buttons(at)) == n               # every missing line can be ignored
    for k in range(1, min(n, 3) + 1):
        overdue_buttons(at)[0].click().run()
        assert not at.exception, [e.value for e in at.exception]
        assert count() == n - k


def test_no_keeps_it_overdue_and_stops_asking():
    at = new_app()
    btn = overdue_buttons(at, "no")[0]
    iid = key_id(btn)
    btn.click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert iid in ranked_ids(at)                                    # still on the plan, still overdue
    assert iid in at.session_state["not_submitted"]["demo"]
    keys = {str(b.key) for b in at.button}
    assert not any(k.endswith(f"_yes_{iid}") or k.endswith(f"_no_{iid}") for k in keys)   # asked once
    now = next(b for b in at.button if str(b.key).endswith(f"_now_{iid}"))
    now.click().run()                                               # handed in later
    assert iid not in ranked_ids(at) and iid not in at.session_state["not_submitted"]["demo"]


def test_a_deadline_moved_later_forgets_the_yes():
    from datetime import datetime, timedelta, timezone
    from chief.checkin import submitted_answer_applies
    from chief.models import Item
    now = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
    past = Item(id="a", course_id=1, course_name="C", title="Hackathon", kind="assignment", source="canvas",
                due_utc=now - timedelta(days=1))
    assert submitted_answer_applies(past, now)
    past.due_utc = now + timedelta(days=3)                          # the teacher extended it
    assert not submitted_answer_applies(past, now)


def test_the_browser_remembers_no_answers(monkeypatch):
    _canvas(monkeypatch)
    browser = FakeBrowser("")
    at = _connect(monkeypatch, browser)
    btn = overdue_buttons(at, "no")[0]
    iid = key_id(btn)
    btn.click().run()
    assert remember.unseal(browser.value)["n"] == [iid]
    at = new_app(demo=False)
    assert iid in at.session_state["not_submitted"]["canvas"]
