"""Regression tests for the Dec 1 red-team findings on the app (A1-A12): demo edits and the
week, the demo-data editor, rate limits, the demo/Canvas switch, the calendar link, browser
memory across tabs, the setup hand-off and error containment.

The public (lean) app, with the red-team's inputs. No network and no model calls: Canvas and
the calendar are faked, the browser's storage is a fake with the real compare-and-swap rule
(and the real JavaScript is run with node when it is installed).
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from chief import remember
from chief.sources.ics import IcsError
from tests.test_lean import (FAKE_KEY, add_announcement, apply_json, button, has_button,  # noqa: F401 (lean_env:
                             lean_env, new_app, no_model, open_info, scripted, texts,     # the public app)
                             to_my_canvas)
from tests.test_redteam_app import fake_canvas_class, fake_ics

ROOT = Path(__file__).resolve().parents[1]
SECRET = "test-cookie-secret-not-real-0123456789"
TOKEN = "1234~test-token-not-real"
SAVED_WEEK = "Saved. Your week now shows the code-only plan; press AI plan to see what the agent does with it."
DUE_FORMAT = ("Not saved: write the due date like 2026-12-04T04:59:00Z (UTC, years 1970 to 2200), "
              "or leave it empty for no date.")


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    for k in ("FREE_RUNS_PER_SESSION_PER_HOUR", "FREE_RUNS_PER_CLIENT_PER_HOUR", "PUBLIC_CONNECT",
              "SHARED_RUNS_PER_CLIENT_PER_HOUR", *remember._SECRETS):
        monkeypatch.delenv(k, raising=False)
    no_model(monkeypatch)


# --- helpers ----------------------------------------------------------------------------------
def week_tab(at):
    """The week: one page since Dec 2 (no tab bar; the ⓘ window is not part of it)."""
    return next((t for t in at.tabs if t.label == "Your week"), at.main)


def close_info(at):
    """Close the ⓘ window the way the student does: the page then runs again (on_dismiss="rerun")."""
    if any(t.label == "How it works" for t in at.tabs):
        at.session_state["info_open"] = False     # what its on_dismiss callback does
        at.run()
        assert not at.exception, [e.value for e in at.exception]
    return at


def week_text(at) -> str:
    close_info(at)
    wk = week_tab(at)
    return "\n".join([m.value for m in wk.markdown] + [i.value for i in wk.info] + [w.value for w in wk.warning]
                     + [c.value for c in wk.caption]).replace("\\", "")


def snapshot_of(at) -> dict:
    open_info(at)
    return json.loads(next(t for t in at.text_area if t.label == "Snapshot JSON").value)


def raw_json(at, text: str):
    open_info(at)
    next(t for t in at.text_area if t.label == "Snapshot JSON").set_value(text)
    button(at, "Apply JSON").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def pick(at, suffix: str):
    open_info(at)
    sb = at.selectbox(key="edit_pick")
    sb.select_index([i for i, o in enumerate(sb.options) if o.endswith(suffix)][0]).run()
    return at


def edit(at, due=None, title=None):
    open_info(at)
    if title is not None:
        next(t for t in at.text_input if t.label == "Title" and str(t.key).startswith("edit_title")).set_value(title)
    if due is not None:
        next(t for t in at.text_input if t.label == "Due (UTC, ISO)").set_value(due)
    button(at, "Save").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def assignment(snap: dict, name: str) -> dict:
    return next(a for rows in snap["assignments"].values() for a in rows if a.get("name") == name)


def free_hits(data_dir: Path, at) -> int:
    p = data_dir / "ledger.json"
    d = json.loads(p.read_text() or "{}") if p.exists() else {}
    return len((d.get("rate") or {}).get(f"free:session:{at.session_state['sid']}", []))


def errors(at) -> list[str]:
    return [e.value.replace("\\", "") for e in at.error]


class FakeBrowser:
    """One browser's local storage, shared by its tabs. Each tab's component behaves like the
    real one (chief.remember._JS): its code runs again only when its data changes, writes with
    compare-and-swap, and reports what is stored only when the server's copy differs."""
    def __init__(self, value=""):
        self.value = value
        self.reported: dict = {}       # per tab (session): the last value its component reported
        self.data: dict = {}           # per tab: the data its code last ran with

    @staticmethod
    def _tab():
        import streamlit as st
        return st.session_state.get("sid")

    def read(self):
        return self.reported.setdefault(self._tab(), self.value)   # opening a tab: one report

    def mount(self, want, known, expect=None):
        tab = self._tab()
        if self.data.get(tab) == (want, known, expect):
            return
        self.data[tab] = (want, known, expect)
        if isinstance(want, str) and (not isinstance(expect, str) or self.value == expect):
            self.value = want
        if known != self.value:
            self.reported[tab] = self.value


