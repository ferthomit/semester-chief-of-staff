"""Turn a Plan into Markdown (download), plain text and HTML (email).

Every string from data or from the model is escaped. Links come only from item URLs in
the data, and only https links are shown: URLs and addresses written inside titles,
course names or warnings are defanged ('evil[.]example', 'ta [at] ...') so a mail client
or Markdown viewer cannot turn them into links.
"""
from __future__ import annotations

import html
import re
from datetime import timedelta

from .agent import Plan
from .claims import NOTE as CLAIM_NOTE, has_claim
from .dates import fmt_local, to_local
from .guard import defang
from .scorer import BUCKET_LABEL

APP_NAME = "Semester chief of staff"


def _safe_url(u: str | None) -> str | None:
    return u if isinstance(u, str) and u.startswith("https://") and len(u) < 500 and not any(c in u for c in '"<> \n') else None


def _mdesc(s: str) -> str:
    """Escape text for a Markdown file: no raw HTML, links, images or table breaks."""
    s = html.escape(str(s or ""), quote=False).replace("|", "/").replace("\n", " ")
    return re.sub(r"([\\`*_\[\]!#])", r"\\\1", s)


def _more_line(plan: Plan) -> str:
    """'3 more due this week' when the plan has more items than it shows (else "")."""
    more = list(getattr(plan, "more", None) or [])
    if not more:
        return ""
    due = sum(1 for r in more if r.bucket in ("overdue", "today", "this_week"))
    if due == len(more):
        what = f"{len(more)} more due this week"
    elif due:
        what = f"{len(more)} more due this week or to start soon"
    else:
        what = f"{len(more)} more to start soon"
    return f"{what} (not shown here; see the Calendar tab in the app, or the attached calendar file)."


