"""The scheduled priorities email: python -m chief.digest

Runs in the student's own PRIVATE copy of the repository (GitHub Actions, see
docs/SETUP.md), or on a laptop:

    python -m chief.digest [--demo] [--dry-run] [--no-ai] [--horizon-days N] [--out DIR]

It builds the same plan as the app (live Canvas, or the fictional demo student with
--demo; the AI agent when a key is set, else the plan computed by code only), renders it
with chief.render, attaches deadlines.ics, and sends it to EMAIL_TO, and only there.
--dry-run writes subject.txt, email.txt, email.html and deadlines.ics to ./digest_out/
instead of sending.

Environment (empty values count as unset; GitHub passes unset secrets as ""):
    CANVAS_URL, CANVAS_TOKEN          your Canvas (not needed with --demo)
    EMAIL_TO                          ONE address: the only recipient
    SMTP_HOST, SMTP_PORT (587/465), SMTP_USER, SMTP_PASSWORD, SMTP_FROM (default: SMTP_USER)
    PARLEY_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY   optional; none = code-only plan
    DIGEST_PROVIDER (parley|anthropic|openai), DIGEST_MODEL, DIGEST_RUN_CAP_USD (0.25)
    CANVAS_ALLOWED_HOSTS              default: the host of CANVAS_URL (it is your own job)

GitHub Actions logs can be read by anyone with access to the repository, so this prints
counts and status only: never plan contents, titles, course names, tokens or addresses.
Exit codes: 0 ok, 2 configuration missing or invalid, 1 any other failure.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

EXIT_OK, EXIT_FAIL, EXIT_CONFIG = 0, 1, 2

ENV_KEYS = ("CANVAS_URL", "CANVAS_TOKEN", "CANVAS_ALLOWED_HOSTS", "EMAIL_TO", "SMTP_HOST", "SMTP_PORT",
            "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "PARLEY_API_KEY", "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY", "DIGEST_PROVIDER", "DIGEST_MODEL", "DIGEST_RUN_CAP_USD")
KEY_ENV = {"parley": "PARLEY_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
DEFAULT_MODELS = {"parley": "gpt-5.4-mini", "anthropic": "claude-sonnet-5-5", "openai": "gpt-5.4-mini"}
DEFAULT_HORIZON = 7
ICS_DAYS_AHEAD = 120
OUT_FILES = ("subject.txt", "email.txt", "email.html", "deadlines.ics")
FOOTER = ("Sent by your own Semester chief of staff schedule (GitHub Actions in your private repository). "
          "To stop it, disable the workflow in that repository's Actions tab.")


class ConfigError(Exception):
    """A setting is missing or invalid. The message names the setting, never its value."""


def log(msg: str) -> None:
    print(f"digest: {msg}", flush=True)


def env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def clean_env() -> None:
    """Strip pasted whitespace and drop empty values, so "" behaves like unset."""
    for k in ENV_KEYS:
        v = os.environ.get(k)
        if v is None:
            continue
        if v.strip():
            os.environ[k] = v.strip()
        else:
            os.environ.pop(k, None)


# --------------------------------------------------------------------------- config

def canvas_host(url: str) -> str:
    raw = url.strip()
    if raw and "://" not in raw:
        raw = "https://" + raw
    try:
        return (urlsplit(raw).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def canvas_from_env(**kw):
    """CanvasSource for CANVAS_URL / CANVAS_TOKEN. The allow-list defaults to CANVAS_URL's
    own host: on your own runner, your school's Canvas is the one you mean."""
    from chief.sources.canvas_live import CanvasSource
    url, token = env("CANVAS_URL"), env("CANVAS_TOKEN")
    if not url or not token:
        raise ConfigError("CANVAS_URL and CANVAS_TOKEN must both be set (or use --demo).")
    host = canvas_host(url)
    if not host:
        raise ConfigError("CANVAS_URL is not a web address (example: https://canvas.example.edu).")
    allowed = [h.strip() for h in env("CANVAS_ALLOWED_HOSTS").split(",") if h.strip()] or [host]
    return CanvasSource(url, token, allowed_hosts=allowed, **kw)


def recipient_from_env(required: bool) -> str:
    """EMAIL_TO, which must hold exactly one valid address ("" when optional and unset)."""
    from chief import mailer
    to = env("EMAIL_TO")
    if not to:
        if required:
            raise ConfigError("EMAIL_TO is not set.")
        return ""
    if any(c in to for c in ",; \t\r\n") or to.count("@") != 1:
        raise ConfigError("EMAIL_TO must hold exactly one email address.")
    if not mailer.valid_recipient(to):
        raise ConfigError("EMAIL_TO is not a valid email address.")
    return to


