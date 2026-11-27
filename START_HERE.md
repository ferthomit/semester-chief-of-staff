# Team: start here

HODLHack deliverables: **app URL + 2-minute video on Canvas by Thu Dec 3, 11:59 PM**. Event Fri Dec 4, 8 AM-4 PM. Feature freeze **Tue Dec 1** (exam Dec 2).

Read in this order: this file → [docs/one-pager.pdf](docs/one-pager.pdf) (the plan on one page) → [docs/CONTEXT.md](docs/CONTEXT.md) (why it's built this way) → [README.md](README.md).

## Status (Nov 27)

Working end to end on the demo student and wired for live Canvas:

- Agent loop with 9 tools, deterministic scorer, syllabus deadline extraction with code-verified quotes, injection flagging, caps and code-only fallback. One run: ~$0.015, ~20 s on gpt-5.4-mini.
- Streamlit app: plan, all-deadlines table, editable demo data (red-team playground), trace, evals, `.ics` export, gated email (outbox in demo).
- Live Canvas client (token paste), calendar link (ICS), MCP server.
- 12 held-out eval cases, written blind to the scorer and prompt. Results on the **Evals** tab and in `evals/results/latest.json`.

Not done yet (see the workstreams below): public deploy, SMTP sender, testing with our real Canvas accounts, video, red-team report template.

### Paused here (Nov 27, afternoon): pick up from this list

1. **Red-team audit not finished.** A five-lens audit (injection, privacy/SSRF, edge cases, cost blow-up, UI) was stopped before reporting. Re-run it, or have a teammate attack the app with [docs/RED_TEAM.md](docs/RED_TEAM.md), and log findings there. Already fixed: SSRF raw-IP check, token echo in error messages, gzip size bypass, ICS CPU bombs, "exam" matching inside "example", HTML in titles.
2. **Write 2-3 fresh held-out eval cases** (case 08 is no longer held out; see [docs/EVAL_LOG.md](docs/EVAL_LOG.md)).
3. **Never tried on a real Canvas account yet.** The live client is tested only against mocks. Workstream B.
4. **Not deployed.** Workstream C. The app runs locally with `streamlit run app.py`.
5. Known open items: DNS rebinding (resolve-then-connect) and no time limit on PDF text extraction (both in RED_TEAM.md known limitations).

Parley spend so far on Thom's key: about $0.07 (probes, one demo run, one full agent eval).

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
| **C** | **Deploy + email + keys.** Deploy on Streamlit Community Cloud; decide shared key vs bring-your-own; set caps; create the sender account (team Gmail + App Password) and SMTP secrets; test an email to yourself. | Public URL works for a stranger in a private window |
| **D** | **Video + red team.** 2-min script and recording on the demo student (problem → one click → syllabus exam found → injection flagged → email preview → calendar export). Red-team report template for the team we attack, using the course checklist. | Video uploaded; template in `docs/` |

Everyone: try to break the app (Demo data tab) and write what you find in [docs/RED_TEAM.md](docs/RED_TEAM.md).

## Rules

- **Branch per change** (`git switch -c short-name`), PR into `main`, one reviewer. `main` must always deploy.
- **Run `pytest` and the free evals before every PR.** If you change the scorer or prompt, run the agent evals too and record pass rate + cost in `docs/EVAL_LOG.md`.
- **Never commit real data, tokens, keys or emails.** The repo is public. Synthetic data only (`chief/synth.py`, `evals/cases/`).
- **Spend:** we have ~$20 of Parley credit in total. One agent run ≈ $0.015; full agent eval ≈ $0.20. Use your own key while developing; note big runs in the chat.
- **Don't add irreversible actions** without a gate in the UI. The model never gets a tool that sends, submits or writes.

## Decisions we still need (by Dec 1)

1. Public deploy: bring-your-own key only, or one shared key with caps? Whose key?
2. Email sender account: who creates it?
3. Anything from your own semester pain points we should fold in?