def browser(monkeypatch, saved: dict | None = None) -> FakeBrowser:
    monkeypatch.setenv("COOKIE_SECRET", SECRET)
    b = FakeBrowser(remember.seal(saved) if saved else "")
    monkeypatch.setattr(remember, "read", b.read)
    monkeypatch.setattr(remember, "mount", b.mount)
    return b


def canvas(monkeypatch, cls=None):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", cls or fake_canvas_class())


def connect(at, cal=None, auto_ai=False):
    if at.session_state["source_mode"] != "canvas":
        to_my_canvas(at)                    # the "Your data" radio is behind ⓘ since Dec 2
    if auto_ai:
        at.sidebar.checkbox(key="auto_ai").check().run()   # the AI plan after Connect is opt-in since Dec 1
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value(TOKEN)
    if cal is not None:
        next(t for t in at.sidebar.text_input if t.label.startswith("Calendar link")).set_value(cal)
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


# --- A1: a demo data change shows the new week at once ------------------------------------------
def test_a1_an_edit_shows_the_code_only_week_at_once_without_a_second_rate_limit_hit(lean_env):
    at = new_app()
    assert at.session_state["plan"].usage.get("replayed")             # the untouched student: recorded AI run
    before = free_hits(lean_env, at)
    pick(at, ": Problem Set 6")
    edit(at, due="2026-12-06T04:59:00Z")
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "scorer_only"           # the week is not emptied
    assert any(s.value.replace("\\", "") == SAVED_WEEK for s in at.success)
    assert "Priorities by" in week_text(at) and "Press **AI plan**" not in week_text(at)
    assert free_hits(lean_env, at) == before + 1                     # the Save's own hit only (plan reused)
    ps6 = next(i for i in at.session_state["plan_ws"].items.values() if i.title == "Problem Set 6")
    assert ps6.due_utc.isoformat().startswith("2026-12-06T04:59")    # built from the edited data
    at.run()
    assert at.session_state["plan"] is plan                          # and it stays


@pytest.mark.parametrize("change", ["announcement", "json", "case", "pretend_day"])
def test_a1_every_kind_of_demo_change_keeps_the_week_filled(change):
    at = new_app()
    if change == "announcement":
        add_announcement(at)
        assert any("Added announcement" in s.value and "code\\-only plan" in s.value for s in at.success)
    elif change == "json":
        snap = snapshot_of(at)
        assignment(snap, "Problem Set 6")["name"] = "Problem Set 6 (edited)"
        apply_json(at, snap)
    elif change == "case":
        open_info(at)
        button(at, "Load case").click().run()
        assert at.session_state["demo_now_override"] is not None
    else:
        open_info(at).date_input(key="demo_anchor_input").set_value(date(2026, 12, 4)).run()
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "scorer_only" and not plan.usage.get("replayed")
    assert "Press **AI plan**" not in week_text(at)
    assert not week_tab(at).warning                                   # no rate-limit noise in the week


def test_a1_back_to_the_recorded_day_reopens_the_recorded_ai_run():
    at = new_app()
    open_info(at).date_input(key="demo_anchor_input").set_value(date(2026, 12, 4)).run()
    assert at.session_state["plan"].mode == "scorer_only"
    open_info(at).date_input(key="demo_anchor_input").set_value(date(2026, 12, 3)).run()
    assert at.session_state["plan"].usage.get("replayed")


def test_a1_over_the_limit_the_week_keeps_its_usual_text_and_no_warning(monkeypatch):
    monkeypatch.setenv("FREE_RUNS_PER_SESSION_PER_HOUR", "0")
    at = new_app()
    open_info(at).date_input(key="demo_anchor_input").set_value(date(2026, 12, 4)).run()
    assert at.session_state["plan"] is None
    assert "Press **AI plan**" in week_text(at)
    assert not week_tab(at).warning