def smtp_check() -> None:
    from chief import mailer
    if not env("SMTP_FROM") and "@" in env("SMTP_USER"):
        os.environ["SMTP_FROM"] = env("SMTP_USER")   # Gmail and most providers: same address
    missing = [k for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM") if not env(k)]
    if missing or not mailer.smtp_configured():
        raise ConfigError("email sending is not configured: set " + ", ".join(missing or ["SMTP_*"]) + ".")
    port = env("SMTP_PORT") or "587"
    if not (port.isascii() and port.isdigit() and 0 < int(port) < 65536):
        raise ConfigError("SMTP_PORT must be a port number (587 or 465).")


def llm_from_env():
    """LLMConfig from the first key found (or DIGEST_PROVIDER's), or None for code only."""
    from chief.llm import LLMConfig
    provider = env("DIGEST_PROVIDER").lower()
    if provider:
        if provider not in KEY_ENV:
            raise ConfigError("DIGEST_PROVIDER must be parley, anthropic or openai.")
        if not env(KEY_ENV[provider]):
            raise ConfigError(f"DIGEST_PROVIDER is {provider} but {KEY_ENV[provider]} is not set.")
    else:
        provider = next((p for p, k in KEY_ENV.items() if env(k)), "")
        if not provider:
            return None
    model = env("DIGEST_MODEL") or DEFAULT_MODELS[provider]
    return LLMConfig(provider=provider, api_key=env(KEY_ENV[provider]), model=model)


def run_cap() -> float:
    try:
        return max(0.01, min(float(env("DIGEST_RUN_CAP_USD") or 0.25), 2.0))
    except ValueError:
        return 0.25


# --------------------------------------------------------------------------- plan

def _rerank(ws, horizon: int) -> None:
    """Rank with a horizon other than the default 7 days ("due soon" = next N days)."""
    from chief import normalize, scorer
    normalize.dedupe(list(ws.items.values()))
    ws.ranked = scorer.rank(list(ws.items.values()), ws.now, ws.tzname, horizon_days=horizon)


def make_plan(src, *, cfg, horizon: int, now: Optional[datetime] = None):
    """(plan, workspace) for `src`: the agent when `cfg` is set (it never raises and falls
    back to code only), else the code-only plan."""
    from chief.agent import build_plan, run_agent, scorer_only_plan
    from chief.budget import RunLimits
    from chief.dates import DEFAULT_TZ, get_tz, utcnow
    from chief.tools import Workspace

    prof = src.profile()
    prof = prof if isinstance(prof, dict) else {}
    tzname = get_tz(str(prof.get("time_zone") or DEFAULT_TZ)).key
    ws = Workspace(source=src, now=now or utcnow(), tzname=tzname)
    if cfg is None:
        plan = scorer_only_plan(ws)
        if horizon != DEFAULT_HORIZON:
            _rerank(ws, horizon)
            plan = build_plan(ws, "scorer_only")
    else:
        plan = run_agent(ws, cfg, RunLimits(max_cost_usd=run_cap()))
        if horizon != DEFAULT_HORIZON:
            _rerank(ws, horizon)
            plan = build_plan(ws, plan.mode, plan.usage)
    if _public_finals():
        # MIT courses whose final is in exam week: the date a course announced (as in the app), else the same
        # "date not added yet" lines (no pasted schedule here: the email never sees the student's paste)
        from chief import finals
        week = finals.exam_week(ws.now)
        open_ = finals.tbd_courses(ws.courses.values(), week, [], ws.items.values())   # no Canvas date either
        announced = {cid: v for cid, v in finals.from_announcements(ws.announcements.values(), ws.courses, week,
                                                                     ws.tzname).items() if cid in open_}
        for cid, (f, when) in announced.items():
            if not f.started(ws.now, ws.tzname):
                it = finals.item_for(f, ws.courses[cid], ws.tzname, announced=when)
                ws.items[it.id] = it
        ws.finals_tbd = {cid: v for cid, v in open_.items() if cid not in announced}
        if announced:                     # new exams: rank again (dedupe included)
            if horizon != DEFAULT_HORIZON:
                _rerank(ws, horizon)
            else:
                ws.rank()
        if ws.finals_tbd or announced:
            new = build_plan(ws, plan.mode, plan.usage)
            new.trace, new.warnings, new.flags = plan.trace, plan.warnings, plan.flags
            plan = new
    return plan, ws


def _public_finals() -> bool:
    """The app's PUBLIC_FINALS switch ("0" turns the finals lines off)."""
    return os.environ.get("PUBLIC_FINALS", "1").strip().lower() not in {"0", "false", "no", "off"}


def calendar_items(ws) -> list:
    """Open dated items from yesterday to ICS_DAYS_AHEAD days out (export_ics drops done
    work and duplicates itself)."""
    lo, hi = ws.now - timedelta(days=1), ws.now + timedelta(days=ICS_DAYS_AHEAD)
    return [it for it in ws.items.values() if it.due_utc is not None and lo <= it.due_utc <= hi]


def render_email(plan, ws) -> tuple[str, str, str, str]:
    """(subject, text, html, ics)."""
    from chief import render
    from chief.sources.ics import export_ics
    return (render.subject(plan), render.plan_text(plan, FOOTER), render.plan_html(plan, FOOTER),
            export_ics(calendar_items(ws), tzname=plan.tzname))


def write_outputs(out_dir: Path, subject: str, text: str, html_body: str, ics: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, body in zip(OUT_FILES, (subject + "\n", text, html_body, ics)):
        (out_dir / name).write_text(body, encoding="utf-8")


# --------------------------------------------------------------------------- CLI

def parse_args(argv: Optional[list[str]]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m chief.digest",
                                 description="Build your priorities plan and email it to EMAIL_TO.")
    ap.add_argument("--demo", action="store_true", help="use the fictional demo student instead of Canvas")
    ap.add_argument("--dry-run", action="store_true", help="write the email to --out instead of sending it")
    ap.add_argument("--no-ai", action="store_true", help="plan computed by code only, even if a key is set")
    ap.add_argument("--horizon-days", type=int, default=DEFAULT_HORIZON,
                    help="how many days ahead count as 'due soon' (1-30, default 7)")
    ap.add_argument("--out", default="digest_out", help="folder for --dry-run (default: ./digest_out)")
    return ap.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    horizon = max(1, min(int(args.horizon_days), 30))
    clean_env()

    # 1. Configuration: everything is checked before anything is fetched or sent.
    try:
        to = recipient_from_env(required=not args.dry_run)
        if not args.dry_run:
            smtp_check()
        cfg = None if args.no_ai else llm_from_env()
        if args.demo:
            from chief.sources.base import DemoSource
            from chief.synth import make_semester
            src = DemoSource(make_semester())
        else:
            src = canvas_from_env()
    except ConfigError as e:
        log(f"configuration: {e} See docs/SETUP.md.")
        return EXIT_CONFIG
    except Exception as e:  # e.g. SourceError: the Canvas URL was refused
        from chief.sources.base import SourceError
        log(f"configuration: {e}" if isinstance(e, SourceError) else f"configuration error ({type(e).__name__}).")
        return EXIT_CONFIG

    # 2. Plan, email, calendar file.
    from chief import mailer
    from chief.sources.base import SourceError
    try:
        plan, ws = make_plan(src, cfg=cfg, horizon=horizon)
        cost = float((plan.usage or {}).get("cost_usd") or 0.0)
        log(f"plan ready: source={'demo' if args.demo else 'canvas'} mode={plan.mode} courses={len(ws.courses)} "
            f"items={len(ws.items)} priorities={len(plan.entries)} more={len(plan.more)} "
            f"no_date={len(plan.no_date)} flagged={len(plan.flags)} warnings={len(plan.warnings)}"
            + (f" ai_cost_usd={cost:.4f}" if cfg is not None else ""))
        subject, text, html_body, ics = render_email(plan, ws)
        n_events = ics.count("BEGIN:VEVENT")
        if args.dry_run:
            write_outputs(Path(args.out), subject, text, html_body, ics)
            log(f"dry run: wrote {len(OUT_FILES)} files to {args.out}/ ({n_events} calendar events); nothing sent.")
            return EXIT_OK
        mailer.send(to, subject, text, html_body,
                    attachments=[("deadlines.ics", ics.encode("utf-8"), "text/calendar")])
        log(f"sent: 1 email to EMAIL_TO with deadlines.ics ({n_events} calendar events).")
        return EXIT_OK
    except SourceError as e:
        log(f"Canvas: {e}")
    except mailer.MailError as e:
        log(f"email: {e}")
    except Exception as e:  # never print a traceback: it could carry course data into the logs
        log(f"failed ({type(e).__name__}).")
    return EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
