"""Email gate, rendering escapes and spend/rate limits. No real email is sent (SMTP is faked)."""
from datetime import datetime, timezone

import pytest

from chief import mailer, render
from chief.agent import scorer_only_plan
from chief.budget import Ledger
from chief.sources.base import DemoSource
from chief.tools import Workspace

NY = "America/New_York"


def _plan():
    snap = {
        "profile": {"name": "Test", "primary_email": "t@example.edu", "time_zone": NY},
        "courses": [{"id": 1, "name": "FIN <b>1</b>", "course_code": "F1", "syllabus_body": ""}],
        "assignments": {"1": [
            {"id": 11, "name": "PS <img src=x onerror=alert(1)> [click](https://evil.example)", "due_at": "2026-12-04T04:59:00Z",
             "points_possible": 10, "submission_types": ["online_upload"],
             "html_url": "javascript:alert(1)", "submission": {"workflow_state": "unsubmitted"}},
        ]},
        "announcements": [], "calendar_events": [],
    }
    ws = Workspace(DemoSource(snap), datetime(2026, 11, 30, 15, tzinfo=timezone.utc), NY)
    return scorer_only_plan(ws)


def test_html_is_escaped_and_bad_links_dropped():
    plan = _plan()
    h = render.plan_html(plan, "footer")
    assert "<img" not in h and "javascript:" not in h
    assert "&lt;img src=x onerror=alert(1)&gt;" in h     # the literal title is shown, escaped
    assert 'href="javascript' not in h
    t = render.plan_text(plan)
    assert "javascript:" not in t
    md = render.plan_markdown(plan)
    assert "](javascript" not in md


def test_recipient_validation():
    assert mailer.valid_recipient("jordan.lee@example.edu")
    for bad in ["a@b", "x@evil.example\nBcc: y@z.com", "a,b@c.com", "", "a" * 300 + "@x.com"]:
        assert not mailer.valid_recipient(bad)


def test_rate_limits(tmp_path, monkeypatch):
    led = Ledger(tmp_path / "l.json")
    monkeypatch.setenv("MAIL_PER_SESSION_PER_HOUR", "1")
    mailer.check_limits(led, "s1", "a@example.edu")
    with pytest.raises(mailer.MailError):
        mailer.check_limits(led, "s1", "a@example.edu")


def test_shared_spend_caps(tmp_path):
    led = Ledger(tmp_path / "l.json")
    assert led.shared_allowed(1.0, 5.0)[0]
    led.add_shared_spend(1.2)
    ok, msg = led.shared_allowed(1.0, 5.0)
    assert not ok and "today" in msg


def test_send_uses_only_given_recipient(monkeypatch):
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent["host"] = host
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): sent["tls"] = True
        def login(self, u, p): sent["login"] = u
        def send_message(self, msg, to_addrs=None):
            sent["to_addrs"] = to_addrs
            sent["to_header"] = msg["To"]

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    for k, v in {"SMTP_HOST": "smtp.example.com", "SMTP_PORT": "587", "SMTP_USER": "u", "SMTP_PASSWORD": "p",
                 "SMTP_FROM": "sender@example.com"}.items():
        monkeypatch.setenv(k, v)
    plan = _plan()
    mailer.send("t@example.edu", render.subject(plan), render.plan_text(plan), render.plan_html(plan))
    assert sent["to_addrs"] == ["t@example.edu"] and sent["to_header"] == "t@example.edu" and sent["tls"]


def test_send_refuses_without_config(monkeypatch):
    for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(mailer.MailError):
        mailer.send("t@example.edu", "s", "t", "h")