# --- A2: the Due field refuses what it cannot store -------------------------------------------
@pytest.mark.parametrize("due", ["4000-12-04T04:59:00Z", "9999-12-31T23:59:59Z", "10000-01-01T00:00:00Z",
                                 "0001-01-01T00:00:00Z", "1969-12-31T23:59:59Z", "2201-01-01T00:00:00Z",
                                 "tomorrow", "12/04/2026", "Dec 5", "9999-12-31"])
def test_a2_a_due_date_it_cannot_read_is_not_saved_and_says_how_to_write_it(due, lean_env):
    at = pick(new_app(), ": Problem Set 6")
    old = assignment(snapshot_of(at), "Problem Set 6")["due_at"]
    hits = free_hits(lean_env, at)
    edit(at, due=due)
    assert DUE_FORMAT in errors(at)
    assert not at.success
    assert assignment(snapshot_of(at), "Problem Set 6")["due_at"] == old      # nothing changed
    assert free_hits(lean_env, at) == hits                                  # refused before the rate limit
    assert at.session_state["plan"].usage.get("replayed")                    # the week is untouched


def test_a2_a_date_alone_is_end_of_that_day_for_the_student_and_empty_is_no_date():
    at = pick(new_app(), ": Problem Set 6")
    edit(at, due="2026-12-04")                                               # Eastern: 11:59 PM = 04:59 UTC next day
    assert assignment(snapshot_of(at), "Problem Set 6")["due_at"] == "2026-12-05T04:59:00Z"
    pick(at, ": Problem Set 6")
    edit(at, due="")
    assert assignment(snapshot_of(at), "Problem Set 6")["due_at"] is None
    assert not at.error


# --- A3: the raw JSON editor speaks plainly -----------------------------------------------------
PLAIN_INVALID = ("Not applied: this is not valid JSON (line {}, column {}). Check the quotes and commas, "
                 "or press Reset to generated demo.")


@pytest.mark.parametrize("text,msg", [
    ("asdkjh2398%^&*()", PLAIN_INVALID.format(1, 1)),
    ('{\n  "profile": {"name": "X"},\n  "courses": [1, 2,,]\n}', PLAIN_INVALID.format(3, 20)),
    ('{“profile”: {“name”: “X”}', PLAIN_INVALID.format(1, 26)),             # curly quotes fixed, still unclosed
    ('{"x": ' + "9" * 5000 + "}", "Not applied: one of the numbers is too long."),
    ('{"a":' * 3000 + "1" + "}" * 3000, "Not applied: the JSON is nested too deeply (the limit is 32 levels)."),
    ('{"a":' * 40 + "1" + "}" * 40, "Not applied: the JSON is nested too deeply (the limit is 32 levels)."),
    ('{"profile": {"name": "x"}, "n": NaN}', "Not applied: NaN and Infinity are not valid JSON. Use a number or null."),
    ('{"n": -Infinity}', "Not applied: NaN and Infinity are not valid JSON. Use a number or null."),
    ('{"profile": {"name": "\\ud800"}}', "Not applied: one of the u escapes is not a valid character."),
])
def test_a3_junk_json_gets_one_plain_sentence_next_to_the_button(text, msg):
    at = raw_json(new_app(), text)
    errs = errors(at)
    assert errs == [msg], errs
    assert not any(w in " ".join(errs) for w in ("Error", "Exceeds", "Expecting", "char "))
    assert at.session_state["plan"].usage.get("replayed")                    # nothing applied


@pytest.mark.parametrize("wrap", [
    lambda s: s.replace('"', "\u201c"),                                      # iPhone smart quotes
    lambda s: "```json\n" + s + "\n```",                                     # pasted from a chat
    lambda s: "\ufeff" + s.replace(", ", ",\u00a0").replace("{", "{\u200b", 3),   # BOM, no-break space, zero-width
])
def test_a3_phone_and_chat_punctuation_is_fixed_and_applied(wrap):
    at = new_app()
    snap = {"profile": {"name": "Casey Paste", "time_zone": "America/New_York"}, "courses": []}
    raw_json(at, wrap(json.dumps(snap)))
    assert not at.error, errors(at)
    assert snapshot_of(at)["profile"]["name"] == "Casey Paste"
    assert any(s.value.startswith("Applied\\.") for s in at.success)


