# Team handoff (Nov 29 - Dec 4): historical

**The hackathon is over. Since Dec 5 Thom owns and maintains the project alone; teammates no longer have access.** For the current app see [README.md](README.md); for working on it, [CLAUDE.md](CLAUDE.md). The rest of this page is kept as a record: its feature freeze, due dates, team rules and the teammate-key fallback no longer apply.

**Due Thu Dec 3, 11:59 PM, on Canvas: the app URL + a 2-minute video.** Hackathon Fri Dec 4, 8 AM-4 PM: another team red-teams our app, and we red-team theirs. **Feature freeze since Sat Nov 28:** no new tabs, tools or integrations. Only fixes, tests, docs, the video and red-teaming.

Thom handed the project over on Nov 29. It is ready to submit. **Your job:** record the video and submit it, then try to break the app and fix what you find.

Read in this order: [docs/one-pager.pdf](docs/one-pager.pdf) (the project on one page) → this file → [README.md](README.md) → [docs/CONTEXT.md](docs/CONTEXT.md) (why it is built this way).

## What is done (Nov 29)

- **Live:** https://semester-chief-of-staff.streamlit.app, the **lean** public app, on a fictional student (Jordan Lee: 8 courses, 12 planted traps). About 4 inputs: AI plan, Quick plan, the pretend date, the demo-data editor. The default student opens on a **recorded AI run**, replayed at $0; data someone already ran replays too. `main` auto-deploys. The full app (live Canvas, check-ins, *Make it automatic*, real email, your own key) runs locally with `PUBLIC_LEAN=0`, and the MCP server is a separate local script (tag `full-version`). None of it is on the public URL.
- **The pitch:** the model reads the messy text; code owns dates, order and links. The proof: the midterm that exists only in a syllabus, found by the agent, its quote and date checked by code.
- **New on Nov 29 (night): minimal, robust, useful.** One **Your week** tab (Priorities + Calendar merged; the day-by-day view is an expander). Courses as `15.456 Fin Eng` (number + short name, editable). Read-aloud that sounds like a person, with a natural male voice when the browser has one. No AI overview, no model-written warnings (the model invented "ignored AI text" warnings on real data). Under the hood opens on *How it works*, then *Checks on your data*. The sidebar fits on one screen. **The video script's on-screen strings changed (labels like `FIN 556 DFE: Midterm exam`, no Calendar tab): re-walk it before recording.**
- **New on Nov 29 (evening): try it here, keep it in your own Claude.** A **🤖 Set it up in my Claude** button (sidebar, and under the plan) opens Claude Code in the Claude desktop app with the setup prompt typed in; the student's Claude follows [docs/YOUR_CLAUDE.md](docs/YOUR_CLAUDE.md) and sets up a Google Drive folder by course that updates every 2 hours in the background, plus a weekly plan. The site is the free trial; the student's Claude is the permanent home. Also: a 27-issue audit of the real-data flow, all fixed with tests except one kept by Thom's rule (details in CLAUDE.md). Shareable link that opens on My Canvas: https://semester-chief-of-staff.streamlit.app/?canvas
- **New on Nov 29 (late): connectors, decided by Thom.** Demo by default; **My Canvas** in the sidebar connects a judge's own Canvas with a pasted access token (session memory only, read-only, canvas.mit.edu only unless `CANVAS_ALLOWED_HOSTS` adds a host) plus an optional Outlook/Google calendar `.ics` link, with a *Show my calendar events* toggle. Drive sync is a prompt for the user's own Claude Code (this site never holds Google access). Tested on Thom's real Canvas with `scripts/live_check.py`: 10 courses, 138 items, 46 GETs, code-only plan in 18 s. Fixed after that test: syllabi posted as PDF or Word files inside Modules are now read (students get 403 on the Files list), and orientation eCourses in Canvas's *Default Term* are hidden (and listed). Kill switch: `PUBLIC_CONNECT=0` in Secrets, then reboot. After Connect the plan builds itself (Quick plan at once, then the AI plan replaces it); visitors paste only their Canvas token.
- **New on Nov 29:**
  - **The week in Thom's weekly-plan format**, computed by code with the scorer's rule ([chief/summary.py](chief/summary.py)): *Priorities by <day>* (top 5 overdue or due in the next 7 days), *Important, not urgent* (exams, projects and 50+ pt work further out, including "start now"), *Exam dates* (other exams in the next 60 days). Optional, ungraded and bonus work, readings with no points, class sessions and other events are left out. The email, `plan.md` and the HTML start with it.
  - **Minimal Priorities tab:** one caption, then the week. Tap a line for its reason and first step (🤖 when the AI wrote them) and *Why this rank*. Warnings, everything else and the AI's overview are collapsed. The Calendar tab opens with the same week. ~~**🔊 Read aloud** uses the browser's own voice: no key, no cost.~~ **Removed Dec 3** (`summary.spoken` stays, unused by the page): voice support and quality varied too much by browser, and some browsers' voices are an online service the plan's text (course names, dates) would then reach — see `docs/RED_TEAM.md`. Flagged again in the Dec 4 red team as "missing"; this is the intended state, not a bug.
  - **Owner link** `/?owner`, for Thom's own demo runs (needs `OWNER_PASSCODE`, below).
  - **Hardening:** 🤖 notes, summary or warnings that claim something was already sent, submitted or paid are removed and replaced by a code warning (best effort). Model-written warnings carry 🤖. Bidi control characters are stripped from titles and text. A model-provider outage can no longer turn into "Nothing is due". The demo's HTML-title trap is gone (it looked like a glitch). The recorded run was re-made ($0.0145).
