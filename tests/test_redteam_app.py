"""Regression tests for the red-team findings in the app and its runtime: the agent loop
(chief/agent.py), spend and rate limits (chief/budget.py), email (chief/mailer.py), model
call timeouts (chief/llm.py), the live Canvas client and the Streamlit app.

No network and no paid calls: model providers are faked, Canvas is an httpx.MockTransport,
the ledger lives in a temp dir. UI checks use streamlit.testing.v1.AppTest on the fictional
demo student.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

import chief.agent as agent
from chief.budget import Ledger, RunLimits
from chief.llm import ToolCall, Turn, Usage
from chief.sources.base import DemoSource
from chief.synth import make_semester
from chief.tools import Workspace

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "app.py")
NOW = datetime(2026, 11, 27, 17, 0, tzinfo=timezone.utc)
FAKE_KEY = "test-shared-key-not-real"


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Every test gets its own ledger directory and no shared key / SMTP settings."""
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    for k in ("SHARED_LLM_API_KEY", "SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM",
              "CANVAS_URL", "CANVAS_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "data"


def ledger_json(data_dir: Path) -> dict:
    p = data_dir / "ledger.json"
    return json.loads(p.read_text() or "{}") if p.exists() else {}


# ---------------------------------------------------------------------------
# A scripted model provider (no network)
# ---------------------------------------------------------------------------
SUBMIT = ("submit_plan", {"summary": "ok", "notes": [], "warnings": []})


class ScriptedProvider:
    """Plays a fixed list of turns (each a list of (tool name, args)); every model call
    'costs' `cost`. `on_step(n)` runs before turn n is returned (raise there to fail)."""

    instances: list["ScriptedProvider"] = []

    def __init__(self, turns, cost=0.01, on_step=None, sleep=0.0):
        self.turns, self.cost, self.on_step, self.sleep = list(turns), cost, on_step, sleep
        self.n = 0
        self.results: list = []
        self.deadline = None
        ScriptedProvider.instances.append(self)

    def start(self, system, user):
        pass

    def nudge(self, text):
        self.results.append(("nudge", text, False))

    def add_tool_results(self, results):
        self.results.extend(results)

    def step(self, tools):
        self.n += 1
        if self.sleep:
            time.sleep(self.sleep)
        if self.on_step:
            self.on_step(self.n)
        calls = self.turns.pop(0) if self.turns else [SUBMIT]
        tcs = [ToolCall(f"c{self.n}_{i}", name, dict(args)) for i, (name, args) in enumerate(calls)]
        return Turn("", tcs, Usage(input=100, output=10, cost_usd=self.cost), "tool_calls")


def use_provider(monkeypatch, factory):
    ScriptedProvider.instances.clear()
    monkeypatch.setattr(agent, "make_provider", lambda cfg: factory())


def demo_ws() -> Workspace:
    return Workspace(source=DemoSource(make_semester(seed=7)), now=NOW, tzname="America/New_York")


def cfg():
    from chief.llm import LLMConfig
    return LLMConfig(provider="parley", api_key="fake", model="gpt-5.4-mini")


# ---------------------------------------------------------------------------
# Agent loop
# ---------------------------------------------------------------------------
def test_run_agent_never_raises_and_keeps_usage(monkeypatch):
    def boom(n):
        if n == 2:
            raise RuntimeError("provider bug")
    use_provider(monkeypatch, lambda: ScriptedProvider([[("list_courses", {})]], on_step=boom))
    ws = demo_ws()
    # The safety net breaks too (odd data): still no exception.
    monkeypatch.setattr(Workspace, "load_announcements", lambda self, *a, **k: (_ for _ in ()).throw(TypeError("x")))
    events = []
    plan = agent.run_agent(ws, cfg(), on_event=events.append)
    assert plan.mode == "agent_fallback"
    assert any("unexpected error (RuntimeError)" in w for w in plan.warnings)
    assert "provider bug" not in " ".join(plan.warnings)          # generic message only
    assert ws.usage["llm_calls"] == 1 and ws.usage["cost_usd"] == pytest.approx(0.01)
    assert [e["cost_usd"] for e in events if e.get("type") == "llm"] == [0.01]
    assert plan.entries                                            # code-only plan still there


def test_crash_after_submit_plan_still_returns_a_plan(monkeypatch):
    use_provider(monkeypatch, lambda: ScriptedProvider([[SUBMIT]]))
    ws = demo_ws()
    monkeypatch.setattr(Workspace, "load_calendar", lambda self, *a, **k: (_ for _ in ()).throw(TypeError("x")))
    plan = agent.run_agent(ws, cfg())
    assert plan.mode == "agent" and plan.entries
    assert ws.usage["llm_calls"] == 1


def test_each_plan_has_its_own_id():
    ws = demo_ws()
    a, b = agent.scorer_only_plan(ws), agent.build_plan(ws, "scorer_only")
    assert a.plan_id and b.plan_id and a.plan_id != b.plan_id


def test_submit_plan_is_allowed_after_the_tool_cap(monkeypatch):
    turns = [[("list_courses", {})], [("list_courses", {})], [("list_courses", {}), SUBMIT]]
    use_provider(monkeypatch, lambda: ScriptedProvider(turns))
    plan = agent.run_agent(demo_ws(), cfg(), RunLimits(max_tool_calls=2))
    assert plan.mode == "agent"
    texts = [r[1] for r in ScriptedProvider.instances[0].results]
    assert any("Tool-call cap reached" in t for t in texts)


def test_time_cap_stops_tool_calls_and_bounds_the_safety_net(monkeypatch):
    monkeypatch.setattr(agent, "SAFETY_NET_SECONDS", 0.0)
    turn = [("get_announcements", {}), ("get_calendar", {}), SUBMIT]
    use_provider(monkeypatch, lambda: ScriptedProvider([turn], sleep=0.05))
    ws = demo_ws()
    plan = agent.run_agent(ws, cfg(), RunLimits(max_seconds=0.02))
    prov = ScriptedProvider.instances[0]
    texts = [r[1] for r in prov.results]
    assert sum("Time cap reached" in t for t in texts) == 2        # both tools refused...
    assert plan.mode == "agent"                                     # ...submit_plan still ran
    assert any("Time ran out before everything was loaded" in w for w in plan.warnings)
    assert prov.deadline is not None                                # model calls get a deadline


def test_over_time_the_model_gets_one_last_call_to_submit(monkeypatch):
    monkeypatch.setattr(agent, "SAFETY_NET_SECONDS", 0.0)
    use_provider(monkeypatch, lambda: ScriptedProvider([[("get_announcements", {})], [SUBMIT]], sleep=0.05))
    plan = agent.run_agent(demo_ws(), cfg(), RunLimits(max_seconds=0.02))
    assert plan.mode == "agent" and ScriptedProvider.instances[0].n == 2


def test_over_time_without_submitting_stops_after_that_last_call(monkeypatch):
    monkeypatch.setattr(agent, "SAFETY_NET_SECONDS", 0.0)
    turns = [[("get_announcements", {})]] * 6
    use_provider(monkeypatch, lambda: ScriptedProvider(turns, sleep=0.05))
    plan = agent.run_agent(demo_ws(), cfg(), RunLimits(max_seconds=0.02))
    assert plan.mode == "agent_fallback" and ScriptedProvider.instances[0].n == 2
    assert any("time cap reached" in w for w in plan.warnings)


def test_model_call_timeout_is_cut_to_the_time_left():
    from chief import llm

    class Client:
        def with_options(self, **kw):
            return kw
    c = Client()
    assert llm._client_for_call(c, None, 90) is c
    assert llm._client_for_call(c, time.monotonic() + 1000, 90) is c
    short = llm._client_for_call(c, time.monotonic() + 5, 90)
    assert short["max_retries"] == 0 and short["timeout"].read <= 5 + llm.CALL_GRACE_S + 0.5
    assert short["timeout"].connect <= llm.CONNECT_TIMEOUT_S              # an unreachable provider fails fast
    late = llm._client_for_call(c, time.monotonic() - 100, 90)
    assert late["max_retries"] == 0 and late["timeout"].read == llm.MIN_CALL_TIMEOUT_S


# ---------------------------------------------------------------------------
# Spend ledger and rate limits
# ---------------------------------------------------------------------------
def test_reservations_stop_concurrent_runs_from_overshooting(isolated_env):
    led = Ledger()
    led.add_shared_spend(1.00)
    assert led.reserve_shared("a", 0.25, 1.50, 8.0)[0]
    assert led.reserve_shared("b", 0.25, 1.50, 8.0)[0]
    ok, msg = led.reserve_shared("c", 0.25, 1.50, 8.0)              # 1.00 + 0.50 held + 0.25 > 1.50
    assert not ok and "today's budget" in msg
    led.add_shared_spend(0.10, run_id="a")                          # booked per call, off a's reservation
    assert led.shared_spend()[0] == pytest.approx(1.10)
    assert led.reserved_total() == pytest.approx(0.40)
    led.release_shared("a")
    led.release_shared("b")
    assert led.reserved_total() == 0
    assert led.reserve_shared("c", 0.25, 1.50, 8.0)[0]


def test_hit_all_records_nothing_when_one_bucket_is_full(isolated_env):
    led = Ledger()
    assert led.hit_all([("x", 1, 3600)]) is None
    assert led.hit_all([("y", 5, 3600), ("x", 1, 3600)]) == "x"
    assert "y" not in ledger_json(isolated_env)["rate"]


def test_mail_limits_never_store_the_address(isolated_env):
    from chief import mailer
    led = Ledger()
    for _ in range(3):
        mailer.check_limits(led, f"s{_}", "Jane.Student@example.edu")
    raw = (isolated_env / "ledger.json").read_text()
    assert "jane" not in raw.lower() and "example.edu" not in raw
    with pytest.raises(mailer.MailError, match="already received"):
        mailer.check_limits(led, "s9", "jane.student@EXAMPLE.edu")  # same address, any case


# ---------------------------------------------------------------------------
# Live Canvas client (mocked)
# ---------------------------------------------------------------------------
HOST = "canvas.example.edu"


def canvas_source(handler, **kw):
    from chief.sources.canvas_live import CanvasSource
    src = CanvasSource(f"https://{HOST}", "4242~FAKEtokenForTestsOnly0123456789abcdef", allowed_hosts=[HOST],
                       resolve_dns=False, transport=httpx.MockTransport(handler), **kw)
    src.sleep = lambda s: None
    return src


def test_canvas_courses_carry_time_zone_and_budget_resets_per_plan():
    from chief.sources import canvas_live
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path == "/api/v1/courses":
            return httpx.Response(200, json=[{"id": 1, "name": "A", "time_zone": "Europe/Paris"},
                                             {"id": 2, "name": "B", "time_zone": "Mars/Olympus"}])
        return httpx.Response(200, json=[])
    assert canvas_live.MAX_REQUESTS_PER_PLAN >= 300
    src = canvas_source(handler, max_requests=2)
    rows = {r["id"]: r for r in src.courses()}
    assert rows[1]["time_zone"] == "Europe/Paris" and "time_zone" not in rows[2]
    start, end = NOW - timedelta(days=14), NOW
    src.announcements([1, 2], start, end)
    with pytest.raises(canvas_live.RequestLimitReached):
        src.calendar_events([1, 2], start, end)
    src.reset_request_budget()                                      # a new plan: a new budget
    src.calendar_events([1, 2], start, end)
    n = len(seen)
    # Announcements and calendar for the same (hour-rounded) window are cached.
    src.announcements([1, 2], start + timedelta(minutes=1), end + timedelta(minutes=1))
    src.calendar_events([1, 2], start, end)
    assert len(seen) == n


# ---------------------------------------------------------------------------
# Streamlit app (AppTest)
# ---------------------------------------------------------------------------
from streamlit.testing.v1 import AppTest  # noqa: E402


def new_app(**env) -> AppTest:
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


def all_markdown(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                     + [s.value for s in at.success] + [e.value for e in at.error]
                     + [i.value for i in at.info] + [w.value for w in at.warning])


def apply_json(at, snap) -> AppTest:
    ta = next(t for t in at.text_area if t.label == "Snapshot JSON")
    ta.set_value(json.dumps(snap))
    button(at, "Apply JSON").click().run()
    return at


def snapshot_of(at) -> dict:
    return json.loads(json.dumps(at.session_state["demo_snapshot"]))


def test_demo_page_renders_and_quick_plan_works():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception
    assert at.session_state["plan"].mode == "scorer_only"


def test_shared_spend_is_booked_even_when_the_run_is_interrupted(monkeypatch, isolated_env):
    """A click or a closed tab mid-run makes the next st.* call raise (BaseException):
    the model calls already made must be in the ledger, and the reservation released."""
    from streamlit.runtime.scriptrunner_utils.script_requests import RerunData
    from streamlit.runtime.scriptrunner_utils.script_run_context import get_script_run_ctx
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)

    def interrupt(n):
        if n == 2:
            get_script_run_ctx().script_requests.request_rerun(RerunData())
    use_provider(monkeypatch, lambda: ScriptedProvider([[("list_courses", {})]] * 5, cost=0.05, on_step=interrupt))
    at = new_app()
    button(at, "✨ AI plan").click().run()
    assert not at.exception
    led = ledger_json(isolated_env)
    assert led["spend_total"] == pytest.approx(0.10)                # 2 model calls, both booked
    assert not led.get("reserved")