def test_a3_one_tap_on_apply_sends_the_pasted_text_and_the_message_sits_under_the_button():
    at = open_info(new_app())
    area = next(t for t in at.text_area if t.label == "Snapshot JSON")
    apply_btn = button(at, "Apply JSON")
    assert apply_btn.proto.is_form_submitter and area.form_id == apply_btn.form_id   # one form: one tap
    assert has_button(at, "Reset to generated demo") and at.get("download_button")
    raw_json(at, "asdkjh")
    form = next(b for b in at.get("form") if b.proto.form.form_id == area.form_id)
    kinds = [type(n).__name__ for n in form]                                 # in page order
    assert kinds.index("Error") < kinds.index("TextArea")                   # above the 380 px text area


# --- A4: a room on one wifi is not locked out; the wait is said plainly --------------------------
def test_a4_defaults_let_a_room_share_one_address():
    src = (ROOT / "app.py").read_text()
    assert 'env_int("FREE_RUNS_PER_CLIENT_PER_HOUR", 2000)' in src
    assert 'env_int("SHARED_RUNS_PER_CLIENT_PER_HOUR", 100)' in src


def test_a4_the_limit_message_gives_the_wait_and_reset_still_works(monkeypatch):
    monkeypatch.setenv("FREE_RUNS_PER_SESSION_PER_HOUR", "2")
    at = new_app()
    for _ in range(4):
        button(at, "⚡ Quick plan").click().run()
        if at.warning:
            break
    msg = [w.value.replace("\\", "") for w in at.warning]
    assert msg == ["Too many recomputes this hour. Try again in about 60 minutes. Reset to generated demo "
                   "(ⓘ → Demo student) still works."], msg
    open_info(at)
    button(at, "Reset to generated demo").click().run()
    assert not at.warning and at.session_state["plan"].usage.get("replayed")


# --- A5: a Canvas plan never shows under the demo student ---------------------------------------
def test_a5_a_finished_canvas_run_is_dropped_when_the_demo_is_on_screen(monkeypatch):
    canvas(monkeypatch)
    at = connect(new_app())
    canvas_plan, ws = at.session_state["plan"], at.session_state["plan_ws"]
    open_info(at)
    button(at, "Show the demo student").click().run()
    # A run that a click stopped after it finished: kept for its own data only.
    at.session_state["agent_box"] = {"done": (canvas_plan, ws), "for": ("canvas", "an-older-connection")}
    at.run()
    plan = at.session_state["plan"]
    assert plan is not canvas_plan and plan.student_name.startswith("Jordan")
    assert "done" not in at.session_state["agent_box"]


def test_a5_switching_data_forgets_a_finished_run():
    at = new_app()
    at.session_state["agent_box"] = {"done": (at.session_state["plan"], at.session_state["plan_ws"]),
                                     "for": ("demo", at.session_state["snap_ver"])}
    # My Canvas, not connected: the week tab stops early, so only the switch itself can drop it.
    to_my_canvas(at)
    assert "done" not in at.session_state["agent_box"]


def test_a5_a_tap_on_demo_during_the_ai_run_after_connect_never_shows_the_real_plan(monkeypatch):
    """The red-team's race: 'Demo student' is tapped while the AI plan (right after Connect) is in
    its last phase (no Streamlit call), so the finished Canvas plan lands in agent_box."""
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData
    from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx
    from chief.tools import Workspace
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    canvas(monkeypatch)
    holder, fired = {}, []
    real = Workspace.load_syllabus

    def load_syllabus(self, cid, *a, **k):
        at = holder["at"]
        if not fired and at.session_state["source_mode"] == "canvas":
            fired.append(1)                    # what the browser sends when the student taps ⓘ (Dec 2: the
            button(at, "ⓘ").click()           # demo is behind it), which stops this run
            get_script_run_ctx().script_requests.request_rerun(RerunData(widget_states=at._tree.get_widget_states()))
        return real(self, cid, *a, **k)
    monkeypatch.setattr(Workspace, "load_syllabus", load_syllabus)
    at = new_app()
    holder["at"] = at
    connect(at, auto_ai=True)
    assert fired
    button(at, "Show the demo student").click().run()   # ⓘ is open: then Demo student
    assert at.session_state["source_mode"] == "demo"
    plan = at.session_state["plan"]
    assert plan is None or plan.student_name.startswith("Jordan")
    assert "Riley" not in texts(at)