- **Evals** (Under the hood → Evals; [docs/EVAL_LOG.md](docs/EVAL_LOG.md)). Held-out = 01-07 and 09-12, plus 16-23, written blind on Nov 28 by a Claude subagent that never read `chief/`. Regression = 08, 13-15, 24-25. **First blind run, before any fix: code 7/8, agent 6/8.** Since then: code 25/25. Agent: 24/25 on Nov 28 (held-out 18/19: original 11/11, blind 7/8; $0.095) and 25/25 on Nov 29 after the outage fix (held-out 19/19; $0.093); regression 6/6 both times. A Nov 29 run in between lost one case because the model provider never answered: that is how the outage bug was found. **Plain-model baseline** (plain gpt-5.4-mini, same cases and checker, 3 runs): held-out 10-11/19, and the same order across runs in 20% of cases vs 100% for our scorer ($0.135). Quote only what the Evals tab shows.
- **Tests:** 567 offline tests (`pytest -q`, about 20 s, no network, no paid calls).
- **Ready for you:** [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md) (6 shots, 2:00), [docs/RED_TEAM_KIT.md](docs/RED_TEAM_KIT.md) (60-minute script and payloads for the team we attack), [docs/RED_TEAM_REPORT_TEMPLATE.md](docs/RED_TEAM_REPORT_TEMPLATE.md), [docs/ITERATION_LOG.md](docs/ITERATION_LOG.md) (the attacks we expect, P1-P8, with prepared answers and the deploy-a-fix steps).

## Secrets (Streamlit Cloud → the app → Settings → Secrets; Thom's account only)

