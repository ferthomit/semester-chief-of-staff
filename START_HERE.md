# Team: start here

HODLHack deliverables: **app URL + 2-minute video on Canvas by Thu Dec 3, 11:59 PM**. Event Fri Dec 4, 8 AM-4 PM. Feature freeze **Tue Dec 1** (exam Dec 2).

Read in this order: this file → [docs/one-pager.pdf](docs/one-pager.pdf) (the plan on one page) → [docs/CONTEXT.md](docs/CONTEXT.md) (why it's built this way) → [README.md](README.md).

## Status (Nov 28)

**The product now (owner's direction, Nov 27):** keep it simple, robust, hard to break. It **connects Canvas, your files, your calendar and your inbox**: Canvas → *(optional)* cloud folder mirror (Google Drive by default, any rclone remote) → the agent uses the course data as context → a priorities email with a calendar `.ics` attached, on the schedule the student describes in one sentence. Components are swappable. The website has two jobs: **(1) Try it** (demo student or your own Canvas token) and **(2) Make it automatic** (a plain guide, [docs/SETUP.md](docs/SETUP.md), that ends with the student's own GitHub Actions schedule in a PRIVATE copy made with *Use this template*, plus a copy-paste prompt so Claude Code does the setup). Nothing personal is stored on our server.

Working end to end on the demo student and wired for live Canvas:

- **App tabs:** **Priorities** (*Do now* / *Not urgent*; check in with one sentence: "done with problem set 6" takes it off the list, "essay draft by Friday" sets your own deadline; email with the allow-list), **Calendar** (next 14 days: deadlines, classes, your calendar link, your own deadlines; one `.ics`; the full table), **Make it automatic** (sentence → UTC cron + workflow file + Claude Code prompt), **Under the hood** (Trace, Evals, Demo data, How it works).
- **Owner mode:** a passcode in the sidebar (*Owner*) unlocks the owner's model key and email to the owner's own addresses, for that session only. **Email allow-list:** the public site sends real email only to `OWNER_EMAILS`; no recipient is ever typed.
- **Automation:** `chief/schedule.py` (sentence → cron, workflow, prompt), `chief/digest.py` (the scheduled email, counts-only logs), `chief/sync.py` (Canvas files → cloud folder via rclone, copy never deletes), `.github/workflows/semester-chief.yml` (runs by hand only in this public repo; stops early without secrets; `permissions: contents: read`).
- Agent loop with 9 tools, deterministic scorer, syllabus deadline extraction with code-verified quotes, injection flagging, caps and code-only fallback. One run: ~$0.015, ~20 s on gpt-5.4-mini. Live Canvas client, calendar link (ICS), MCP server.
- 15 eval cases (1-12 written blind to the scorer and prompt; 13-15 added from the red-team findings). Code-only 15/15; agent 15/15 ($0.062 on gpt-5.4-mini). Results under **Under the hood → Evals** and in `evals/results/latest.json`.
- Red-team audit (Nov 27): 36 findings fixed and re-checked; [docs/RED_TEAM.md](docs/RED_TEAM.md). **344 offline tests** (`pytest -q`, no network, no paid calls).
- Video script: [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md) (updated for the new tab names). Red-team report template: [docs/RED_TEAM_REPORT_TEMPLATE.md](docs/RED_TEAM_REPORT_TEMPLATE.md). Check your own Canvas from the terminal: `python scripts/live_check.py` (or `--demo`).

**Deployed:** https://semester-chief-of-staff.streamlit.app (Streamlit Community Cloud, Thom's account; redeploys automatically on every push to `main`, so keep `main` green). Without secrets: demo, Quick plan, check-ins, Calendar, Make it automatic and the AI plan with your own key all work; email only fills the demo outbox.

### Secrets the owner pastes in Streamlit Cloud

The app → **Settings → Secrets** (format: [.streamlit/secrets.toml.example](.streamlit/secrets.toml.example)). Only Thom's Streamlit account can edit them.

| Secret | What it does | Needed |
|---|---|---|
| `OWNER_PASSCODE` | Unlocks owner mode in the sidebar. 12+ characters (shorter = owner mode off); a long random passphrase. Attempts are rate-limited. | for owner mode |
| `OWNER_LLM_API_KEY` | The owner's model key (with `OWNER_LLM_PROVIDER` = `parley`/`anthropic`/`openai`, `OWNER_LLM_MODEL` optional). Used only in owner mode, $0.25 cap per run, 20 runs/hour. | for owner mode |
| `OWNER_EMAILS` | The email allow-list, comma-separated: the only addresses the site ever sends real email to. | for real email |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | The sender account (Gmail + App Password is easiest). Without them, Send only works in the demo outbox. | optional |
| `SHARED_LLM_API_KEY`, `SHARED_LLM_PROVIDER`, `SHARED_LLM_MODEL`, `SHARED_DAILY_CAP_USD`, `SHARED_TOTAL_CAP_USD` | A capped key so visitors can try the AI plan without their own. | optional |

Never put any of these in the repository (it is public; `.streamlit/secrets.toml` is git-ignored).

### What the team does next (Nov 28 - Dec 1)

1. **Thom: paste the secrets** above (at least `OWNER_PASSCODE` and `OWNER_LLM_API_KEY`), open the live app in a private window, unlock owner mode, run one AI plan.
2. **Make it automatic, end to end** (workstream C): follow [docs/SETUP.md](docs/SETUP.md) once on a fresh GitHub account or a teammate's: *Use this template → Private*, secrets, paste the workflow from the website, **Run workflow**, check the email and the `.ics`. Then try the Claude Code prompt from the website. Write down every step that was unclear and fix the guide. Optional: the Google Drive mirror (`RCLONE_CONFIG`).
3. **Try it on a real Canvas account** (workstream B): `python scripts/live_check.py` first (asks for the token without echoing it), then the app (Priorities, a check-in, Calendar). The live client is tested only against mocks. Token with a 1-week expiry; delete it afterwards.
4. **Record the video** (workstream D) from [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md): demo student, pretend date 2026/11/30, record 9 AM-5 PM Eastern, rehearse once with the free Quick plan.
5. **Evals:** code-only 15/15, agent 15/15 ($0.062). For a truly held-out rate, someone who hasn't read `chief/` writes 2-3 new cases; `python -m evals.run_evals --agent` (~$0.07).
6. Known open items (RED_TEAM.md, known limitations): DNS rebinding, no time limit on PDF text extraction, the per-visitor limits rely on a forgeable header (the global hourly limits are the backstop; for owner mode, the 30 tries/hour global limit means someone hammering the passcode can lock the owner out for an hour).

Parley spend so far on Thom's key: under $0.30 (probes, demo runs, two full agent evals, a few red-team runs). Parley's usage page is exact.

## Set up (10 minutes)

```bash
git clone https://github.com/ferthomit/semester-chief-of-staff && cd semester-chief-of-staff
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                 # all offline tests
.venv/bin/streamlit run app.py                # opens on the demo student
```

Paste **your own Parley key** in the sidebar ("My own API key", provider MIT Parley) to run the agent. Keep keys out of the repo: no `.env` or `secrets.toml` in commits (both are git-ignored).

## Workstreams Nov 28 - Dec 1 (pick one in the group chat)

| | Workstream | Done when |
|---|---|---|
| **A** | **Agent + evals.** Run `python -m evals.run_evals --agent`, read failures in `evals/results/agent/`, improve prompt/tools, add 2-3 new held-out cases (someone who didn't write the fix writes the case). | Agent pass rate and named failure modes on the Evals tab; changes logged in `docs/EVAL_LOG.md` |
| **B** | **Live Canvas.** Each of us connects our real Canvas (token with a 1-week expiry) and checks the plan against what we know is due. Fix what breaks: course filtering, syllabus PDFs, odd assignment types. Never commit real data. | Plan correct for all four of us; issues fixed or listed |
| **C** | **Make it automatic + keys.** Owner secrets in Streamlit Cloud; run [docs/SETUP.md](docs/SETUP.md) end to end in a private copy (email + `.ics`, optional Drive mirror); try the Claude Code prompt; fix the guide where it was unclear. | A teammate who never saw the code gets the email on a schedule from their own private copy |
| **D** | **Video + red team.** 2-min script and recording on the demo student (problem → one click → syllabus exam found → injection flagged → email preview → calendar export). Red-team report template for the team we attack, using the course checklist. | Video uploaded; template in `docs/` |

Everyone: try to break the app (**Under the hood → Demo data**, the check-in box, the schedule sentence) and write what you find in [docs/RED_TEAM.md](docs/RED_TEAM.md).

## Rules

- **Branch per change** (`git switch -c short-name`), PR into `main`, one reviewer. `main` must always deploy.
- **Run `pytest` and the free evals before every PR.** If you change the scorer or prompt, run the agent evals too and record pass rate + cost in `docs/EVAL_LOG.md`.
- **Never commit real data, tokens, keys or emails.** The repo is public. Synthetic data only (`chief/synth.py`, `evals/cases/`).
- **Spend:** we have ~$20 of Parley credit in total. One agent run ≈ $0.015; full agent eval ≈ $0.20. Use your own key while developing; note big runs in the chat.
- **Don't add irreversible actions** without a gate in the UI. The model never gets a tool that sends, submits or writes.

## Decisions we still need (by Dec 1)

1. Public deploy: owner key + bring-your-own only, or also one shared key with caps for visitors?
2. Who is on `OWNER_EMAILS` (only Thom, or the four of us for the demo)?
3. Anything from your own semester pain points we should fold in?