# --- A6: a wrong calendar link can be replaced without Disconnect --------------------------------
def _ics(monkeypatch):
    import chief.sources.ics as ics

    def fetch(url, **kw):
        if "broken" in url:
            raise IcsError("The calendar link answered with an error (HTTP 404).")
        return fake_ics(url)
    monkeypatch.setattr(ics, "fetch_ics", fetch)


@pytest.mark.parametrize("cal,why", [("htps://calendar.google.com/calendar/ical/x/basic.ics", "Only https"),
                                     ("https://calendar.example.com/" + "a" * 2600, "too long"),
                                     ("http://192.168.1.10/cal.ics", "Only https")])
def test_a6_connect_refuses_a_calendar_link_that_cannot_work(monkeypatch, cal, why):
    canvas(monkeypatch)
    _ics(monkeypatch)
    b = browser(monkeypatch)
    at = connect(new_app(), cal=cal)
    assert at.session_state["canvas"] is None and b.value == ""
    err = " ".join(errors(at))
    assert err.startswith("Not connected. Calendar link:") and why in err and "Fix it, or leave it empty" in err
    assert "calendar.google.com" not in err and "a" * 50 not in err          # the link is never repeated
    assert "Calendar link: connected." not in texts(at)


def test_a6_a_broken_link_shows_the_field_again_and_a_new_link_replaces_it(monkeypatch):
    canvas(monkeypatch)
    _ics(monkeypatch)
    b = browser(monkeypatch)
    at = connect(new_app(), cal="https://cal.example.com/broken.ics")
    at.run()
    side = [w.value for w in at.sidebar.warning]
    assert any("Calendar link could not be read" in w for w in side)
    assert "Calendar link: connected." not in [c.value for c in at.sidebar.caption]
    assert any(str(e.label) == "Replace your calendar link" for e in at.sidebar.expander)
    at.sidebar.text_input(key="ics_url_add").set_value("https://cal.example.com/" + "a" * 2600)
    button(at, "Add calendar").click().run()
    assert any("Not added: That link is too long" in w.value for w in at.sidebar.warning)
    assert at.session_state["ics_link"] == "https://cal.example.com/broken.ics"
    at.sidebar.text_input(key="ics_url_add").set_value("https://cal.example.com/good.ics")
    button(at, "Add calendar").click().run()
    assert at.session_state["canvas"] is not None                            # still connected: no Disconnect
    assert at.session_state["ics_link"] == "https://cal.example.com/good.ics"
    assert remember.unseal(b.value)["c"] == "https://cal.example.com/good.ics" and remember.unseal(b.value)["t"] == TOKEN
    assert "Calendar link: connected." in [c.value for c in at.sidebar.caption]
    assert "PERSONAL dentist" in [e.title for e in at.session_state["plan"].calendar]   # the new link is read


def test_a6_a_remembered_link_known_to_be_bad_is_never_called_connected(monkeypatch):
    canvas(monkeypatch)
    _ics(monkeypatch)
    browser(monkeypatch, {"v": 1, "u": "https://canvas.mit.edu", "t": TOKEN,
                          "c": "http://calendar.example.com/x.ics", "s": {}})
    at = new_app()
    assert at.session_state["canvas"] is not None
    assert "Calendar link: connected." not in [c.value for c in at.sidebar.caption]
    assert any("Only https" in w.value for w in at.sidebar.warning)
    assert has_button(at, "Add calendar")


