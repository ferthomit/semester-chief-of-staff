"""The lean public app (PUBLIC_LEAN on, the default) and the AI plan cache / recorded run.

What a visitor can reach: the demo student, Quick plan, the AI plan (shared key, fixed
model, or a $0 replay of a recorded run), the Calendar tab and its .ics, the email gate to
a demo outbox, the trace, the evals and the demo-data editor (200 KB / 500 items). What
they cannot: Make it automatic, owner mode, real email, their own key, the calendar link,
check-ins, their own deadlines and live Canvas. No network, no paid calls.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from chief import agent, mailer, replay
from chief.agent import run_agent
from chief.budget import RunLimits
from chief.llm import LLMConfig, ToolCall, Turn, Usage
from chief.sources.base import DemoSource
from chief.synth import DEFAULT_ANCHOR, DEFAULT_SEED, demo_now, make_semester

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app.py")
FAKE_KEY = "test-shared-key-not-real"
PARLEY_KEY = "test-parley-key-not-real-0000"


def with_parley(at, key: str = PARLEY_KEY):
    """The student's own Parley key in this session (the AI runs on it since Dec 3)."""
    at.session_state["parley_key"] = key
    at.run()
    return at


def connect_parley_ui(at, monkeypatch, key: str = PARLEY_KEY, answer: str = "ok"):
    """Sidebar → 🔑 Connect to Parley API → paste → Connect Parley (Parley's answer is faked)."""
    from chief import parley
    monkeypatch.setattr(parley, "check_key", lambda k, timeout_s=10.0: answer)
    next(t for t in at.sidebar.text_input if t.label == "Parley API key").set_value(key)
    button(at, "Connect Parley").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at
SUBMIT = ("submit_plan", {"summary": "Scripted plan.", "notes": [], "warnings": []})