def test_shared_run_refused_unless_a_full_run_fits(monkeypatch, isolated_env):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_DAILY_CAP_USD", "5.00")              # no daily cap by default since Dec 3; Secrets can set one
    Ledger().add_shared_spend(4.95)                                  # daily cap 5.00, run cap 0.10
    use_provider(monkeypatch, lambda: ScriptedProvider([]))
    at = new_app()
    button(at, "✨ AI plan").click().run()
    assert any("today's budget" in e.value for e in at.error)
    assert ScriptedProvider.instances == []                          # no model call at all


def test_no_global_cap_by_default_but_three_dollars_per_user(monkeypatch, isolated_env):
    """Dec 3 (Thom): the app's key is open to everyone, $3 per user, no daily or total cap."""
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    for k in ("SHARED_DAILY_CAP_USD", "SHARED_TOTAL_CAP_USD", "SHARED_USER_CAP_USD", "ALLOW_SHARED_AI"):
        monkeypatch.delenv(k, raising=False)
    Ledger().add_shared_spend(500.0)                                  # far past the old $5/day and $10 total
    use_provider(monkeypatch, lambda: ScriptedProvider([]))
    at = new_app()
    assert at.session_state["llm_mode"] == "shared"
    cap = " ".join(c.value for c in at.sidebar.caption)
    assert "of no cap; total $500.00 of no cap; per person $3.00" in cap, cap