# --- A7: Disconnect in one tab is not undone by another tab --------------------------------------
def test_a7_save_names_in_another_tab_does_not_bring_the_token_back(monkeypatch):
    canvas(monkeypatch)
    b = browser(monkeypatch)                                                  # one browser, two tabs
    tab_a = connect(new_app())
    assert remember.unseal(b.value)["t"] == TOKEN
    tab_b = new_app()                                                        # connects from memory
    assert tab_b.session_state["canvas"] is not None
    button(tab_b, "Disconnect").click().run()
    assert b.value == ""
    cid = tab_a.session_state["canvas_course_rows"][0]["id"]
    tab_a.sidebar.text_input(key=f"short_{cid}").set_value("Mine")
    button(tab_a, "Save names").click().run()
    assert b.value == ""                                                     # Disconnect wins
    tab_a.sidebar.text_input(key="ics_url_add").set_value("https://cal.example.com/late.ics")
    button(tab_a, "Add calendar").click().run()
    assert b.value == ""
    assert new_app().session_state["canvas"] is None                          # the next visit does not reconnect


def test_a7_without_another_tab_names_and_calendar_are_still_remembered(monkeypatch):
    canvas(monkeypatch)
    b = browser(monkeypatch)
    at = connect(new_app())
    cid = at.session_state["canvas_course_rows"][0]["id"]
    at.sidebar.text_input(key=f"short_{cid}").set_value("Mine")
    button(at, "Save names").click().run()
    at.sidebar.text_input(key=f"short_{cid}").set_value("Mine2")
    button(at, "Save names").click().run()
    saved = remember.unseal(b.value)
    assert saved["t"] == TOKEN and saved["s"][str(cid)] == "Mine2"


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a7_the_browser_code_writes_only_if_storage_still_holds_what_the_server_expects(tmp_path):
    (tmp_path / "comp.mjs").write_text(remember._JS)
    (tmp_path / "run.mjs").write_text("""
import f from "./comp.mjs";
const KEY = %s, store = new Map();
globalThis.window = {localStorage: {getItem: k => store.has(k) ? store.get(k) : null,
                                    setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k)}};
const out = [];
for (const [init, data] of JSON.parse(process.argv[2])) {
  store.clear(); if (init) store.set(KEY, init);
  let reported = null;
  f({data, setStateValue: (name, v) => { reported = v; }});
  out.push([store.get(KEY) ?? "", reported]);
}
console.log(JSON.stringify(out));
""" % json.dumps(remember.STORAGE_KEY))
    cases = [["", {"want": "V1", "known": "V1", "expect": None}],          # Connect: always
             ["V1", {"want": "V2", "known": "V2", "expect": "V1"}],        # Save names, nothing else changed
             ["", {"want": "V2", "known": "V2", "expect": "V1"}],          # another tab disconnected
             ["V9", {"want": "V2", "known": "V2", "expect": "V1"}],        # another tab stored something else
             ["V9", {"want": "", "known": "", "expect": None}],            # Disconnect: always
             ["V1", {"want": None, "known": "V1", "expect": None}]]        # nothing to store
    res = subprocess.run(["node", str(tmp_path / "run.mjs"), json.dumps(cases)], capture_output=True,
                         text=True, timeout=30, cwd=tmp_path)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == [["V1", None], ["V2", None], ["", ""], ["V9", "V9"], ["", None], ["V1", None]]


# --- A8: the setup prompt wraps on a phone; the footer says where the button works ---------------
def test_a8_setup_prompt_wraps_and_the_footer_is_honest_about_phones():
    at = new_app()
    block = next(c for c in at.sidebar.code if "docs/YOUR_CLAUDE.md" in c.value)
    assert block.proto.wrap_lines is True
    foot = [c.value for c in at.caption if c.value.startswith("Useful? Keep it")]
    assert foot == ["Useful? Keep it in your own Claude: the button opens the Claude desktop app on your laptop "
                    "(on a phone, open this page on your laptop later)."]
    assert "the sidebar has the prompt to copy" not in texts(at)


# --- A9: one calendar file in the session, not one per plan --------------------------------------
def test_a9_old_calendar_files_are_dropped():
    at = new_app()
    for _ in range(6):
        button(at, "⚡ Quick plan").click().run()
    keys = [k for k in at.session_state if str(k).startswith("ics_text_")]
    assert keys == ["ics_text_" + at.session_state["plan"].plan_id]
    assert "BEGIN:VCALENDAR" in at.session_state[keys[0]]