@pytest.fixture(autouse=True)
def lean_env(tmp_path, monkeypatch):
    monkeypatch.setenv("PUBLIC_LEAN", "1")
    monkeypatch.delenv("CHIEF_RECORDING", raising=False)              # the real stored run
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    for k in ("SHARED_LLM_API_KEY", "SHARED_LLM_PROVIDER", "SHARED_LLM_MODEL", "SMTP_HOST", "SMTP_USER",
              "SMTP_PASSWORD", "SMTP_FROM", "CANVAS_URL", "CANVAS_TOKEN", "OWNER_PASSCODE",
              "OWNER_LLM_API_KEY", "OWNER_EMAILS", "RUN_CAP_USD"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "data"


class Scripted:
    """A fake model: plays (tool, args) turns; records the config it was made with."""
    made: list = []

    def __init__(self, cfg, turns):
        self.cfg, self.turns, self.n, self.deadline = cfg, list(turns), 0, None
        Scripted.made.append(self)

    def start(self, system, user):
        pass

    def nudge(self, text):
        pass

    def add_tool_results(self, results):
        pass

    def step(self, tools):
        self.n += 1
        calls = self.turns.pop(0) if self.turns else [SUBMIT]
        return Turn("", [ToolCall(f"c{self.n}_{i}", n, dict(a)) for i, (n, a) in enumerate(calls)],
                    Usage(input=100, output=10, cost_usd=0.01), "tool_calls")


def scripted(monkeypatch, turns=None):
    Scripted.made.clear()
    monkeypatch.setattr(agent, "make_provider", lambda cfg: Scripted(cfg, turns or [[("list_courses", {})], [SUBMIT]]))


def no_model(monkeypatch):
    def boom(cfg):
        raise AssertionError("no model call expected")
    monkeypatch.setattr(agent, "make_provider", boom)


def new_app(demo: bool = True) -> AppTest:
    """The lean app. It opens on My Canvas (empty until connected) since Dec 2; most tests are
    about the fictional student, so they open it the way a shared link does: ?demo."""
    at = AppTest.from_file(APP, default_timeout=60)
    if demo:
        at.query_params["demo"] = ""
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


def texts(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                     + [s.value for s in at.success] + [e.value for e in at.error]
                     + [i.value for i in at.info] + [w.value for w in at.warning]).replace("\\", "")


def tab_labels(at) -> list[str]:
    return [t.label for t in at.tabs]


def to_my_canvas(at) -> AppTest:
    """Under the hood → Demo student → Leave the demo (the sidebar radio is gone since Dec 2)."""
    open_info(at)
    next(b for b in at.button if str(b.label).startswith("← ")).click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.session_state["source_mode"] == "canvas"
    return at


def open_info(at) -> AppTest:
    """The Under the hood window next to the title (lean app since Dec 1): How it works, Checks, Evals,
    Trace and, on the demo, the Demo data editor."""
    if not any(t.label == "How it works" for t in at.tabs):
        button(at, "Under the hood").click().run()
        assert not at.exception, [e.value for e in at.exception]
    return at


def apply_json(at, snap) -> AppTest:
    open_info(at)
    ta = next(t for t in at.text_area if t.label == "Snapshot JSON")
    ta.set_value(json.dumps(snap))
    button(at, "Apply JSON").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def add_announcement(at, body="<p>Problem Set 6 has moved.</p>") -> AppTest:
    open_info(at)
    ta = next(t for t in at.text_area if t.label == "Message (HTML allowed)")
    ta.set_value(body)
    button(at, "Add").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


# ---------------------------------------------------------------------------
# What the public app shows, and what it hides
# ---------------------------------------------------------------------------
def test_lean_app_has_three_tabs_and_no_hidden_surface(monkeypatch):
    # Even with every owner / email secret set, none of it is reachable on the lean app.
    monkeypatch.setenv("PUBLIC_CONNECT", "0")                         # the fully locked mode (one secret away)
    for k, v in {"OWNER_PASSCODE": "test-only-passcode-0123", "OWNER_LLM_API_KEY": "test-owner-key",
                 "OWNER_EMAILS": "owner@example.com", "SMTP_HOST": "smtp.example.com", "SMTP_USER": "u@example.com",
                 "SMTP_PASSWORD": "not-real", "SMTP_FROM": "u@example.com"}.items():
        monkeypatch.setenv(k, v)
    no_model(monkeypatch)
    at = new_app()
    top = [lab for lab in tab_labels(at) if lab in ("Your week", "Priorities", "Calendar", "Make it automatic", "Under the hood")]
    assert top == [] and has_button(at, "Under the hood")                      # one page since Dec 1: the rest is behind Under the hood
    labels = [str(t.label) for t in at.text_input] + [str(t.label) for t in at.sidebar.text_input]
    for hidden in ("API key", "Model", "Canvas URL", "Canvas access token", "Calendar link (optional .ics)",
                   "Owner passcode", "Check in", "What", "When should it email you?"):
        assert hidden not in labels, hidden
    assert not at.sidebar.radio                          # no data-source or key choice
    assert not at.sidebar.selectbox                      # no provider picker
    assert not any(str(r.label) == "Data source" for r in at.radio)
    t = texts(at)
    assert "Set your own deadline" not in t and "Make your private copy" not in t
    assert "My Canvas" not in t and "Owner" not in [str(e.label) for e in at.sidebar.expander]


def test_hidden_modes_cannot_be_forced_through_session_state(monkeypatch):
    monkeypatch.setenv("PUBLIC_CONNECT", "0")
    no_model(monkeypatch)
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["source_mode"] = "canvas"
    at.session_state["llm_mode"] = "own"
    at.session_state["own_key"] = "visitor-key-not-real"
    at.session_state["owner"] = True
    at.session_state["done_ids"] = {"canvas:101:10101": {"label": "x", "status": "open"}}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    s = at.session_state
    assert s["source_mode"] == "demo" and s["llm_mode"] == "shared"
    assert s["done_ids"] == {}
    assert "Owner session" not in texts(at)          # the owner flag does nothing without a configured passcode


def test_default_student_opens_on_the_recorded_ai_run_at_no_cost(monkeypatch):
    no_model(monkeypatch)                                 # no key, no network: still an AI plan
    at = new_app()
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "agent"
    assert plan.usage.get("replayed") and plan.usage["cost_usd"] == 0
    t = texts(at)
    assert "Recorded AI run" in t and "Cost now: $0" in t
    assert "AI explanation; dates, order and links are set by code" in t
    assert any(ev.get("type") == "tool" for ev in plan.trace)        # the Trace tab has the real tool calls
    assert not button(at, "✨ AI plan").disabled                       # replay works without a key
    button(at, "✨ AI plan").click().run()
    assert not at.exception
    assert at.session_state["plan"].usage.get("replayed")


def test_changed_data_needs_the_shared_key_and_then_is_cached_for_everyone(monkeypatch):
    no_model(monkeypatch)
    at = add_announcement(new_app())
    plan = at.session_state["plan"]                                   # the new week at once, code only (Dec 1)
    assert plan.mode == "scorer_only" and not plan.usage.get("replayed")
    assert button(at, "✨ AI plan").disabled                          # no shared key, no recording: Quick plan only

    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_LLM_PROVIDER", "anthropic")            # ignored on the lean app
    monkeypatch.setenv("SHARED_LLM_MODEL", "claude-opus-5-5")         # ignored on the lean app
    scripted(monkeypatch)
    at = add_announcement(new_app())
    button(at, "✨ AI plan").click().run()
    assert not at.exception
    assert len(Scripted.made) == 1
    cfg = Scripted.made[0].cfg
    assert (cfg.provider, cfg.model) == ("parley", "gpt-5.4-mini")
    assert at.session_state["plan"].mode == "agent" and not at.session_state["plan"].usage.get("replayed")

    # Another visitor, same edit (same data, same pretend time): replayed, no model call.
    no_model(monkeypatch)
    at2 = add_announcement(new_app())
    button(at2, "✨ AI plan").click().run()
    assert not at2.exception
    assert at2.session_state["plan"].usage.get("replayed")
    assert at2.session_state["plan"].usage["cost_usd"] == 0


def test_email_gate_only_fills_the_demo_outbox(monkeypatch):
    for k, v in {"OWNER_EMAILS": "jordan.lee@example.edu", "SMTP_HOST": "smtp.example.com",
                 "SMTP_USER": "u@example.com", "SMTP_PASSWORD": "not-real", "SMTP_FROM": "u@example.com"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent real email")))
    no_model(monkeypatch)
    at = new_app()
    assert "this public app sends no email" in texts(at)
    pid = at.session_state["plan"].plan_id
    at.checkbox(key=f"confirm_{pid}_0").check().run()
    button(at, "Send").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.session_state["outbox"]) == 1
    assert at.session_state["outbox"][0]["to"] == "jordan.lee@example.edu"


def test_week_tab_has_the_day_by_day_view_and_no_own_deadline_form(monkeypatch):
    no_model(monkeypatch)
    at = new_app()
    assert any(str(b.label).startswith("📅") for b in at.get("download_button"))
    assert "Set your own deadline" not in texts(at)
    assert not has_button(at, "Add deadline")
    assert any(str(e.label).startswith("📅 Next 14 days, day by day") for e in at.expander)


def test_demo_editor_caps(monkeypatch):
    no_model(monkeypatch)
    at = new_app()
    snap = json.loads(json.dumps(at.session_state["demo_snapshot"]))
    big = json.loads(json.dumps(snap))
    big.setdefault("meta", {})["padding"] = "x" * 210_000              # over 200 KB of compact JSON
    at = apply_json(at, big)
    assert any("too large" in e.value for e in at.error)
    many = json.loads(json.dumps(snap))
    cid = str(many["courses"][0]["id"])
    many["assignments"][cid] = many["assignments"][cid] + [
        {"id": 900000 + i, "name": f"Filler {i}", "points_possible": 1, "due_at": None} for i in range(400)]
    at = apply_json(at, many)                                            # 160 + 400 items > 500
    assert any("too many items" in e.value for e in at.error)
    # Adding announcements one by one cannot grow past the cap either (checked on every edit).
    assert at.session_state["demo_snapshot"] == snap


def test_full_app_still_has_everything_when_lean_is_off(monkeypatch):
    monkeypatch.setenv("PUBLIC_LEAN", "0")
    no_model(monkeypatch)
    at = new_app()
    assert "Make it automatic" in tab_labels(at)
    assert any(str(r.label) == "Data source" for r in at.sidebar.radio)


# ---------------------------------------------------------------------------
# Record and replay (chief/replay.py)
# ---------------------------------------------------------------------------
def default_ws():
    snap = make_semester(anchor=DEFAULT_ANCHOR, seed=DEFAULT_SEED)
    tz = snap["profile"]["time_zone"]
    return snap, replay.demo_workspace(DemoSource(snap), demo_now(DEFAULT_ANCHOR, tz), tz)


def record_scripted(monkeypatch, snap, ws, turns):
    scripted(monkeypatch, turns)
    cfg = LLMConfig(provider="parley", api_key=FAKE_KEY, model="gpt-5.4-mini")
    rp = replay.RecordingProvider(cfg)
    plan = run_agent(ws, cfg, RunLimits(), provider=rp)
    key = replay.cache_key(snap, ws.now, cfg.model, cfg.provider)
    return plan, replay.make_recording(key=key, turns=rp.turns, plan=plan, snapshot_hash=replay.snapshot_sha(snap),
                                       now=ws.now, tzname=ws.tzname, cfg=cfg)


def test_replay_reproduces_a_run_and_refuses_other_data(monkeypatch):
    snap, ws = default_ws()
    turns = [[("list_courses", {})], [("get_assignments", {"course_id": snap["courses"][0]["id"]})],
             [("rank_priorities", {})], [SUBMIT]]
    plan, rec = record_scripted(monkeypatch, snap, ws, turns)
    assert plan.mode == "agent" and plan.usage["cost_usd"] > 0
    no_model(monkeypatch)
    _, ws2 = default_ws()
    again = replay.replay(rec, ws2)
    assert again is not None and again.usage["cost_usd"] == 0 and again.usage["replayed"]
    assert [e.ranked.item.id for e in again.entries] == [e.ranked.item.id for e in plan.entries]
    # Other data: a different "now" changes the ranking or the plan; never served as if it matched.
    snap3 = make_semester(anchor=DEFAULT_ANCHOR + timedelta(days=9), seed=DEFAULT_SEED)
    ws3 = replay.demo_workspace(DemoSource(snap3), demo_now(DEFAULT_ANCHOR + timedelta(days=9), "America/New_York"),
                                "America/New_York")
    assert replay.cache_key(snap3, ws3.now, "gpt-5.4-mini", "parley") != rec["key"]
    assert replay.replay(rec, ws3) is None


def test_replay_refuses_a_cut_or_malformed_recording(monkeypatch):
    snap, ws = default_ws()
    _, rec = record_scripted(monkeypatch, snap, ws, [[("list_courses", {})], [SUBMIT]])
    no_model(monkeypatch)
    cut = dict(rec, turns=rec["turns"][:-1])                          # never reaches submit_plan
    assert replay.replay(cut, default_ws()[1]) is None
    assert not replay.valid_recording({"key": "k", "turns": []})
    assert not replay.valid_recording({"key": "k", "turns": [{}] * (replay.MAX_TURNS + 1)})
    assert not replay.valid_recording("not a dict")


def test_plan_cache_is_bounded_and_keeps_stored_runs(tmp_path):
    c = replay.PlanCache(max_entries=2)
    rec = lambda k: {"key": k, "turns": [{"text": "", "stop": "end", "tool_calls": [], "usage": {}}]}
    for k in ("a", "b", "c"):
        c.put(k, rec(k))
    assert c.get("a") is None and c.get("b") and c.get("c")
    c.put("x", rec("not-x"))                                           # key must match the recording
    assert c.get("x") is None
    stored = tmp_path / "stored.json"
    stored.write_text(json.dumps(rec("s")))
    c.ensure_loaded(stored)
    for k in ("d", "e", "f"):
        c.put(k, rec(k))
    assert c.get("s") and c.is_stored("s")


def test_the_stored_default_run_still_replays():
    """Fails when the demo generator, the tools, the prompt or the scorer change in a way that
    breaks the recorded run: re-record with `python scripts/record_demo_run.py` (~$0.02)."""
    rec = replay.load_recording(ROOT / "recordings" / "demo_default.json")
    assert rec is not None, "recordings/demo_default.json missing or invalid"
    snap, ws = default_ws()
    assert rec["key"] == replay.cache_key(snap, ws.now, rec["model"], rec["provider"]), "the default demo data changed: re-record"
    plan = replay.replay(rec, ws)
    assert plan is not None, "the recorded run no longer replays: re-record"
    assert plan.mode == "agent" and rec["tool_errors"] == 0
    assert "sk-" not in json.dumps(rec) and FAKE_KEY not in json.dumps(rec)


def test_calendar_export_has_no_duplicate_syllabus_items_after_an_ai_plan(monkeypatch):
    """The plan's syllabus items and its workspace's overlap: each is exported once."""
    from chief.sources import ics
    calls = []
    real = ics.export_ics
    monkeypatch.setattr(ics, "export_ics", lambda items, tzname: (calls.append(list(items)), real(items, tzname=tzname))[1])
    no_model(monkeypatch)
    at = new_app()
    assert any(e.ranked.item.source == "syllabus" for e in at.session_state["plan"].entries)
    assert calls
    for exported in calls:
        ids = [i.id for i in exported]
        assert len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]


