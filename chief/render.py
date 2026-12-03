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
from .summary import SYLLABUS_ONLY, horizon_text, more_line, past_line
from .dates import fmt_local, to_local
from .guard import defang
from .scorer import BUCKET_LABEL

APP_NAME = "Semester chief of staff"


def _safe_url(u: str | None) -> str | None:
    return u if isinstance(u, str) and u.startswith("https://") and len(u) < 500 and not any(c in u for c in '"<> \n') else None


def _mdesc(s: str) -> str:
    """Escape text for a Markdown file: no raw HTML, links, images, strikethrough or table breaks."""
    s = html.escape(str(s or ""), quote=False).replace("|", "/").replace("\n", " ")
    return re.sub(r"([\\`*_\[\]!#~])", r"\\\1", s)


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
    end = start + timedelta(days=7)          # same 7 days as "Priorities by <day>"
    return f"{start.strftime('%a')} {start.strftime('%b')} {start.day} – {end.strftime('%a')} {end.strftime('%b')} {end.day}"


def subject(plan: Plan) -> str:
    return f"Your plan for {date_range(plan)}"


def _week_lines(plan: Plan) -> list[tuple[str, list]]:
    """[(heading, [Line])] of the week summary, plus the items whose date an announcement may
    change that the summary does not list (so the email never hides a 'check this date')."""
    w = plan.week
    return [(w.urgent_title, w.urgent), ("Important, not urgent", w.important)] if w else []


def _tag_text(tags: list[str]) -> str:
    named = {"check this date": CLAIM_NOTE, "check the syllabus date": "the syllabus date may be wrong: check it",
             SYLLABUS_ONLY: "only in the syllabus, not in Canvas: the date may be wrong, check it"}
    return ", ".join(named.get(t, t) for t in tags)


def _unlisted_claims(plan: Plan) -> list:
    listed = {ln.item_id for _, lines in _week_lines(plan) for ln in lines}
    pool = [e.ranked.item for e in plan.entries] + [r.item for r in list(plan.more) + list(plan.later)]
    seen, out = set(), []
    for it in pool:
        if has_claim(it) and it.id not in listed and it.id not in seen:
            seen.add(it.id)
            out.append(it)
    return out


def _first_steps(plan: Plan) -> list[tuple[str, str]]:
    """(title, first step) for the urgent lines that have one from the model."""
    by_id = {e.ranked.item.id: e for e in plan.entries}
    out = []
    for ln in (plan.week.urgent if plan.week else []):
        e = by_id.get(ln.item_id)
        if e is not None and e.from_model and e.first_step:
            out.append((e.ranked.item.title, e.first_step))
    return out


def plan_text(plan: Plan, footer: str = "") -> str:
    """The email: the week in the student's weekly-plan format, the AI's first steps for the
    urgent items, then the warnings. Short on purpose."""
    lines = [f"{APP_NAME}: {date_range(plan)}", ""]
    if plan.week and plan.week.incomplete:
        lines += ["Some courses could not be loaded, so this list may be incomplete.", ""]
    for heading, items in _week_lines(plan):
        lines.append(heading)
        lines += [f"{i}. {defang(ln.text)}" + (f" ({_tag_text(ln.tags)})" if ln.tags else "")
                  for i, ln in enumerate(items, 1)] or ["Nothing here."]
        if plan.week is not None and items is plan.week.urgent and plan.week.more_urgent:
            lines.append(defang(more_line(plan.week)))
        lines.append("")
    if plan.week and plan.week.calendar:
        lines += ["From your calendar"] + [f"- {defang(c)}" for c in plan.week.calendar] + [""]
    if plan.week and plan.week.horizon:
        lines += ["On the horizon"] + [f"- {defang(horizon_text(ln))}" + (f" ({_tag_text(ln.tags)})" if ln.tags else "")
                                       for ln in plan.week.horizon] + [""]
    if plan.week and plan.week.exams:
        lines += ["Exam dates: " + defang(", ".join(plan.week.exams)), ""]
    if plan.week and plan.week.past:
        lines += [defang(past_line(plan.week)), ""]
    more = _more_line(plan)
    if more:
        lines += [f"+ {more} (see the app)", ""]
    unlisted = _unlisted_claims(plan)
    if unlisted:
        lines += ["Check these dates (an announcement may change them): "
                  + "; ".join(f"{defang(it.course_name)}: {defang(it.title)}" for it in unlisted), ""]
    steps = _first_steps(plan)
    if steps:
        lines.append("FIRST STEPS (written by the AI; dates and order are set by code)")
        lines += [f"- {defang(t)}: {defang(s)}" for t, s in steps]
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
    return "\n".join(lines).rstrip() + "\n"