# --- A10: Save edits one row; an empty announcement is refused -----------------------------------
def test_a10_save_renames_only_the_row_on_screen_when_ids_repeat():
    at = new_app()
    snap = snapshot_of(at)
    cid = next(k for k, rows in snap["assignments"].items() if any(a.get("name") == "Problem Set 6" for a in rows))
    src = assignment(snap, "Problem Set 6")
    dup = copy.deepcopy(src)
    dup["name"] = "PS6 copy"
    snap["assignments"][cid].append(dup)
    apply_json(at, snap)
    pick(at, ": Problem Set 6")
    edit(at, title="Renamed")
    rows = [a["name"] for a in snapshot_of(at)["assignments"][cid] if a.get("id") == src["id"]]
    assert rows == ["Renamed", "PS6 copy"]


def test_a10_an_announcement_with_no_title_and_no_message_is_refused(lean_env):
    at = new_app()
    n = len(snapshot_of(at)["announcements"])
    hits = free_hits(lean_env, at)
    next(t for t in at.text_input if t.label == "Title" and not str(t.key or "").startswith("edit_")).set_value("  ")
    next(t for t in at.text_area if t.label == "Message (HTML allowed)").set_value("")
    button(at, "Add").click().run()
    assert errors(at) == ["Not added: write a title or a message."]
    assert len(snapshot_of(at)["announcements"]) == n and free_hits(lean_env, at) == hits


# --- A11: the pretend-day picker says it resets edits --------------------------------------------
def test_a11_the_pretend_day_says_a_new_day_resets_your_edits():
    at = new_app()
    w = open_info(at).date_input(key="demo_anchor_input")
    assert "A new day regenerates the demo student; your edits are reset." in w.help


# --- A12: failures are contained and logged without their message; rerun/stop pass through ------
PRIVATE = "https://calendar.example.com/private-SECRET-0123.ics"


def test_a12_a_failing_tab_logs_its_type_and_frames_but_never_the_message(monkeypatch, capsys):
    from chief import render
    monkeypatch.setattr(render, "subject", lambda plan: (_ for _ in ()).throw(RuntimeError(PRIVATE)))
    at = new_app()
    assert any(e.value == "This tab could not be shown (RuntimeError)." for e in week_tab(at).error)
    log = capsys.readouterr().err
    line = next(ln for ln in log.splitlines() if ln.startswith("[semester-chief] tab_priorities failed: RuntimeError at "))
    assert "tests/test_dec1_app.py:" in line and re.search(r"app\.py:\d+:email_section", line)
    assert "SECRET" not in log and "calendar.example.com" not in log


def test_a12_steps_outside_the_tabs_fail_with_the_same_friendly_message(monkeypatch, capsys):
    monkeypatch.setattr(remember, "read", lambda: (_ for _ in ()).throw(RuntimeError(PRIVATE)))
    at = new_app()                                                           # no Streamlit error page
    assert "This browser's saved connection could not be read (RuntimeError)." in errors(at)
    assert at.session_state["plan"].usage.get("replayed")                    # the week still shows
    assert "SECRET" not in capsys.readouterr().err


def test_a12_a_failing_ai_run_after_connect_keeps_the_quick_week(monkeypatch):
    import chief.agent as agent
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setattr(agent, "run_agent", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(PRIVATE)))
    canvas(monkeypatch)
    at = connect(new_app(), auto_ai=True)
    assert "The AI plan could not be made (RuntimeError)." in [e.value for e in week_tab(at).error]
    assert at.session_state["plan"].mode == "scorer_only" and "auto_ai_pending" not in at.session_state


def test_a12_rerun_and_stop_are_never_caught():
    from streamlit.runtime.scriptrunner_utils.exceptions import RerunException, StopException
    assert not issubclass(RerunException, Exception) and not issubclass(StopException, Exception)


@pytest.mark.parametrize("signal", ["rerun", "stop"])
def test_a12_st_rerun_and_st_stop_inside_a_tab_still_work(monkeypatch, signal, capsys):
    import streamlit as st
    from chief import render
    real, calls = render.subject, []

    def subject(plan):
        calls.append(1)
        if len(calls) == 1:
            st.rerun() if signal == "rerun" else st.stop()
        return real(plan)
    monkeypatch.setattr(render, "subject", subject)
    at = new_app()
    assert not any("could not be shown" in e for e in errors(at))
    assert len(calls) == (2 if signal == "rerun" else 1)                     # rerun: the page ran again
    assert "failed:" not in capsys.readouterr().err