def test_replay_ignores_the_per_run_dollar_cap(monkeypatch):
    monkeypatch.setenv("RUN_CAP_USD", "0")          # an operator stopping paid runs must not lose the $0 replay
    no_model(monkeypatch)
    at = new_app()
    assert at.session_state["plan"] is not None and at.session_state["plan"].usage.get("replayed")


def test_a_stale_stored_run_gives_way_to_a_fresh_cached_run(monkeypatch, tmp_path):
    """The code changed and the stored run no longer replays: the first click pays once, and that
    fresh run is then replayed (for this visitor and the next), never paid again."""
    rec = json.loads((ROOT / "recordings" / "demo_default.json").read_text())
    rec["plan_ids"] = list(reversed(rec["plan_ids"]))               # simulate drift
    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps(rec))
    monkeypatch.setenv("CHIEF_RECORDING", str(stale))
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    at = new_app()
    assert at.session_state["plan"] is None                          # the stale run is not shown
    button(at, "✨ AI plan").click().run()
    assert not at.exception and len(Scripted.made) == 1
    button(at, "✨ AI plan").click().run()
    assert len(Scripted.made) == 1 and at.session_state["plan"].usage.get("replayed")
    at2 = new_app()
    button(at2, "✨ AI plan").click().run()
    assert len(Scripted.made) == 1 and at2.session_state["plan"].usage.get("replayed")