def test_a_user_past_the_cap_is_refused_and_pointed_to_their_parley_key(monkeypatch, isolated_env):
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_USER_CAP_USD", "0.05")                # below one run's $0.10 reservation
    use_provider(monkeypatch, lambda: ScriptedProvider([]))
    at = new_app()
    button(at, "✨ AI plan").click().run()
    err = " ".join(e.value for e in at.error)
    assert "AI budget for one person ($0.05; $0.05 left)" in err and "Parley key" in err
    assert ScriptedProvider.instances == []                          # no model call at all


def test_the_ledger_counts_spend_and_runs_in_progress_per_user():
    import tempfile
    from pathlib import Path
    led = Ledger(Path(tempfile.mkdtemp()) / "l.json")
    inf = float("inf")
    assert led.reserve_shared("a", 0.10, inf, inf, user="u1", user_cap=0.25)[0]
    assert led.reserve_shared("b", 0.10, inf, inf, user="u1", user_cap=0.25)[0]
    ok, msg = led.reserve_shared("c", 0.10, inf, inf, user="u1", user_cap=0.25)   # 0.20 held + 0.10 > 0.25
    assert not ok and "one person" in msg
    assert led.reserve_shared("d", 0.10, inf, inf, user="u2", user_cap=0.25)[0]   # another user is not affected
    led.add_shared_spend(0.08, run_id="a")                           # booked to u1 through the reservation
    led.release_shared("a"); led.release_shared("b")
    assert abs(led.user_spend("u1") - 0.08) < 1e-9 and led.user_spend("u2") == 0.0
    led.add_shared_spend(0.20, run_id="gone", user="u1")             # after release: the user is passed explicitly
    assert not led.user_allowed("u1", 0.25) and led.user_allowed("u2", 0.25)
    assert led.reserve_shared("e", 0.10, inf, inf)[0]                # no user: only the global caps apply


