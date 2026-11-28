# Semester chief of staff

**Live app: https://semester-chief-of-staff.streamlit.app** (opens on the fictional demo student; no login needed)

An agent that reads every one of a student's Canvas courses (assignments, syllabi, announcements, calendar), works out **what to do now and why**, and hands back a short, ranked plan with a first step for each item. Built for the 15.776 Hands-on Deep Learning hackathon (HODLHack, Dec 2026); open source.

- **Try it without credentials:** the app opens on a fictional student with 8 courses and planted traps. Edit that student in the *Demo data* tab to try to break it.
- **Use it for real:** paste a Canvas access token (read-only, kept in memory for your session only), optionally a calendar link, and get your own plan, a calendar file with every deadline, and an email to yourself.
- **Use it from your own Claude:** run `mcp_server.py` and connect Claude Desktop or Claude Code to the same tools.

## What it does that Canvas doesn't

| Today | With the agent |
|---|---|
| Open 8 courses, read syllabi and announcements, copy dates into a list, redo it weekly | One click: ~20 s, ~$0.015 on gpt-5.4-mini |
| Exams and milestones that live only in a syllabus PDF get missed | The agent reads every syllabus; code verifies each quoted date |
| Canvas' calendar feed has lectures, not deadlines | Download all deadlines as `.ics` (import into Outlook/Google/Apple) |
| "Due 11:59 PM" shows up on the wrong day; duplicates; done work still listed | Timezone-correct, de-duplicated, submitted work removed |
| No sense of what to start first | A transparent scoring rule (lead time, points, proximity) with the reasons shown |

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

The demo, the code-only plan and the deadlines table work with no key. For the AI plan, paste a key in the sidebar (MIT Parley, Anthropic or OpenAI), or set the shared key in `.streamlit/secrets.toml` (see [.streamlit/secrets.toml.example](.streamlit/secrets.toml.example)).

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
2. **Advanced settings → Secrets**: paste what you need from `.streamlit/secrets.toml.example` (shared model key with caps, SMTP sender, allowed Canvas hosts). Everything is optional.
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
| Irreversible actions | Only one exists (email). The model has no send tool; the human sends after reading the exact preview; recipient = the address Canvas reports for the token owner; rate limits; demo mode never sends |
| Credentials | Canvas token and API keys live in session memory only; never stored, logged or shown in traces; GET-only Canvas calls; Canvas host allow-list |
| SSRF via calendar/Canvas links | https only, public IPs only (checked again after every redirect), size and time limits |
| Cost / latency blow-up | Per run: 14 model calls, 45 tool calls, $0.25, 150 s. Per session: 6 agent runs/hour; on the shared key also 12/hour per visitor and 40/hour overall, each run reserves its $0.25 cap up front, plus daily and total dollar caps. Free recomputes: 40/hour per session |
| Rendering attacks (HTML/Markdown in titles) | All data escaped before display; links only from data and only https |

Details and known limitations: [docs/RED_TEAM.md](docs/RED_TEAM.md). Design decisions and history: [docs/CONTEXT.md](docs/CONTEXT.md).

## Repo map

```
app.py                 Streamlit UI (tabs: This week, All deadlines, Demo data, Trace, Evals, How it works)
mcp_server.py          the same tools over MCP for your own Claude
chief/
  agent.py             loop, caps, fallback, Plan
  prompt.py            system prompt
  tools.py             the agent's tools + Workspace
  scorer.py            deterministic priority scorer
  dates.py             timezones, display format, syllabus date parser
  guard.py             HTML->text, injection scan, output cleaning
  normalize.py         Canvas JSON -> items, kind guessing, de-duplication
  llm.py               Parley/OpenAI and Anthropic providers, pricing
  budget.py            run limits, spend ledger, rate limits
  mailer.py            gated email
  render.py            plan -> markdown / text / html
  netguard.py          SSRF checks
  synth.py             synthetic semester generator (demo student)
  sources/             demo snapshot, live Canvas, ICS calendar
evals/                 held-out cases, runner, results
tests/                 offline tests
docs/                  context, red-team notes, one-pager
```

## Team

Thom, Evan, Nazar, Alexandre (15.776, Fall 2026). See [START_HERE.md](START_HERE.md) for how we work.