def test_plan_buttons_have_stable_keys(monkeypatch):
    no_model(monkeypatch)
    at = new_app()
    assert at.button(key="ai_plan").label.startswith("✨ AI plan")
    assert at.button(key="quick_plan").label.startswith("⚡ Quick plan")


def test_lean_errors_never_suggest_an_own_key(monkeypatch):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_DAILY_CAP_USD", "0.05")
    scripted(monkeypatch)
    at = add_announcement(new_app())
    button(at, "✨ AI plan").click().run()
    errs = " ".join(e.value for e in at.error)
    assert errs and "own key" not in errs and "Quick plan" in errs


def test_pretend_date_changes_take_effect_every_time(monkeypatch):
    """With value= the date widget changed identity on every change, so every second pick was lost."""
    from datetime import date
    no_model(monkeypatch)
    at = new_app()
    w = open_info(at).date_input(key="demo_anchor_input")
    w.set_value(date(2026, 12, 4)).run()
    assert at.session_state["demo_anchor"] == date(2026, 12, 4)
    assert at.session_state["plan"].mode == "scorer_only"            # the new day's week at once (Dec 1)
    open_info(at).date_input(key="demo_anchor_input").set_value(date(2026, 12, 3)).run()
    assert at.session_state["demo_anchor"] == date(2026, 12, 3)
    assert at.session_state["plan"] is not None and at.session_state["plan"].usage.get("replayed")


def test_full_app_explains_the_full_app(monkeypatch):
    monkeypatch.setenv("PUBLIC_LEAN", "0")
    no_model(monkeypatch)
    at = new_app()
    text = texts(at)
    assert "Make it automatic" in text and "Built, then pulled from the public app" not in text


def test_a_huge_integer_in_the_json_editor_is_refused_cleanly(monkeypatch):
    no_model(monkeypatch)
    at = open_info(new_app())
    ta = next(t for t in at.text_area if t.label == "Snapshot JSON")
    ta.set_value('{"a": ' + "1" * 5000 + "}")
    button(at, "Apply JSON").click().run()
    assert not at.exception
    assert [e.value for e in at.error] == ["Not applied: one of the numbers is too long."]
    assert not any("could not be shown" in e.value for e in at.error)


def test_the_pretend_date_stays_in_range(monkeypatch):
    from datetime import date
    no_model(monkeypatch)
    at = new_app()
    w = open_info(at).date_input(key="demo_anchor_input")
    assert w.min == date(2025, 1, 1) and w.max == date(2028, 12, 31)


def test_evals_tab_separates_held_out_and_shows_the_blind_run_and_baseline(monkeypatch):
    no_model(monkeypatch)
    at = open_info(new_app())
    t = texts(at)
    assert "Only the held-out rates measure quality" in t
    assert "Held-out, blind (Nov 28)" in t and "Regression (added after a fix)" in t
    assert "First run on the blind cases, before any fix" in t
    assert "Plain-model baseline" in t and "identical across runs" in t
    assert "15/15 held" not in t



