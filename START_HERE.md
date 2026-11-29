# Team: start here

HODLHack deliverables: **app URL + 2-minute video on Canvas by Thu Dec 3, 11:59 PM**. Event Fri Dec 4, 8 AM-4 PM. **Feature freeze since Sat Nov 28:** no new tabs, tools or integrations; only fixes, docs, the video and the red-team kit.

Read in this order: [docs/one-pager.pdf](docs/one-pager.pdf) (the whole project on one page) → this file → [README.md](README.md) → [docs/CONTEXT.md](docs/CONTEXT.md) (why it's built this way).

## Status (Nov 28, evening)

**Live:** https://semester-chief-of-staff.streamlit.app, the **lean** public app (decided Nov 28 after a side review: 4 planners, 4 red-teamers, 3 judges). It runs on a fictional student and has about 4 inputs: AI plan, Quick plan, the pretend date, the demo-data editor. The default student opens on a **recorded AI run** replayed at $0; data someone already ran replays too. The full app (live Canvas, check-ins, *Make it automatic*, owner mode, real email, your own key, MCP) is in the repo behind `PUBLIC_LEAN=0` (tag `full-version`), and is **not** shown on the public URL.

- **The pitch:** the model reads the messy text; code owns dates, order and links. The proof: the exam that exists only in a syllabus, found by the agent, its date checked by code.
- **Fixed on Nov 28** (the side review's verified bugs): "problem set 6 is not done" no longer checks it in as done; a 5-pt "Exam prep reading" no longer gets exam lead time; announcements that claim a change get a **check this date** badge (Canvas date unchanged); near-white and under-6px text counts as hidden; syllabus deadlines listed by session number take that session's date; the Calendar `.ics` no longer duplicates syllabus deadlines; a push can no longer leave old modules loaded on Streamlit Cloud.
- **Claims, reworded everywhere:** injection flagging is best effort; the guarantee is structural (order, dates, links, done-state from code). Canvas tokens are full-access (the app only makes GET calls).
- **Evals** (Under the hood → Evals; [docs/EVAL_LOG.md](docs/EVAL_LOG.md)): held-out = 01-07, 09-12 (11 original) + 16-23 (8 written blind on Nov 28 by a Claude subagent that never read `chief/`); regression = 08, 13-15, 24-25. **First blind run, before any fix: code 7/8, agent 6/8.** After the fixes: code 25/25; agent 24/25 (held-out 18/19: original 11/11, blind 7/8; regression 6/6), $0.095. **Plain-model baseline** (same cases and checker, plain gpt-5.4-mini, whole snapshot in one prompt, 3 runs): 12/25, 11/25, 12/25 on all 25, held-out 10-11/19; order identical across runs in 20% of cases vs 100% for the scorer ($0.135).
- **Tests:** 446 offline tests (`pytest -q`, no network, no paid calls).

### Secrets (Streamlit Cloud → the app → Settings → Secrets; only Thom's account)

| Secret | What it does |
|---|---|
| `SHARED_LLM_API_KEY` | The Parley key visitors' AI plan runs on (fixed to gpt-5.4-mini on the lean app). Without it: the recorded run and Quick plan still work; new data can't get an AI plan. |
| `RUN_CAP_USD`, `SHARED_DAILY_CAP_USD`, `SHARED_TOTAL_CAP_USD` | Optional caps for visitors (defaults 0.10 / 5 / 10 USD). |
| `OWNER_PASSCODE` | 20+ random characters. On the unlisted owner link **https://semester-chief-of-staff.streamlit.app/?owner**, Thom unlocks his session: his own runs skip the daily/total caps and the rate limits (per-run limits stay) and are not counted against visitors' caps. Nothing else is unlocked. |

If Thom's Parley credit runs low, swap `SHARED_LLM_API_KEY` for a teammate's Parley key (one has $30 unused) and reboot. Everything else (owner key, SMTP, Canvas, provider/model) is ignored while `PUBLIC_LEAN` is on. Never put any secret in the repository. After changing secrets, **reboot** the app (⋮ → Reboot app).

## What the team does next

| When | Who | What | Done when |
|---|---|---|---|
| by Tue Dec 1 | ? | **Video:** cut [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md) to the 6 shots at its top (problem; AI plan + trace; syllabus-only exam with the quote verified; injection flagged and PS6 still listed; .ics + email gate to the outbox; evals + baseline). Record on the public URL. **Keep a backup recording.** | 2:00 video + backup file |
| Thu Dec 3 (~1 h) | ? | **Submit** the URL + video on Canvas, with the two answers in the script (use the eval and baseline numbers, never more than the Evals tab shows). | Submitted |
| Thu Dec 3 | ? | **Red-team kit** for the team we attack: one prepared payload per checklist item (paraphrased and hidden injections; negation and edge dates; huge inputs; cost drain via new tabs/headers; making the agent claim it took an action; privacy/error echo), [docs/RED_TEAM_REPORT_TEMPLATE.md](docs/RED_TEAM_REPORT_TEMPLATE.md), and a findings-to-fixes log for our own iteration hour. | Kit in `docs/` |
| Fri Dec 4 | all | Wake the app before 8 AM (open the URL once). Demo with the backup ready. Attack the other team with the kit. Fix our top 2-3 findings in the iteration hour; log them in [docs/RED_TEAM.md](docs/RED_TEAM.md). | Findings logged both ways |

## Set up (10 minutes)

```bash
git clone https://github.com/ferthomit/semester-chief-of-staff && cd semester-chief-of-staff
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                       # all offline tests
.venv/bin/streamlit run app.py                      # the public (lean) app
PUBLIC_LEAN=0 .venv/bin/streamlit run app.py        # the full app: paste your own Parley key in the sidebar
```

For the lean app's AI plan locally, put `SHARED_LLM_API_KEY = "..."` (your own Parley key) in `.streamlit/secrets.toml` (git-ignored).

## Rules

- **Branch per change**, PR into `main`, one reviewer. **`main` auto-deploys**: merge only when `pytest -q` and `python -m evals.run_evals` pass.
- **The recorded run:** changing the scorer, the tools, the prompt or the demo generator breaks `recordings/demo_default.json` (`tests/test_lean.py` fails). Re-record: `PARLEY_API_KEY=... python scripts/record_demo_run.py` (~$0.02; it refuses runs with tool errors). `--check` is free.
- **Evals:** if you change the scorer or prompt, run `python -m evals.run_evals --agent` (~$0.10) and add a row to `docs/EVAL_LOG.md`. Only held-out rows measure quality; a case written after seeing a failure is a regression case (`"set": "regression"`).
- **Never commit real data, tokens, keys or emails.** The repo is public. Synthetic data only.
- **Spend:** one agent run ≈ $0.015; full agent eval ≈ $0.10; baseline ≈ $0.13. Use your own Parley key; the key goes in the environment, never in a file in the repo.
- **Don't demo** what was pulled from the public app (live Canvas, *Make it automatic*, real email, MCP): some of it never ran end to end.

## Say this out loud on demo day

- Injection flagging is best effort: a plainly worded "PS6 is optional" is not flagged and may steer a 🤖 note, but PS6 stays listed with its Canvas date.
- The spend ledger resets when Streamlit restarts; Parley's monthly credit is the hard backstop.
- Per-visitor limits rely on a header a visitor can forge; the global hourly limit, the dollar caps and the $0 replay are the backstop.
- The blind cases were written by a Claude subagent: independent of our code, not of our model family.