class FakeContext:
    def __init__(self, xff):
        self.headers = {"X-Forwarded-For": xff}
        self.ip_address = None


def test_per_client_limit_survives_page_reload(monkeypatch, isolated_env):
    import streamlit
    monkeypatch.setenv("SHARED_LLM_API_KEY", FAKE_KEY)
    monkeypatch.setenv("SHARED_RUNS_PER_CLIENT_PER_HOUR", "2")
    monkeypatch.setattr(streamlit, "context", FakeContext("203.0.113.7, 10.0.0.1"))
    use_provider(monkeypatch, lambda: ScriptedProvider([[SUBMIT]]))
    from chief import replay
    outcomes = []
    for _ in range(3):                                               # a fresh session each time = reload
        replay.CACHE.clear()     # same data would replay the first run for free: test the limiter itself
        at = new_app()
        button(at, "✨ AI plan").click().run()
        outcomes.append([e.value for e in at.error])
    assert outcomes[0] == [] and outcomes[1] == []
    assert any("Many AI plans came from your network" in e for e in outcomes[2])
    raw = (isolated_env / "ledger.json").read_text()
    assert "203.0.113.7" not in raw                                  # hashed, never stored in clear


def test_free_recomputes_are_rate_limited(monkeypatch):
    monkeypatch.setenv("FREE_RUNS_PER_SESSION_PER_HOUR", "3")
    at = new_app()                                                   # Calendar tab computed: 1
    button(at, "⚡ Quick plan").click().run()                         # 2
    button(at, "⚡ Quick plan").click().run()                         # 3
    assert not at.warning
    button(at, "⚡ Quick plan").click().run()
    assert any("Too many recomputes" in w.value for w in at.warning)