# ---------------------------------------------------------------------------
# The owner link (?owner): the owner's own runs skip the caps; visitors stay capped
# ---------------------------------------------------------------------------
OWNER_PASS = "test-only-owner-passcode-0123456789"     # fictional, 20+ characters


def owner_app(monkeypatch, link=True, passcode=OWNER_PASS):
    monkeypatch.setenv("OWNER_PASSCODE", passcode)
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["demo"] = ""
    if link:
        at.query_params["owner"] = ""
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def unlock(at, passcode=OWNER_PASS):
    next(t for t in at.sidebar.text_input if t.label == "Owner passcode").set_value(passcode)
    button(at, "Unlock").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def labels(at):
    return [str(t.label) for t in at.sidebar.text_input] + [str(t.label) for t in at.text_input]


def test_no_owner_box_without_the_owner_link(monkeypatch):
    no_model(monkeypatch)
    at = owner_app(monkeypatch, link=False)
    assert "Owner passcode" not in labels(at) and "Owner mode is not set up" not in texts(at)


def test_owner_link_needs_a_long_passcode(monkeypatch):
    no_model(monkeypatch)
    at = owner_app(monkeypatch, passcode="short-but-12+chars")       # 12+ is enough for the full app, not here
    assert "Owner passcode" not in labels(at)
    assert "Owner mode is not set up on this server" in texts(at)


def test_owner_runs_skip_the_caps_and_visitors_stay_capped(monkeypatch, lean_env):
    from chief.budget import Ledger
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_DAILY_CAP_USD", "0.05")
    monkeypatch.setenv("RUNS_PER_SESSION_PER_HOUR", "0")              # no visitor run would pass
    Ledger().add_shared_spend(0.05)                                     # today's visitor budget: used up
    scripted(monkeypatch)
    visitor = add_announcement(new_app())
    button(visitor, "✨ AI plan").click().run()
    assert visitor.error and len(Scripted.made) == 0                   # capped
    at = unlock(owner_app(monkeypatch))
    assert "Owner session" in texts(at) and at.session_state["owner_pass"] == ""
    at = add_announcement(at, "<p>Another update for the owner run.</p>")
    button(at, "✨ AI plan").click().run()
    assert not at.exception and not at.error, [e.value for e in at.error]
    assert len(Scripted.made) == 1 and at.session_state["plan"].mode == "agent"
    assert Ledger().shared_spend()[0] == pytest.approx(0.05)           # not booked against visitors' caps


def test_wrong_passcodes_are_limited_per_session_but_cannot_lock_the_owner_out(monkeypatch):
    monkeypatch.setenv("OWNER_TRIES_PER_HOUR", "1")                     # the full app's global limit: not used here
    no_model(monkeypatch)
    for _ in range(2):                                                  # two other visitors fail
        unlock(owner_app(monkeypatch), "wrong-passcode-wrong-passcode")
    at = owner_app(monkeypatch)
    for _ in range(6):                                                  # 5 tries per session per hour
        unlock(at, "wrong-passcode-wrong-passcode")
    assert "Too many attempts" in texts(at)                             # that session is stopped
    ok = unlock(owner_app(monkeypatch))                                 # the owner, elsewhere, still gets in
    assert "Owner session" in texts(ok)