def _group(flags: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for f in flags:
        out.setdefault(f["ref"], []).append(f)
    return out


def date_range(plan: Plan) -> str:
    start = to_local(plan.generated_utc, plan.tzname)
    end = start + timedelta(days=6)
    return f"{start.strftime('%a')} {start.strftime('%b')} {start.day} – {end.strftime('%a')} {end.strftime('%b')} {end.day}"


def subject(plan: Plan) -> str:
    return f"Your plan for {date_range(plan)}"


def plan_text(plan: Plan, footer: str = "") -> str:
    lines = [f"{APP_NAME}: {date_range(plan)}", "", defang(plan.summary), ""]
    more = _more_line(plan)
    if plan.entries:
        lines.append("PRIORITIES")
        for i, e in enumerate(plan.entries, 1):
            it = e.ranked.item
            due = fmt_local(it.due_utc, plan.tzname, it.time_known) if it.due_utc else "no date"
            lines.append(f"{i}. [{BUCKET_LABEL[e.ranked.bucket]}] {defang(it.course_name)}: {defang(it.title)} (due {due})")
            if has_claim(it):
                lines.append(f"   Check this date: {CLAIM_NOTE}.")
            lines.append(f"   Why: {defang(e.why)}")
            lines.append(f"   First step: {defang(e.first_step)}")
            if _safe_url(it.url):
                lines.append(f"   {it.url}")
        if more:
            lines.append(f"+ {more}")
        lines.append("")
    elif more:
        lines += [f"+ {more}", ""]
    if plan.no_date:
        lines.append("GRADED, NO DATE IN CANVAS (check the syllabus)")
        for r in plan.no_date:
            lines.append(f"- {defang(r.item.course_name)}: {defang(r.item.title)}")
        lines.append("")
    if plan.flags or plan.warnings:
        lines.append("WARNINGS")
        for ref, fs in _group(plan.flags).items():
            rules = ", ".join(sorted({f["rule"].replace("_", " ") for f in fs}))
            lines.append(f"- {defang(fs[0]['course'])}: {defang(ref)} contains text aimed at an AI ({rules}). Ignored.")
        for w in plan.warnings:
            lines.append(f"- {'AI note: ' if w in plan.model_warnings else ''}{defang(w)}")
        lines.append("")
    if footer:
        lines += ["--", footer]
    return "\n".join(lines)


def plan_markdown(plan: Plan) -> str:
    md = [f"# Plan for {date_range(plan)}", "", _mdesc(defang(plan.summary)), ""]
    if plan.entries:
        md += ["| # | When | Course | Item | Why | First step |", "|---|---|---|---|---|---|"]
        for i, e in enumerate(plan.entries, 1):
            it = e.ranked.item
            due = fmt_local(it.due_utc, plan.tzname, it.time_known) if it.due_utc else "no date"
            title = _mdesc(defang(it.title))
            if _safe_url(it.url):
                title = f"[{title}]({it.url.replace('(', '%28').replace(')', '%29')})"
            if has_claim(it):
                due += f" ⚠️ {CLAIM_NOTE}"
            md.append(f"| {i} | {due} | {_mdesc(defang(it.course_name))} | {title} | "
                      f"{_mdesc(defang(e.why))} | {_mdesc(defang(e.first_step))} |")
    more = _more_line(plan)
    if more:
        md += ["", _mdesc(more)]
    return "\n".join(md) + "\n"


def plan_html(plan: Plan, footer: str = "") -> str:
    esc = html.escape
    rows = []
    for i, e in enumerate(plan.entries, 1):
        it = e.ranked.item
        due = fmt_local(it.due_utc, plan.tzname, it.time_known) if it.due_utc else "no date"
        url = _safe_url(it.url)
        title = f'<a href="{esc(url)}">{esc(defang(it.title))}</a>' if url else esc(defang(it.title))
        color = {"overdue": "#b42318", "today": "#b54708"}.get(e.ranked.bucket, "#344054")
        claim = f'<div style="font-size:12px;color:#b54708">⚠️ {esc(CLAIM_NOTE)}</div>' if has_claim(it) else ""
        rows.append(
            f'<tr><td style="padding:8px 6px;vertical-align:top;color:#667085">{i}</td>'
            f'<td style="padding:8px 6px;vertical-align:top">'
            f'<div style="font-size:12px;color:{color};font-weight:600">{esc(BUCKET_LABEL[e.ranked.bucket])} · due {esc(due)}</div>'
            f'{claim}'
            f'<div style="font-weight:600">{esc(defang(it.course_name))}: {title}</div>'
            f'<div style="color:#475467">{esc(defang(e.why))}</div>'
            f'<div style="color:#475467"><b>First step:</b> {esc(defang(e.first_step))}</div></td></tr>')
    more = _more_line(plan)
    if more:
        rows.append(f'<tr><td></td><td style="padding:8px 6px;color:#b54708;font-weight:600">+ {esc(more)}</td></tr>')
    warn = "".join(
        f"<li>{esc(defang(fs[0]['course']))}: <code>{esc(defang(ref))}</code> contains text aimed at an AI "
        f"({esc(', '.join(sorted({f['rule'].replace('_', ' ') for f in fs})))}). Ignored.</li>"
        for ref, fs in _group(plan.flags).items()) + "".join(f"<li>{esc(defang(w))}</li>" for w in plan.warnings)
    nodate = "".join(f"<li>{esc(defang(r.item.course_name))}: {esc(defang(r.item.title))}</li>" for r in plan.no_date)
    return (
        '<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:640px;color:#101828">'
        f'<h2 style="margin:0 0 4px">Your plan for {esc(date_range(plan))}</h2>'
        f'<p style="color:#475467">{esc(defang(plan.summary))}</p>'
        f'<table style="border-collapse:collapse;width:100%">{"".join(rows) or "<tr><td>Nothing due.</td></tr>"}</table>'
        + (f'<h3>Graded, no date in Canvas</h3><ul>{nodate}</ul>' if nodate else "")
        + (f'<h3>Warnings</h3><ul>{warn}</ul>' if warn else "")
        + (f'<p style="color:#98a2b3;font-size:12px;margin-top:24px">{esc(footer)}</p>' if footer else "")
        + "</div>"
    )