def test_email_sends_once_per_confirmation():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    pid = at.session_state["plan"].plan_id
    at.checkbox(key=f"confirm_{pid}_0").check().run()
    send = at.button(key=f"send_{pid}")
    assert not send.disabled
    send.click().run()
    assert len(at.session_state["outbox"]) == 1
    assert at.button(key=f"send_{pid}").disabled                    # stays disabled: no second send
    at.run()
    assert len(at.session_state["outbox"]) == 1
    button(at, "⚡ Quick plan").click().run()                         # a new plan can be sent again
    pid2 = at.session_state["plan"].plan_id
    assert pid2 != pid
    at.checkbox(key=f"confirm_{pid2}_0").check().run()
    at.button(key=f"send_{pid2}").click().run()
    assert len(at.session_state["outbox"]) == 2


def fake_canvas_class():
    class FakeCanvas(DemoSource):
        kind = "canvas"

        def __init__(self, url, token, **kw):
            snap = make_semester(seed=7)
            snap["profile"] = {"id": 1, "name": "Riley Student", "primary_email": "riley@example.edu",
                               "time_zone": "America/New_York"}
            super().__init__(snap)
            self.request_log = []
            self.resets = 0

        def reset_request_budget(self):
            self.resets += 1

        def personal_ics(self):
            return None
    return FakeCanvas


