# Semester chief of staff

**Live app: https://semester-chief-of-staff.streamlit.app** (opens on the fictional demo student; no login needed)

Students lose time moving between **Canvas, their files, their calendar and their inbox**. This project connects them: Canvas → *(optional)* a cloud folder mirror (Google Drive by default, any [rclone](https://rclone.org) remote) → an agent that uses the course data as context to work out **what to do now and why** → a priorities email, with a calendar file (`.ics`) attached, on the schedule the student describes in one sentence. Every piece is swappable. Built for the 15.776 Hands-on Deep Learning hackathon (HODLHack, Dec 2026); open source.

The website has two jobs:

1. **Try it.** The agent on the fictional demo student (8 courses, planted traps), or on your own Canvas with a read-only token kept in your session's memory only. Tabs: **Priorities** (*Do now* / *Not urgent*, check in with one sentence: "done with problem set 6", "essay draft by Friday"), **Calendar** (every deadline plus your own, as `.ics`), **Make it automatic**, **Under the hood** (trace, evals, editable demo data, how it works).
2. **Make it automatic.** Describe your schedule ("every Sunday at 6pm"); the site writes the GitHub Actions workflow for **your own private copy** of this repository (*Use this template → Private*) and a copy-paste prompt so Claude Code can do the setup for you. Plain guide: **[docs/SETUP.md](docs/SETUP.md)** (5-10 minutes).

Nothing personal is stored on our server: tokens, check-ins and your own deadlines live in your browser session; the automatic email runs on your GitHub account with your own secrets.

Also: **use it from your own Claude** with `mcp_server.py` (Claude Desktop or Claude Code, same tools).

## What it does that Canvas doesn't

| Today | With the agent |
|---|---|
| Open 8 courses, read syllabi and announcements, copy dates into a list, redo it weekly | One click: ~20 s, ~$0.015 on gpt-5.4-mini |
| Exams and milestones that live only in a syllabus PDF get missed | The agent reads every syllabus; code verifies each quoted date |
| Canvas' calendar feed has lectures, not deadlines | Download all deadlines as `.ics` (import into Outlook/Google/Apple) |
| "Due 11:59 PM" shows up on the wrong day; duplicates; done work still listed | Timezone-correct, de-duplicated, submitted work removed |
| No sense of what to start first | A transparent scoring rule (lead time, points, proximity) with the reasons shown |
| Redo it every week | An email on your schedule, from your own private copy (GitHub Actions, free), with the `.ics` attached |

## How it works

`agent = loop + prompt + tools` ([chief/agent.py](chief/agent.py), [chief/prompt.py](chief/prompt.py), [chief/tools.py](chief/tools.py)).

1. The model calls `list_courses`, then `get_assignments` and `get_syllabus` for every course, `get_announcements`, `get_calendar`.
2. For deadlines that are only in a syllabus it calls `add_syllabus_deadline` with a verbatim quote; **code** checks the quote exists and parses the date ([chief/dates.py](chief/dates.py)).
3. `rank_priorities` runs the deterministic scorer ([chief/scorer.py](chief/scorer.py)). The model cannot change the order.
4. The model writes a summary, a "why now" and a first step per priority (`submit_plan`). The app renders dates, links and order from data ([chief/render.py](chief/render.py)).
5. Safety net: every course's assignments are ranked even if the model skipped one; if the model fails or hits a cap, the plan falls back to code only.

Untrusted text (announcements, descriptions, syllabi) is wrapped in `<untrusted>` tags and scanned for instructions aimed at an AI, including text hidden with CSS ([chief/guard.py](chief/guard.py)). Found instructions are flagged in the plan and ignored.

## Run it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py
```

The demo, the code-only plan, check-ins, the Calendar tab and Make it automatic work with no key. For the AI plan, paste a key in the sidebar (MIT Parley, Anthropic or OpenAI), or set the shared key in `.streamlit/secrets.toml` (see [.streamlit/secrets.toml.example](.streamlit/secrets.toml.example)).

Tests and evals (free):

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m evals.run_evals
```

Agent evals (paid, ~$0.20 for all cases on gpt-5.4-mini):

```bash
PARLEY_API_KEY=... .venv/bin/python -m evals.run_evals --agent
```

## Deploy (Streamlit Community Cloud, free)

1. share.streamlit.io → **Create app** → this repo, branch `main`, file `app.py`, Python 3.12.
2. **Advanced settings → Secrets**: paste what you need from `.streamlit/secrets.toml.example` (owner passcode, owner key and email allow-list, shared model key with caps, SMTP sender, allowed Canvas hosts). Everything is optional.
3. Deploy. The URL is what goes on Canvas.

## Connect your own Claude (MCP)

```bash
# demo data
claude mcp add semester-chief -- python /path/to/semester-chief-of-staff/mcp_server.py
# your Canvas (token stays on your machine)
claude mcp add semester-chief -e CANVAS_URL=https://canvas.mit.edu -e CANVAS_TOKEN=... -- python /path/to/mcp_server.py
```

Then ask: *"What should I work on this week?"* Claude Desktop: add the same command under `mcpServers` in its config.

## Safety

| Risk | What we do |
|---|---|
| Prompt injection (announcements, descriptions, syllabi) | Wrapped as untrusted, scanned (incl. hidden text), flagged; order, dates, links and recipient are set by code, so following an injection cannot change them |
| Irreversible actions | Only one exists (email). The model has no send tool; the human sends after reading the exact preview; rate limits; demo mode never sends |
| **Email allow-list** | The site sends real email **only to the addresses in `OWNER_EMAILS`** (a server secret). No recipient is ever typed: it is the address Canvas reports for the token owner (sent only if it is on the list) or, in owner mode, picked from the list. Everyone else gets the preview, the downloads, and *Make it automatic* (their own sender, their own schedule) |
| **Owner mode** | A passcode (`OWNER_PASSCODE`, 12+ characters, compared in constant time; 5 tries per session, 10 per visitor, 30 per hour in total) unlocks the owner's model key and the allow-listed addresses for that browser session only. The typed passcode is cleared at once; a reload or *Lock* ends it. Owner runs keep the per-run cap and an hourly limit. Without the secret, the panel is not shown |
| Credentials | Canvas token and API keys live in session memory only; never stored, logged or shown in traces; GET-only Canvas calls; Canvas host allow-list |
| The automatic email | Runs in the student's **private** copy with their own secrets; logs print counts only (no titles, names, addresses or tokens); the public template only runs by hand and stops early without secrets (`permissions: contents: read`); the Drive copy never deletes (`rclone copy`) |
| SSRF via calendar/Canvas links | https only, public IPs only (checked again after every redirect), size and time limits |
| Cost / latency blow-up | Per run: 14 model calls, 45 tool calls, $0.25, 150 s. Per session: 6 agent runs/hour; on the shared key also 12/hour per visitor and 40/hour overall, each run reserves its $0.25 cap up front, plus daily and total dollar caps. Free recomputes and check-ins: 40/hour per session |
| Rendering attacks (HTML/Markdown in titles) | All data escaped before display; links only from data, only https, and only for live Canvas (the demo's links stay plain text) |

Details and known limitations: [docs/RED_TEAM.md](docs/RED_TEAM.md). Design decisions and history: [docs/CONTEXT.md](docs/CONTEXT.md).

## Repo map

```
app.py                 Streamlit UI (tabs: Priorities, Calendar, Make it automatic, Under the hood)
mcp_server.py          the same tools over MCP for your own Claude
.github/workflows/     semester-chief.yml: the template workflow (runs by hand only; your copy gets a schedule)
chief/
  agent.py             loop, caps, fallback, Plan
  prompt.py            system prompt
  tools.py             the agent's tools + Workspace
  scorer.py            deterministic priority scorer
  checkin.py           check-ins ("done with ...", "... by Friday"), read by code
  dates.py             timezones, display format, syllabus date parser
  guard.py             HTML->text, injection scan, output cleaning
  normalize.py         Canvas JSON -> items, kind guessing, de-duplication
  llm.py               Parley/OpenAI and Anthropic providers, pricing
  budget.py            run limits, spend ledger, rate limits
  mailer.py            gated email (+ .ics attachment)
  render.py            plan -> markdown / text / html
  schedule.py          "every Sunday at 6pm" -> UTC cron, workflow file, Claude Code setup prompt
  digest.py            the scheduled priorities email (python -m chief.digest)
  sync.py              Canvas files -> a folder, for the cloud mirror (python -m chief.sync)
  netguard.py          SSRF checks
  synth.py             synthetic semester generator (demo student)
  sources/             demo snapshot, live Canvas, ICS calendar
evals/                 held-out cases, runner, results
tests/                 offline tests
docs/                  setup guide, context, red-team notes, video script, one-pager
```

## Team

Thom, Evan, Nazar, Alexandre (15.776, Fall 2026). See [START_HERE.md](START_HERE.md) for how we work.
