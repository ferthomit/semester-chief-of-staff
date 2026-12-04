# Nazar: robustness handover (security, privacy, cyber), Dec 2

For Nazar. What the Dec 1-2 red team and research found, what is already fixed (live since PR #2) and what is still open. Website and scoring work are in docs/ALEX_USABILITY_HANDOVER.md (branch `handover-grade-share`, PR #3).

Sources: four research notes (Streamlit framework security, availability and cost, real-user input edge cases, LLM and integration attacks), three local red-team runs (demo data tab, sidebar and buttons, a simulated fresh-student "Set it up in my Claude" install) and classmate feedback. The full report, "Streamlit app robustness attacks", is in Thom's Drive (ask him).

## 1. Fixed and live (PR #2, Dec 2): for the "what you fixed" part of Friday

Each has a test in tests/test_dec1_app.py, test_dec1_chief.py, test_dec1_sync.py, test_dec1_docs.py or test_remember.py; the main ones are rows in docs/ITERATION_LOG.md.

- **Classmate reports:** a due date in year 4000 (any demo edit) emptied Your week; random characters in the demo JSON showed Python error text. Edits now keep a code-only plan; impossible dates are refused; JSON errors are one plain sentence; iPhone curly quotes are accepted; NaN/Infinity refused.
- **Privacy:** a real Canvas plan could appear under the demo student's name after a mid-run switch; a finished run is now shown only for the data it was built from.
- **Shared wifi:** per-address limits raised (a room shares one address); per-session, hourly and dollar caps unchanged.
- **Calendar link:** checked when entered (http, file://, localhost, IP addresses, over 2048 characters), and replaceable without Disconnect.
- **Browser memory:** Disconnect in one tab is no longer undone by another tab (compare-and-swap); a new connection is sent to the browser before the slow work; exact wording on what is remembered.
- **Errors:** every top-level step is guarded; failures are logged as type and frames only, never the message (it can hold a private calendar URL).
- **Laptop sync:** never replaces a file it did not write; no fake "(Canvas update)" copies of annotated files (manifest in `OUT/.semester-chief/files.json`); `~` paths; clear messages for no token, rejected token, bad URL, unreachable Canvas, unwritable folder.
- **Setup guide:** fresh Macs (Python 3.9 → uv by full path, `--clear`), phone and web sessions stop, a 10-minute timeout for the first sync, a guard line so the team's CLAUDE.md is ignored during a student's setup, the MCP server no longer suggests storing the token in `~/.claude.json`.
- **Deploy:** requirements.txt pinned to the tested versions (Streamlit 1.68 came out Dec 1); `server.maxMessageSize = 10` MB.

## 2. Open: researched, not done

1. **The setup prompt is not pinned.** "Set it up in my Claude" clones `main` and later updates with `git pull`, so any merged commit runs on students' laptops with their Canvas token. Today's control is main's protection (one approval from someone other than the last pusher). Planned: tag the freeze commit and point the prompt and docs/YOUR_CLAUDE.md at the tag. The repo ships no `.claude/` or `.mcp.json`, and the background job never pulls (keep it that way).
2. **Canvas API policy.** Canvas's API docs say apps used by several people should use OAuth, not tokens users paste. An MIT Canvas admin can delete tokens or restrict who creates them. Not fixable before Friday; be ready to say so if asked.
3. **Error details on Streamlit Cloud.** Cloud's docs list `client.showErrorDetails` among the settings it forces; whether it overrides our `"none"` on 1.67 is unverified. The app now guards every top-level step, so tracebacks should not reach users; check by forcing a handled error on the live app.
4. **Client address.** Per-address limits use the first `X-Forwarded-For` hop, which a client can forge, and what Cloud passes is unverified. The global hourly limit and the dollar caps are the real backstop.
5. **Interrupted paid calls.** A click during an AI run restarts the run; a model call already in flight probably still finishes and is billed (inferred, not tested). The per-run, per-session, hourly and daily caps bound it.
6. **Saved browser connection.** The sealed value (Fernet: AES + HMAC, 90-day limit) can be copied to another browser and reused until it expires or Canvas rejects the token; Disconnect deletes only that browser's copy. Real revocation: delete the token in Canvas. The key comes from the first app secret found among `COOKIE_SECRET`, `CLIENT_HASH_SALT`, `SHARED_LLM_API_KEY`, `OWNER_PASSCODE`: changing it signs everyone out, so don't rotate it during the hackathon (a dedicated `COOKIE_SECRET` is safest).
7. **Compare-and-swap gaps (browser memory).** A click within milliseconds of the browser's report can lose a calendar or short-name update (it fails safe: nothing is overwritten); after a lost write, the "remembered on this browser" caption can stay in that tab.
8. **Laptop sync, not testable here:** Keychain and macOS folder-access prompts under a real launchd job; Task Scheduler repetition on Windows; `launchctl bootout` then `bootstrap` on a second setup run. Also by design: a "(Canvas update)" copy the student edited stops further update copies for that file. The GitHub Actions flow now also uploads `.semester-chief/files.json` (harmless, noisy).
9. **Prompt injection.** No filter catches everything (ITERATION_LOG P1: paraphrased or non-English instructions). The design is the defence: dates, order, done-state and links come from code; the agent has no send or write tool; the scorer's order is the same with or without injected text (the evals check it).
10. **Feedback bot not switched on yet** (docs/FEEDBACK.md, "Running the bot"). Privacy order matters: the form's "answers are posted publicly" notice first, then the published answers-only tab, then the `FEEDBACK_CSV_URL` secret. Answers that arrived before the notice: set `FEEDBACK_SINCE`.

## 3. Operations (demo day)

- The app sleeps after 12 hours without visitors: open it before presenting.
- After a requirements change the deploy can hang on "Your app is in the oven" (it did on Dec 2): Manage app → ⋮ → Reboot app fixed it in about a minute. Running out of memory (~2.7 GB) shows "Oh no." to everyone until a reboot.
- Stay on Streamlit 1.67.0 until 1.68 is tested (requirements.txt is pinned).
- Ten-minute re-check list of protections already built: calendar-link SSRF checks (`chief/netguard.py`), .ics recurrence and alarm caps (`chief/sources/ics.py`; icalendar 7.3.2 is past the Sept 2026 alarm-expansion bug fixed in 7.2.2), AI cost caps (`chief/budget.py`), read-aloud uses the browser's own voice ($0), `md()` escaping and https-only links, hidden text and invisible Unicode stripped (`chief/guard.py`), no Streamlit caches shared between visitors, the owner passcode compared in constant time and rate-limited.

## 4. Testing notes

- Two test suites running at once share `~/.semester-chief/ledger.json`: give each `CHIEF_DATA_DIR=<its own temp folder>`, or rate-limit tests fail at random.
- Red-team reproduction scripts from Dec 1-2 are not in the repo; the regression tests above hold the same inputs.