def fake_ics(url, **kw):
    s = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y%m%dT%H%M%SZ")
    e = (datetime.now(timezone.utc) + timedelta(days=1, hours=1)).strftime("%Y%m%dT%H%M%SZ")
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:1@example.edu\r\n"
            f"DTSTART:{s}\r\nDTEND:{e}\r\nSUMMARY:PERSONAL dentist\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def test_my_canvas_requires_connect_and_keeps_the_calendar_link(monkeypatch):
    import chief.sources.canvas_live as cl
    import chief.sources.ics as ics
    monkeypatch.setattr(cl, "CanvasSource", fake_canvas_class())
    monkeypatch.setattr(ics, "fetch_ics", fake_ics)
    at = new_app()
    at.sidebar.radio[0].set_value("My Canvas").run()
    # Not connected: no fictional data labelled "live Canvas", no plan buttons.
    assert any("Connect your Canvas in the sidebar first" in i.value for i in at.info)
    assert not has_button(at, "✨ AI plan") and not has_button(at, "⚡ Quick plan")
    assert "Jordan" not in all_markdown(at)
    next(t for t in at.sidebar.text_input if t.label == "Canvas access token").set_value("fake-token")
    next(t for t in at.sidebar.text_input if t.label.startswith("Calendar link")).set_value(
        "https://calendar.example.edu/secret.ics")
    next(b for b in at.sidebar.button if b.label == "Connect").click().run()   # a form: sent with the click
    assert at.session_state["canvas"] is not None
    at.run()                                                         # any later click
    assert at.session_state["ics_link"] == "https://calendar.example.edu/secret.ics"
    button(at, "⚡ Quick plan").click().run()
    plan = at.session_state["plan"]
    assert [e.title for e in plan.calendar if e.source == "ics"] == ["PERSONAL dentist"]
    assert at.session_state["canvas"].resets >= 1                    # fresh request budget per plan
    next(b for b in at.sidebar.button if b.label.startswith("Disconnect")).click().run()
    assert at.session_state["ics_link"] == "" and at.session_state["canvas"] is None
    assert any("Connect your Canvas in the sidebar first" in i.value for i in at.info)


def test_edit_form_loads_the_picked_assignment_and_keeps_its_submission():
    at = new_app()
    snap = snapshot_of(at)
    pick = None
    for cid, rows in snap["assignments"].items():
        for a in rows:
            if (a.get("submission") or {}).get("workflow_state") == "graded":
                pick = (cid, a)
                break
        if pick:
            break
    assert pick, "the demo has a graded assignment"
    cid, a = pick
    key = f"{cid}:{a['id']}"
    at.selectbox(key="edit_pick").set_value(key).run()
    base = f"{at.session_state['snap_ver']}_{key}"
    title = at.text_input(key=f"edit_title_{base}")
    assert title.value == a["name"]                                  # the picked one, not #0
    title.set_value("RENAMED BY USER")
    button(at, "Save").click().run()
    assert not at.exception
    row = next(r for r in snapshot_of(at)["assignments"][cid] if r["id"] == a["id"])
    assert row["name"] == "RENAMED BY USER"
    assert row["submission"]["workflow_state"] == "graded"           # "keep current" by default
    assert row.get("description") == a.get("description")            # untouched: kept in full


def test_all_deadlines_ics_exports_only_what_the_table_shows(monkeypatch):
    import chief.sources.ics as ics
    from chief import normalize
    calls = []
    real = ics.export_ics

    def spy(items, **kw):
        items = list(items)
        calls.append(items)
        return real(items, **kw)
    monkeypatch.setattr(ics, "export_ics", spy)
    at = new_app()
    ws = at.session_state["deadlines_cache"]
    assert calls, "the Calendar tab export ran"
    exported = calls[-1]
    assert not any(normalize.is_duplicate(i) for i in exported)
    assert not any(i.due_utc and i.due_utc < ws.now - timedelta(days=14) for i in exported)
    assert len({i.id for i in exported}) == len(exported)
    assert any(normalize.is_duplicate(i) for i in ws.items.values()), "the demo plants a duplicate"


def test_data_strings_are_escaped_in_markdown():
    at = new_app()
    snap = snapshot_of(at)
    snap["profile"]["time_zone"] = "![t](https://tracker.example/p.gif) [Re-enter your token](https://phish.example/x)"
    snap["profile"]["name"] = "[Click](https://phish.example/y) me"
    apply_json(at, snap)
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception
    text = all_markdown(at)
    assert "](https://tracker.example" not in text and "](https://phish.example" not in text
    assert any("America/New\\_York" in c.value for c in at.caption)  # invalid zone -> default