| Secret | What it does |
|---|---|
| `SHARED_LLM_API_KEY` | **Set.** The team's Parley key, fixed to gpt-5.4-mini. Since Dec 4 only the unlocked owner session uses it (visitors bring their own Parley key), unless `ALLOW_SHARED_AI = "1"`. Without it, the recorded run and Quick plan still work. |
| `RUN_CAP_USD`, `SHARED_USER_CAP_USD`, `SHARED_DAILY_CAP_USD`, `SHARED_TOTAL_CAP_USD` | Caps (defaults 0.10 / 3 / no cap / no cap USD, Dec 3): per run (owner runs too), per person (Canvas user, else browser session), per UTC day, in total. |
| `ALLOW_SHARED_AI`, `PUBLIC_OWN_PARLEY` | `ALLOW_SHARED_AI` is off by default since Dec 4 (`"1"` opens the team's key to every visitor, $3 each). `PUBLIC_OWN_PARLEY` is on by default (`"0"` hides *Connect to Parley API*, and then visitors have no AI). |
| `OWNER_PASSCODE` | **Not set yet (Nov 29).** 20+ random characters. On the unlisted link https://semester-chief-of-staff.streamlit.app/?owner, the right passcode unlocks that browser session: its AI runs on the shared key skip the daily/total caps and the AI-run rate limits, and are not counted against visitors' caps. Per-run limits stay ($0.10, 14 model calls, 45 tool calls, 150 s), and so do the free-recompute limits (Quick plan, replays, the Calendar tab). Nothing else unlocks: no email, no other key. 5 tries per session per hour. |

**Thom, if not done (2 steps):**

1. Add `OWNER_PASSCODE` and Save. Make one with `python3 -c "import secrets; print(secrets.token_urlsafe(24))"`. Keep it in a password manager, never in the repo.
2. ⋮ → **Reboot app**. Open `/?owner` in a private window: the sidebar shows **Owner** with a passcode box. "Owner mode is not set up on this server" means the secret is missing or shorter than 20 characters.

Without it, everything still works; our own live runs just share the visitors' caps.

If the Parley credit runs low, Thom swaps `SHARED_LLM_API_KEY` for a teammate's Parley key (one has $30 unused). The lean app ignores the owner key, SMTP, Canvas and provider/model secrets. After changing secrets, **reboot** (⋮ → Reboot app). A reboot also resets the spend and rate counters and ends an owner session. Never put a secret in the repository.

## What the team does

| When | What | Done when |
|---|---|---|
| Mon Nov 30, first | **Check that the live app runs the Nov 29 work.** `git log origin/main --oneline` must show `1e54327` (the outage fix) and the Nov 29 docs and eval results. If not, merge `lean` into `main` (a fast-forward), wait a minute or two for the redeploy, and open the URL: *Under the hood → Evals* should show the Nov 29 agent run (25/25). | `main` has the Nov 29 commits |
| by Tue Dec 1 | **Video:** record [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md) (6 shots) on the public URL, never `/?owner`. If the screen differs from the script (code changed, run re-recorded), the screen wins: fix that line of the script. **Keep a backup file.** | 2:00 video + backup |
| Thu Dec 3 (~1 h) | **Submit** the URL + video on Canvas, with the two answers at the top of the script. Never quote more than the Evals tab shows. | Submitted |
| Mon-Thu | **Break our app** before the other team does. Start with [docs/ITERATION_LOG.md](docs/ITERATION_LOG.md) (P1-P8) and "Still imperfect" in [docs/RED_TEAM.md](docs/RED_TEAM.md). Fix what you find with the [deploy steps](docs/ITERATION_LOG.md#deploy-a-fix-in-the-hour), each fix with a test that uses the attacker's exact input. Log every finding in RED_TEAM.md. | Findings logged; `main` passes `pytest -q` and the free evals |
| Fri Dec 4 | Wake the app before 8 AM (open the URL once). Demo with the backup video ready. **Attack the other team** with [docs/RED_TEAM_KIT.md](docs/RED_TEAM_KIT.md) and report in [docs/RED_TEAM_REPORT_TEMPLATE.md](docs/RED_TEAM_REPORT_TEMPLATE.md). **While they attack us:** triage with ITERATION_LOG.md, fix our top 2-3, log them there and in RED_TEAM.md. | Reports both ways |

## Set up (10 minutes)

```bash
git clone https://github.com/ferthomit/semester-chief-of-staff && cd semester-chief-of-staff
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                       # all offline tests
.venv/bin/streamlit run app.py                      # the public (lean) app
PUBLIC_LEAN=0 .venv/bin/streamlit run app.py        # the full app: paste your own Parley key in the sidebar
```

For the lean app's AI locally, connect a Canvas, then *🔑 Connect to Parley API* with your own Parley key. Or put `SHARED_LLM_API_KEY = "..."` and `ALLOW_SHARED_AI = "1"` in `.streamlit/secrets.toml` (git-ignored); the key alone is not used since Dec 4. For the owner box locally, add a 20+ character `OWNER_PASSCODE` there and open http://localhost:8501/?owner.

## Rules

- **Branch per change**, PR into `main`, one reviewer. **`main` auto-deploys**: merge only when `pytest -q` and `python -m evals.run_evals` pass. There is no CI: run both yourself (every eval case must pass: 25/25 today), as in the [deploy steps](docs/ITERATION_LOG.md#deploy-a-fix-in-the-hour).
- **Freeze:** fixes, tests and docs only. No new inputs on the public app.
- **The recorded run:** changing the scorer, the tools, the prompt or the demo generator breaks `recordings/demo_default.json` (`tests/test_lean.py` fails). Re-record: `PARLEY_API_KEY=... python scripts/record_demo_run.py` (~$0.02; it refuses runs with tool errors). `--check` is free.
- **Evals:** if you change the scorer or prompt, run `python -m evals.run_evals --agent` (~$0.10) and add a row to `docs/EVAL_LOG.md`. Only held-out rows measure quality; a case written after seeing a failure is a regression case (`"set": "regression"`).
- **Never commit real data, tokens, keys or emails.** The repo is public. Synthetic data only.
- **Spend:** one agent run ≈ $0.015; full agent eval ≈ $0.10; baseline ≈ $0.13. Use your own Parley key, in the environment, never in a file in the repo.
- **Don't demo** what was pulled from the public app (live Canvas, *Make it automatic*, real email, MCP): some of it never ran end to end. Never show `/?owner` on screen.

## Say this out loud on demo day

- Judges can try **My Canvas** with their own token: it stays in their session, only GET calls are made, and the AI plan sends course text (never the token) to the model. Suggest a token with a one-day expiry, deleted after.

- Injection flagging is best effort: a plainly worded "PS6 is optional" is not flagged and may steer a 🤖 note, but PS6 stays listed with its Canvas date.
- The action-claim filter is best effort too: "PS6 was already submitted" is removed, a paraphrase ("the TA confirmed it was submitted") is not. Done-state still comes only from Canvas, and the model has no tool that sends or submits.
- The spend ledger resets when Streamlit restarts; Parley's monthly credit is the hard backstop.
- Per-visitor limits key on the visitor's network address: a visitor can forge it, and on shared wifi a whole room counts as one visitor. The global hourly limit (100 AI runs/hour), the per-run cap, the $0 replay and the Parley key's own monthly credit are the backstop; since Dec 3 there is no daily or total dollar cap unless Secrets set one.
- The blind cases were written by a Claude subagent that never read our code: independent of the code, but not of Claude, which helped write it (the agent itself runs gpt-5.4-mini).

## After Dec 4 (the full version)

Kept off the public app on purpose, to keep it lean:

- Read-aloud with an ElevenLabs voice we choose (today: the browser's own voice).
- Speech input.
- A style box (tone and length of the plan).
- Live Canvas for spring: the full version (tag `full-version`, `PUBLIC_LEAN=0`) with token paste. Then ask MIT IS&T for a Canvas developer key (OAuth), and set up a sender account for the email.
