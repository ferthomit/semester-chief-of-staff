# Team: start here

HODLHack deliverables: **app URL + 2-minute video on Canvas by Thu Dec 3, 11:59 PM**. Event Fri Dec 4, 8 AM-4 PM. Feature freeze **Tue Dec 1** (exam Dec 2).

Read in this order: this file → [docs/one-pager.pdf](docs/one-pager.pdf) (the plan on one page) → [docs/CONTEXT.md](docs/CONTEXT.md) (why it's built this way) → [README.md](README.md).

## Status (Nov 27)

Working end to end on the demo student and wired for live Canvas:

- Agent loop with 9 tools, deterministic scorer, syllabus deadline extraction with code-verified quotes, injection flagging, caps and code-only fallback. One run: ~$0.015, ~20 s on gpt-5.4-mini.
- Streamlit app: plan, all-deadlines table, editable demo data (red-team playground), trace, evals, `.ics` export, gated email (outbox in demo).
- Live Canvas client (token paste), calendar link (ICS), MCP server.
- 15 eval cases (1-12 written blind to the scorer and prompt; 13-15 added from the red-team findings). Code-only layer 15/15; agent layer 15/15 ($0.062 for all 15 on gpt-5.4-mini). Results on the **Evals** tab and in `evals/results/latest.json`.
- Red-team audit done (Nov 27): 36 confirmed findings, fixed and re-checked (the per-visitor run limit only partly: see known limitations); summary in [docs/RED_TEAM.md](docs/RED_TEAM.md). 243 offline tests.
- Video script with a timed shot list: [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md). Red-team report template for the team we attack: [docs/RED_TEAM_REPORT_TEMPLATE.md](docs/RED_TEAM_REPORT_TEMPLATE.md). Check your own Canvas from the terminal: `python scripts/live_check.py` (or `--demo`).

**Deployed:** https://semester-chief-of-staff.streamlit.app (Streamlit Community Cloud, Thom's account; redeploys automatically on every push to `main`, so keep `main` green). No secrets set yet: demo, Quick plan, All deadlines and the AI plan with your own key all work.

Not done yet: SMTP sender, a test on a real Canvas account, the video.

### Pick up from here (working draft, Nov 27 night)

1. **Optional secrets** (workstream C): in Streamlit Cloud → the app → Settings → Secrets, paste from `.streamlit/secrets.toml.example`: a shared Parley key with caps (so visitors can try the AI plan without a key) and SMTP settings (so Send really emails). Only Thom's Streamlit account can edit these, or ask him to add you as a viewer/collaborator.
2. **Try it on a real Canvas account** (workstream B): `python scripts/live_check.py` first (asks for the token without echoing it), then the app. The live client is tested only against mocks. Use a token with a 1-week expiry and delete it afterwards.
3. **Record the video** (workstream D) from [docs/VIDEO_SCRIPT.md](docs/VIDEO_SCRIPT.md): demo student, pretend date 2026/11/30, record 9 AM-5 PM Eastern, rehearse once with the free Quick plan. Fill in the eval numbers below.
4. **Evals for the video / report:** code-only 15/15, agent 15/15 ($0.062). For a truly held-out rate, have someone who hasn't read `chief/` write 2-3 new cases and run `python -m evals.run_evals --agent` (~$0.07).
5. **Decide by Dec 1:** shared key or bring-your-own on the public URL; who owns the email sender account.
6. Known open items (RED_TEAM.md, known limitations): DNS rebinding, no time limit on PDF text extraction, the per-visitor run limit relies on a forgeable header.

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