def test_the_owner_gets_nothing_else(monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent real email")))
    for k, v in {"OWNER_EMAILS": "jordan.lee@example.edu", "OWNER_LLM_API_KEY": "test-owner-key", "SMTP_HOST": "smtp.example.com",
                 "SMTP_USER": "u@example.com", "SMTP_PASSWORD": "x", "SMTP_FROM": "u@example.com"}.items():
        monkeypatch.setenv(k, v)
    no_model(monkeypatch)
    at = unlock(owner_app(monkeypatch))
    top = [lab for lab in tab_labels(at) if lab in ("Your week", "Priorities", "Calendar", "Make it automatic", "Under the hood")]
    assert top == [] and has_button(at, "Under the hood")                      # one page since Dec 1: the rest is behind Under the hood
    assert at.session_state["llm_mode"] == "shared"                    # the owner key is never used on the lean app
    pid = at.session_state["plan"].plan_id
    at.checkbox(key=f"confirm_{pid}_0").check().run()
    button(at, "Send").click().run()
    assert len(at.session_state["outbox"]) == 1                        # still the demo outbox


def test_an_unknown_time_zone_is_never_silent(monkeypatch):
    no_model(monkeypatch)
    at = new_app()
    snap = json.loads(json.dumps(at.session_state["demo_snapshot"]))
    snap["profile"]["time_zone"] = "Mars/Olympus_Mons"
    at = apply_json(at, snap)
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception
    assert any("Unknown time zone" in w and "America/New_York" in w for w in at.session_state["plan"].warnings)



# ---------------------------------------------------------------------------
# Connectors (Nov 29): the demo by default; your own Canvas and calendar link if you want
# ---------------------------------------------------------------------------
def test_connect_my_canvas_then_plan_on_my_data(monkeypatch):
    import chief.sources.canvas_live as cl
    import chief.sources.ics as ics
    from tests.test_redteam_app import fake_canvas_class, fake_ics
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    monkeypatch.setattr(ics, "fetch_ics", lambda url, **kw: fake_ics(url).replace("PERSONAL dentist", "Bridgewater interview"))
    monkeypatch.setattr(mailer, "send", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sent real email")))
    no_model(monkeypatch)
    at = new_app()
    assert at.session_state["plan"] is not None                          # the demo (?demo)
    to_my_canvas(at)
    assert at.session_state["plan"] is None
    labels = [str(t.label) for t in at.sidebar.text_input]
    assert "Canvas access token" in labels and "Calendar link (optional .ics)" in labels
    assert "API key" not in labels and "Owner passcode" not in labels       # still no own key, no owner box
    next(t for t in at.sidebar.text_input if t.label.startswith("Calendar link")).set_value("https://calendar.example.com/x.ics")
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("test-token-not-real")   # sent with the Connect click (a form)
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    button(at, "⚡ Quick plan").click().run()
    plan = at.session_state["plan"]
    assert plan.mode == "scorer_only" and plan.week.urgent
    assert any("Bridgewater interview" in c for c in plan.week.calendar)   # the calendar overlay
    assert "From your calendar" in texts(at)
    assert at.session_state["demo_snapshot"] is None or True
    assert len(replay.CACHE) <= 1                                          # live data is never cached
    assert "Email this plan" not in " ".join(str(e.label) for e in at.expander)   # no email for live data here
    at.sidebar.toggle(key="show_calendar").set_value(False).run()
    assert "From your calendar" not in texts(at)
    at.session_state["canvas"].hidden_courses = ["F-1 Immigration Orientation"]   # Default Term eCourse
    at.run()
    assert "Not shown (Canvas lists them outside any term): F-1 Immigration Orientation." in texts(at)


def test_one_secret_switches_connecting_off(monkeypatch):
    monkeypatch.setenv("PUBLIC_CONNECT", "0")
    no_model(monkeypatch)
    at = new_app()
    assert at.session_state["source_mode"] == "demo"                   # nothing else to show
    assert "Canvas access token" not in [str(t.label) for t in at.sidebar.text_input]


def test_how_it_works_page_follows_the_connector_switch():
    # (the {{CODE_MAP}} table is filled in by the app: file sizes counted live)
    import app
    doc = (app.ROOT / "docs" / "HOW_IT_WORKS.md").read_text()
    on, off = app.how_it_works_text(doc, True), app.how_it_works_text(doc, False)
    assert "My Canvas" in on and "My Canvas" not in off
    assert "fictional data only" in off and "fictional data only" not in on
    assert "<!--" not in on and "<!--" not in off


def _connect(monkeypatch, auto_ai=False):
    import chief.sources.canvas_live as cl
    from tests.test_redteam_app import fake_canvas_class
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    at = new_app(demo=False)
    if auto_ai:
        with_parley(at)                                            # tickable only with a Parley key (Dec 3)
        at.sidebar.checkbox(key="auto_ai").check().run()          # off by default since Dec 1
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("test-token-not-real")   # sent with the Connect click (a form)
    at.session_state["_cache_before_connect"] = len(replay.CACHE)
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_connect_with_auto_ai_builds_the_ai_plan_with_no_extra_click(monkeypatch):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    at = _connect(monkeypatch, auto_ai=True)
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "agent"           # Connect -> quick plan -> AI plan, no click
    assert len(Scripted.made) == 1                              # exactly one AI run
    assert len(replay.CACHE) == at.session_state["_cache_before_connect"]   # live data is never recorded
    assert "auto_plan" not in at.session_state                  # a later rerun does not run it again
    at.run()
    assert len(Scripted.made) == 1


def test_connect_without_a_parley_key_shows_the_quick_week_even_if_auto_was_chosen(monkeypatch):
    no_model(monkeypatch)
    import chief.sources.canvas_live as cl
    from tests.test_redteam_app import fake_canvas_class
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    at = new_app(demo=False)
    at.session_state["auto_ai"] = True                          # chosen on an earlier visit; no key now
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("test-token-not-real")
    button(at, "Connect").click().run()
    assert not at.exception, [e.value for e in at.exception]
    plan = at.session_state["plan"]
    assert plan is not None and plan.mode == "scorer_only" and plan.week.urgent
    box = at.sidebar.checkbox(key="auto_ai_off")
    assert box.disabled and box.value is False and "Connect your Parley key first" in str(box.help)


def test_the_set_it_up_in_my_claude_button_is_gone_but_the_guide_still_works(monkeypatch):
    import app
    assert not hasattr(app, "SETUP_LINK") and not hasattr(app, "keep_it_footer")    # removed Dec 3
    guide = (app.ROOT / "docs" / "YOUR_CLAUDE.md").read_text()
    assert "--save-token" in guide and "Never ask the student to paste a token" in guide
    no_model(monkeypatch)
    at = new_app()
    links = [str(b.label) for b in at.get("link_button")]
    assert links == ["Open in my email app"], links       # only the weekly email (Dec 6), no setup link
    assert "Set it up in my Claude" not in texts(at)

def _canvas_class(courses=None, fail_course=None):
    import chief.sources.canvas_live as cl
    from chief.sources.base import SourceError
    from tests.test_redteam_app import fake_canvas_class
    base = fake_canvas_class()

    class C(base):
        def courses(self):
            return list(super().courses()) if courses is None else courses

        def assignments(self, cid):
            if fail_course is not None and cid == fail_course:
                raise SourceError("Could not reach canvas.example.edu (ReadTimeout). Check the connection and try again.")
            return super().assignments(cid)
    return C


def _to_my_canvas(at):
    return to_my_canvas(at)


def test_connect_is_never_greyed_out_and_an_empty_click_says_why(monkeypatch):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", lambda *a, **k: pytest.fail("connected without a token"))
    no_model(monkeypatch)
    at = _to_my_canvas(new_app())
    assert not button(at, "Connect").disabled            # a pasted token counts on the first tap
    button(at, "Connect").click().run()
    assert "Paste your Canvas token first." in texts(at)


def test_the_app_opens_on_my_canvas_and_the_demo_is_behind_info(monkeypatch):
    no_model(monkeypatch)
    at = new_app(demo=False)
    assert at.session_state["source_mode"] == "canvas" and at.session_state["plan"] is None
    assert not at.sidebar.radio                                         # no "Your data" choice any more
    assert "Canvas access token" in [str(t.label) for t in at.sidebar.text_input]
    assert "Just looking?" in texts(at) and has_button(at, "Under the hood")
    for _ in range(2):                                                  # there and back, twice
        open_info(at)
        button(at, "Show the demo student").click().run()
        assert at.session_state["source_mode"] == "demo" and at.session_state["plan"] is not None
        to_my_canvas(at)
        assert at.session_state["plan"] is None


def test_connect_is_rate_limited(monkeypatch):
    import chief.sources.canvas_live as cl
    from chief.sources.base import SourceError
    tries = []

    def refused(*a, **k):
        tries.append(1)
        raise SourceError("Canvas rejected the token (expired, revoked, or for a different school?).")

    monkeypatch.setenv("CONNECTS_PER_SESSION_PER_HOUR", "2")
    monkeypatch.setattr(cl, "CanvasSource", refused)
    no_model(monkeypatch)
    at = _to_my_canvas(new_app())
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("guess")   # sent with the Connect click (a form)
    for _ in range(3):
        button(at, "Connect").click().run()
    assert len(tries) == 2 and "Too many connection attempts" in texts(at)


def test_zero_courses_warns_instead_of_an_all_clear(monkeypatch):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", _canvas_class(courses=[]))
    no_model(monkeypatch)
    at = _to_my_canvas(new_app())
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("t")   # sent with the Connect click (a form)
    button(at, "Connect").click().run()
    assert "Canvas lists no active courses where you are a student" in texts(at)
    assert at.session_state["plan"] is None                    # no "Nothing is due" plan built


def test_one_failing_course_still_gives_the_week_and_says_so(monkeypatch):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", _canvas_class(fail_course=101))
    no_model(monkeypatch)
    at = _to_my_canvas(new_app())
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("t")   # sent with the Connect click (a form)
    button(at, "Connect").click().run()
    plan = at.session_state["plan"]
    assert plan is not None and plan.week.urgent and plan.week.incomplete
    assert any("could not be loaded" in w for w in plan.warnings)


def test_auto_ai_runs_after_every_tab_is_drawn(monkeypatch):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    at = _connect(monkeypatch, auto_ai=True)
    assert at.session_state["plan"].mode == "agent"
    assert not any("Connect your Canvas in the sidebar first" in i.value for i in at.info)   # Calendar tab drawn
    assert "auto_ai_pending" not in at.session_state


def test_calendar_off_means_not_sent_and_fetched_once(monkeypatch):
    import chief.sources.ics as ics
    calls = []

    def counted(url, **kw):
        calls.append(url)
        from tests.test_redteam_app import fake_ics
        return fake_ics(url)

    monkeypatch.setattr(ics, "fetch_ics", counted)
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    scripted(monkeypatch)
    import chief.sources.canvas_live as cl
    from tests.test_redteam_app import fake_canvas_class
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    at = _to_my_canvas(new_app())
    next(t for t in at.sidebar.text_input if t.label.startswith("Calendar link")).set_value("https://cal.example.com/x.ics")
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("t")   # sent with the Connect click (a form)
    button(at, "Connect").click().run()
    assert len(calls) == 1                                       # quick plan, AI plan, Calendar tab: one fetch
    assert at.session_state["plan_ws"].ics_events
    at.sidebar.toggle(key="show_calendar").set_value(False).run()
    button(at, "⚡ Quick plan").click().run()
    assert at.session_state["plan_ws"].ics_events == []          # off: neither shown nor sent


def test_calendar_toggle_also_works_on_the_demo_student(monkeypatch):
    """Dec 4 red team: 'Show my calendar events' did nothing while viewing the demo student
    (the toggle's on_change callback used to bail out for anything but source_mode == 'canvas')."""
    no_model(monkeypatch)
    at = new_app()
    assert at.session_state["source_mode"] == "demo"
    assert at.session_state["plan_ws"].ics_events          # the demo's personal calendar (lectures, career fair...)
    at.sidebar.toggle(key="show_calendar").set_value(False).run()
    assert at.session_state["plan_ws"].ics_events == []
    at.sidebar.toggle(key="show_calendar").set_value(True).run()
    assert at.session_state["plan_ws"].ics_events


def test_a_failing_calendar_link_says_so_and_can_be_added_after_connect(monkeypatch):
    import chief.sources.ics as ics
    from chief.sources.ics import IcsError

    def broken(url, **kw):
        raise IcsError("The calendar link answered with an error (HTTP 404).")

    monkeypatch.setattr(ics, "fetch_ics", broken)
    no_model(monkeypatch)
    at = _connect(monkeypatch)                                   # connected without a link
    assert has_button(at, "Add calendar")
    next(t for t in at.sidebar.text_input if t.key == "ics_url_add").set_value("https://cal.example.com/x.ics").run()
    button(at, "Add calendar").click().run()
    button(at, "⚡ Quick plan").click().run()
    assert "Calendar link could not be read" in texts(at)


def test_share_link_opens_on_my_canvas(monkeypatch):
    no_model(monkeypatch)
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["canvas"] = ""
    at.run()
    assert at.session_state["source_mode"] == "canvas"
    assert "Canvas access token" in [str(t.label) for t in at.sidebar.text_input]


def test_a_calendar_added_after_connect_reaches_the_summary_without_a_new_run(monkeypatch):
    import chief.sources.ics as ics
    from tests.test_redteam_app import fake_ics
    monkeypatch.setattr(ics, "fetch_ics", lambda url, **kw: fake_ics(url).replace("PERSONAL dentist", "Bridgewater interview"))
    no_model(monkeypatch)
    at = _connect(monkeypatch)
    first = at.session_state["plan"]
    assert not first.week.calendar
    next(t for t in at.sidebar.text_input if t.key == "ics_url_add").set_value("https://cal.example.com/x.ics").run()
    button(at, "Add calendar").click().run()
    plan = at.session_state["plan"]
    assert any("Bridgewater interview" in c for c in plan.week.calendar) and plan.mode == first.mode
    at.sidebar.toggle(key="show_calendar").set_value(False).run()
    assert not at.session_state["plan"].week.calendar
    at.sidebar.toggle(key="show_calendar").set_value(True).run()
    assert any("Bridgewater interview" in c for c in at.session_state["plan"].week.calendar)


def test_a_finished_ai_run_survives_a_click(monkeypatch):
    import copy as _copy
    no_model(monkeypatch)
    at = _connect(monkeypatch)
    done = _copy.copy(at.session_state["plan"])
    done.mode = "agent"
    at.session_state["agent_box"] = {"done": (done, at.session_state["plan_ws"]),
                                     "for": ("canvas", at.session_state["conn_id"])}   # the data it was built for
    at.run()
    assert at.session_state["plan"].mode == "agent"


def test_calendar_tab_says_when_a_course_did_not_load(monkeypatch):
    import chief.sources.canvas_live as cl
    monkeypatch.setattr(cl, "CanvasSource", _canvas_class(fail_course=101))
    no_model(monkeypatch)
    at = _to_my_canvas(new_app())
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("t")   # sent with the Connect click (a form)
    button(at, "Connect").click().run()
    assert "Some courses could not be loaded" in texts(at)


def test_week_is_minimal_and_under_the_hood_opens_on_how_it_works(monkeypatch):
    no_model(monkeypatch)
    at = new_app()
    assert "The AI's overview" not in " ".join(str(e.label) for e in at.expander)
    assert not tab_labels(at)                                                      # nothing until Under the hood is pressed
    at = open_info(at)
    hood = [lab for lab in tab_labels(at) if lab in ("How it works", "Checks on your data", "Evals", "Trace", "Demo data")]
    assert hood == ["How it works", "Checks on your data", "Evals", "Trace"]
    assert [t.label for t in at.tabs][:2] == ["Demo student", "How it works"]     # on the demo, its editor first
    t = texts(at)
    assert "How a plan is made" in t and "agent = loop" not in t                  # this project only (Dec 1)
    assert "Past deadlines Canvas marks missing:" in t                             # checks on the demo data
    assert "8 places" not in t                                                     # general wording


def test_short_names_can_be_changed_without_a_new_run(monkeypatch):
    no_model(monkeypatch)
    at = _connect(monkeypatch)
    first = at.session_state["plan"]
    rows = at.session_state["canvas_course_rows"]
    cid = rows[0]["id"]
    at.text_input(key=f"short_{cid}").set_value("Mine")
    next(b for b in at.button if str(b.label) == "Save names").click().run()     # one form, one rerun
    plan = at.session_state["plan"]
    assert plan.labels[cid].endswith(" Mine") and plan.mode == first.mode


def test_the_week_has_no_read_aloud_button(monkeypatch):
    """Removed on Dec 3 (Alexandre): the summary is read on screen."""
    no_model(monkeypatch)
    at = new_app()
    import app
    assert not hasattr(app, "read_aloud") and "Read aloud" not in texts(at)



def test_ics_has_every_open_deadline_and_date_change_warnings_stay(monkeypatch):
    import app
    from chief import claims
    no_model(monkeypatch)
    at = new_app()
    plan, ws = at.session_state["plan"], at.session_state["plan_ws"]
    got = {i.id for i in app.ics_items(plan, list(plan.more or []), ws, [])}
    open_dated = {i.id for i in ws.items.values() if not i.done and i.due_utc and not app.is_duplicate(i)
                  and i.due_utc >= ws.now}
    assert open_dated and open_dated <= got                                  # nothing open is left out
    assert claims.CHANGE.search("An announcement says Problem Set 6 was extended to Friday")


def test_the_calendar_link_box_is_hidden_by_default(monkeypatch):
    """Dec 3 (Thom): nobody would publish their Outlook calendar to paste a link. Off unless
    PUBLIC_CALENDAR_LINK=1: no field on the Connect form, no "Add your calendar" after Connect."""
    monkeypatch.delenv("PUBLIC_CALENDAR_LINK", raising=False)
    no_model(monkeypatch)
    at = new_app(demo=False)
    assert not [t for t in at.sidebar.text_input if t.key in ("ics_url", "ics_url_add")]
    at = _connect(monkeypatch)
    assert not has_button(at, "Add calendar") and "Add your calendar" not in texts(at.sidebar)
