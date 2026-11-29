# CLAUDE.md: read this first (for Claude Code working on this repo)

Semester chief of staff: the 15.776 HODLHack entry. Live: https://semester-chief-of-staff.streamlit.app (lean public app, fictional student). Pitch: **the model reads the messy text; code owns dates, order and links.** Human docs: START_HERE.md (handoff), README.md, docs/one-pager.pdf, docs/CONTEXT.md (why it is built this way).

## Status (handed over Nov 29, 2026; the owner, Thom, does no more work)
Everything needed for submission is built and live. Deliverables: **app URL + 2-minute video on Canvas by Thu Dec 3, 11:59 PM**; hackathon Fri Dec 4 (we get red-teamed and red-team another team). The team's job now: record and submit, then **try to break the app and fix what breaks**.

## Rules (do not skip)
- `main` auto-deploys to the public URL. Work on a branch; merge only when `python -m pytest -q` and `python -m evals.run_evals` both pass (all 25 cases).
- Feature freeze since Nov 28: fixes, docs, video and red-team work only. No new tabs, tools, integrations or inputs on the public app.
- Never commit keys, tokens, emails or real student data (public repo). Paid runs take the key from the environment (`PARLEY_API_KEY=...`), never from a file in the repo.
- Changing the scorer, tools, prompt or demo generator breaks the recorded default run (`tests/test_lean.py` fails): re-record with `python scripts/record_demo_run.py` (~$0.02; `--check` is free).
- If the live site shows an error after a push: Streamlit Cloud → ⋮ → Reboot app.
- Only held-out eval rows measure quality; never call an all-cases rate "held-out". The blind cases were written by a Claude subagent.

## Do these, in this order (each line: what, why, done when)
1. **Re-check the video script against the live app, then record.** docs/VIDEO_SCRIPT.md was verified before the last UI polish (header is now "Jordan's week"; the summary sits in a card; the calendar file is right under it; the email gate is inside the "📧 Email this plan (approval gate)" expander; the summary now has three parts, "Priorities by Thu 12/10" (most urgent, no tags), "Important, not urgent" (soonest first) and "On the horizon" (next 3 weeks, by date); a past deadline Canvas marks missing is no longer #1 but a small "Canvas marks ... as missing: check it" line at the bottom; the Thu 12/10 midterm is under Priorities). Open the live URL, walk every shot, fix the strings in the script, record, keep a backup recording. Done when the 2:00 video and a backup file exist.
2. **Submit on Canvas (Thu Dec 3)**: URL, video, and the two answers in docs/VIDEO_SCRIPT.md with the numbers exactly as the Evals tab shows them. Lead with the pitch against "Claude + a Canvas connector": *finds what Canvas doesn't know, shows the syllabus line it came from, same order every time, nothing it reads can change a date*. In one MIT student's 8 courses, about 20 dated deadlines existed only in syllabi (anonymous count; see the research report in the owner's files if available).
3. **Red-team our own app with docs/RED_TEAM_KIT.md** (payloads by checklist item). Log every finding in docs/ITERATION_LOG.md, fix with a test, deploy with the steps there. Known weak spots to try first: paraphrased injection steering a 🤖 note (best effort by design); huge or odd demo JSON; dates (11:59 PM, DST, unknown time zone now warns); the email gate (must only ever fill the demo outbox); cost (shared key caps $0.10/run, $5/day, $10 total; data already run replays at $0).
4. **Fri Dec 4**: open the URL before 8 AM (wakes the app); demo with the backup ready; attack the other team with the kit; fill docs/RED_TEAM_REPORT_TEMPLATE.md; fix our top 2-3 findings in the iteration hour.
5. **Optional, only if time** (small, each needs a test): add eval cases for a "TBD" final, a discussion with two due dates, and last year's syllabus; add a README "Compared with" table if missing (Canvas To-Do/dashboard, BetterCampus/Tasks for Canvas, Gemini syllabus-to-Calendar, Claude + canvas-mcp, plain LLM); keep U+200C/U+200D (Persian letters, emoji) in displayed titles while still stripping them where links are matched (chief/guard.py).

## Tested on a real MIT student's courses (Nov 29; data stayed on his laptop)
8 courses, 119 Canvas assignments, 7 syllabi. The AI plan (26 s, $0.034) found the syllabus-only HODL exam (Wed 12/2) and the hackathon that Canvas does not list; code alone found 2 items this week. Fixed after the test: syllabus "AI policy" headings ("Use of Generative AI:") were flagged as injections; "week of Dec 14 / date TBA" now says "check date". Still open (do if time, each with a test and a re-recorded demo run): the agent registers syllabus exams but not syllabus case preps / problem sets (MBA courses list case discussions only in the syllabus): strengthen the add_syllabus_deadline guidance in chief/prompt.py and re-run `python -m evals.run_evals --agent`. Canvas showed 8 stale "missing" items; the summary's small check line handles them.

## Known limitations (say them, don't hide them)
Injection flagging is best effort (the guarantee is structural). The spend ledger resets when Streamlit restarts (Parley's monthly credit is the backstop). Per-visitor limits rely on a forgeable header (global limits, dollar caps and $0 replays are the backstop). Syllabus dates without a year take the nearest year. Full-app features (live Canvas, scheduled email, SMTP, MCP) are single-user, self-hosted, and the scheduled run and SMTP have never run end to end: do not demo them.

## After Dec 4 (not now)
Ask MIT IS&T for a read-only developer key or LTI instead of pasted tokens (Instructure moves to admin-approved OAuth in 2027); offer the verification layer as an MCP add-on next to canvas-mcp; publish an accuracy number by checking syllabus dates against what Canvas posts later; a 10-20 student Sloan pilot; ElevenLabs read-aloud with a chosen voice, speech input and a style box (deferred on Nov 29 to keep the public app lean); recruiting-calendar conflicts, Gradescope and course websites.

## Map
app.py (Streamlit UI; PUBLIC_LEAN on by default) · chief/ (agent loop, tools, scorer, summary, guard, replay, claims, dates) · evals/ (cases, runner, baseline) · tests/ · recordings/ · docs/ (kit, iteration log, video script, red-team notes, eval log, one-pager).