def plan_markdown(plan: Plan) -> str:
    md = [f"# Plan for {date_range(plan)}", ""]
    for heading, items in _week_lines(plan):
        md.append(f"## {_mdesc(heading)}")
        md += [f"{i}. {_mdesc(defang(ln.text))}" + (f" ({_mdesc(_tag_text(ln.tags))})" if ln.tags else "")
               for i, ln in enumerate(items, 1)] or ["Nothing here."]
        md.append("")
    if plan.week and plan.week.exams:
        md += [f"**Exam dates:** {_mdesc(defang(', '.join(plan.week.exams)))}", ""]
    if plan.week and plan.week.past:
        md += [_mdesc(defang(past_line(plan.week))), ""]
    # Past deadlines Canvas marks missing are only the "check it" line above, never row 1.
    entries = [e for e in plan.entries if e.ranked.bucket != "overdue"]
    if entries:
        md += ["## Details", "", "| # | When | Course | Item | Why | First step |", "|---|---|---|---|---|---|"]
        for i, e in enumerate(entries, 1):
            it = e.ranked.item
            due = fmt_local(it.due_utc, plan.tzname, it.time_known, plan.generated_utc) if it.due_utc else "no date"
            title = _mdesc(defang(it.title))
            if _safe_url(it.url):
                title = f"[{title}]({it.url.replace('(', '%28').replace(')', '%29')})"
            if has_claim(it):
                due += f" ⚠️ {CLAIM_NOTE}"
            if it.source == "syllabus":
                due += f" ({SYLLABUS_ONLY})"
            md.append(f"| {i} | {due} | {_mdesc(defang(it.course_name))} | {title} | "
                      f"{_mdesc(defang(e.why))} | {_mdesc(defang(e.first_step))} |")
    more = _more_line(plan)
    if more:
        md += ["", _mdesc(more)]
    # Announced date changes for items not in the table (e.g. a past missing item): as in the email.
    in_table = {e.ranked.item.id for e in entries}
    unlisted = [it for it in _unlisted_claims(plan) if it.id not in in_table]
    if unlisted:
        md += ["", _mdesc("Check these dates (an announcement may change them): "
                          + "; ".join(f"{defang(it.course_name)}: {defang(it.title)}" for it in unlisted))]
    return "\n".join(md) + "\n"


def plan_html(plan: Plan, footer: str = "") -> str:
    esc = html.escape
    blocks = []
    for heading, items in _week_lines(plan):
        lis = "".join(
            f'<li style="margin:2px 0">{esc(defang(ln.text))}'
            + (f' <span style="color:#b54708">({esc(_tag_text(ln.tags))})</span>' if ln.tags else "") + "</li>"
            for ln in items) or "<li>Nothing here.</li>"
        blocks.append(f'<h3 style="margin:14px 0 4px">{esc(heading)}</h3><ol style="margin:0;padding-left:22px">{lis}</ol>')
        if plan.week is not None and items is plan.week.urgent and plan.week.more_urgent:
            blocks.append(f'<p style="margin:4px 0 0;color:#475467">{esc(defang(more_line(plan.week)))}</p>')
    if plan.week and plan.week.exams:
        blocks.append(f'<p style="margin:12px 0 0"><b>Exam dates:</b> {esc(defang(", ".join(plan.week.exams)))}</p>')
    if plan.week and plan.week.past:
        blocks.append(f'<p style="margin:12px 0 0;color:#475467">{esc(defang(past_line(plan.week)))}</p>')
    more = _more_line(plan)
    if more:
        blocks.append(f'<p style="color:#b54708;font-weight:600">+ {esc(more)} (see the app)</p>')
    unlisted = _unlisted_claims(plan)
    if unlisted:
        blocks.append('<p style="color:#b54708">Check these dates (an announcement may change them): '
                      + esc("; ".join(f"{defang(it.course_name)}: {defang(it.title)}" for it in unlisted)) + "</p>")
    steps = _first_steps(plan)
    if steps:
        blocks.append('<h3 style="margin:14px 0 4px">First steps <span style="font-weight:400;color:#667085;font-size:12px">'
                      '(written by the AI; dates and order are set by code)</span></h3><ul style="margin:0;padding-left:22px">'
                      + "".join(f"<li>{esc(defang(t))}: {esc(defang(s))}</li>" for t, s in steps) + "</ul>")
    warn = "".join(
        f"<li>{esc(defang(fs[0]['course']))}: <code>{esc(defang(ref))}</code> contains text aimed at an AI "
        f"({esc(', '.join(sorted({f['rule'].replace('_', ' ') for f in fs})))}). Ignored.</li>"
        for ref, fs in _group(plan.flags).items()) + "".join(
        f"<li>{'AI note: ' if w in plan.model_warnings else ''}{esc(defang(w))}</li>" for w in plan.warnings)
    return (
        '<div style="font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;max-width:640px;color:#101828">'
        f'<h2 style="margin:0 0 4px">Your plan for {esc(date_range(plan))}</h2>'
        + "".join(blocks)
        + (f'<h3>Warnings</h3><ul>{warn}</ul>' if warn else "")
        + (f'<p style="color:#98a2b3;font-size:12px;margin-top:24px">{esc(footer)}</p>' if footer else "")
        + "</div>"
    )