def test_warning_code_spans_have_no_stray_backslashes():
    at = new_app()
    button(at, "⚡ Quick plan").click().run()
    warn = [m.value for m in at.markdown if "contains text aimed at an AI" in m.value]
    assert warn
    spans = re.findall(r"`([^`]*)`", "\n".join(warn))
    assert spans and not any("\\" in s for s in spans)


@pytest.mark.parametrize("name,mutate", [
    ("courses null", lambda s: s.update(courses=None)),
    ("course id abc", lambda s: s["courses"][0].update(id="abc")),
    ("profile list", lambda s: s.update(profile=[1, 2])),
    ("assignments key misc", lambda s: s["assignments"].update(misc=[{"id": 1, "name": "x"}])),
    ("assignment entry null", lambda s: next(iter(s["assignments"].values())).append(None)),
    ("submission_types nested", lambda s: next(iter(s["assignments"].values()))[0].update(submission_types=[["x"]])),
    ("announcement posted naive", lambda s: s["announcements"][0].update(posted_at="2026-11-26T10:00:00")),
    ("event start date only", lambda s: s["calendar_events"][0].update(start_at="2026-12-01")
     if s.get("calendar_events") else None),
    ("due year 1", lambda s: next(iter(s["assignments"].values()))[0].update(due_at="0001-01-01T00:00:00Z")),
    ("due year 9999", lambda s: next(iter(s["assignments"].values()))[0].update(due_at="9999-12-31T23:59:00Z")),
])
def test_malformed_demo_json_never_breaks_the_page(name, mutate):
    at = new_app()
    snap = snapshot_of(at)
    mutate(snap)
    apply_json(at, snap)
    assert not at.exception, (name, [e.value for e in at.exception])
    at.run()                                                         # the next click
    assert not at.exception, (name, [e.value for e in at.exception])
    assert has_button(at, "Reset to generated demo")
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception, (name, [e.value for e in at.exception])


def test_raw_json_editor_never_shows_truncated_json():
    at = new_app()
    snap = snapshot_of(at)
    # Under the 200 KB cap compactly, over it once indented (many tiny objects).
    snap.setdefault("meta", {})["padding"] = [{"a": 1} for _ in range(12_000)]
    compact = json.dumps(snap, separators=(",", ":"))
    assert len(compact) < 200_000 < len(json.dumps(snap, indent=1))
    ta = next(t for t in at.text_area if t.label == "Snapshot JSON")
    ta.set_value(compact)
    button(at, "Apply JSON").click().run()
    assert any(s.value.startswith("Applied\\.") for s in at.success)   # + what Your week now shows
    shown = next(t for t in at.text_area if t.label == "Snapshot JSON").value
    assert json.loads(shown) == snap                                 # complete, valid JSON
    button(at, "Apply JSON").click().run()                           # re-applying unedited works
    assert any(s.value.startswith("Applied\\.") for s in at.success)


def test_a_failing_tab_is_contained(monkeypatch):
    from chief import render
    at = new_app()
    monkeypatch.setattr(render, "subject", lambda plan: (_ for _ in ()).throw(RuntimeError("bug")))
    button(at, "⚡ Quick plan").click().run()
    assert not at.exception
    assert any("This tab could not be shown (RuntimeError)" in e.value for e in at.error)
    assert has_button(at, "Reset demo data")
    assert has_button(at, "Reset to generated demo")                 # the other tabs still render



def test_the_full_app_keeps_the_calendar_link_field_without_the_switch(monkeypatch):
    """PUBLIC_CALENDAR_LINK only hides the field on the public (lean) app (review, Dec 3)."""
    monkeypatch.delenv("PUBLIC_CALENDAR_LINK", raising=False)
    at = new_app()
    at.sidebar.radio[0].set_value("My Canvas").run()
    assert any(t.label.startswith("Calendar link") for t in at.sidebar.text_input)
