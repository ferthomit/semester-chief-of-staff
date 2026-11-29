# Context and decisions

Why the app is the way it is. Read this before changing the design.

## The hackathon (15.776 HODLHack)

- Build a practical personal agent; a working app at a **public URL** plus a **2-minute video**, due **Thu Dec 3, 11:59 PM** on Canvas. Event Fri Dec 4 (feedback, red-teaming another team, iteration, final presentation).
- Judged on: practical value, **tools** (creativity and difficulty; a thin chat wrapper doesn't score), **robustness under red-teaming** and what we fixed, and our red-team report on another team.
- Course rules: mock or gate anything irreversible (an approval gate that shows the action and waits); ~10 held-out eval cases with a success criterion, a measured rate and named failure modes.
- Red-team checklist we must survive: wrong output on edge cases, an irreversible action without a gate, injection, cost/latency blow-up, privacy leak.

## The problem (Thom's, and every student's)

At the start of the term Thom spent hours downloading files from Canvas and chasing deadlines and priorities across courses. Canvas' calendar sync has lectures but not assignment deadlines, exams that live only in a syllabus, case preps, or project milestones. He built a personal version (a Canvas-to-Drive sync plus a weekly plan); this app generalizes it so anyone can use it with one login, and he plans to use it all spring.

Two questions the hackathon asks us to answer:
1. *What does a student do today?* Opens 8 courses, reads syllabi and announcements, copies dates into a list, re-checks every week, and still misses the exam that was only in the syllabus PDF.
2. *What does the agent do instead?* Reads every course in ~20 seconds for ~2 cents, finds the syllabus-only deadlines, ranks with a transparent rule, writes the first step for each item, flags anything fishy, and drops all deadlines into your calendar.

## Plan history

- **v1 (Nov 22):** paste a token, an ICS link and syllabus PDFs. Dropped: uploading syllabi doesn't scale to 8 courses.
- **v2 (Nov 22, the one-pager we sent the TA):** log in once to Canvas (OAuth), Google and Outlook; scheduled emails; Railway + Postgres with encrypted tokens.
- **TA feedback (Nov 2026), paraphrased:** the project looks great; be careful with access to real emails and identifiers; build a mockup with synthetic data to test safely first; red-teamers should be able to *modify the mockup* instead of handing over credentials.
- **v3 (Nov 27):** see below. Simpler, shippable by Dec 3, and answers the TA point by point.
- **v4 (Nov 28 morning):** "connect Canvas, files, calendar and inbox": owner mode, email allow-list, *Make it automatic* (GitHub Actions in the student's own copy), check-ins, own deadlines. Tagged `full-version`.
- **Lean (Nov 28, the submission):** a side review (4 planners, 4 red-teamers, 3 judges) compared keeping everything, cutting by deleting code, and two fresh ideas (exam tutor, meal planner). Verdict: keep this app, but make the PUBLIC version lean, with one flag, so red-teamers meet ~4 inputs instead of ~13; fix the verified bugs; restate the claims honestly; measure against a plain model. Feature freeze from Nov 28.

## Lean decisions (Nov 28) — these override the v3 table below where they differ

| Decision | Why |
|---|---|
| **One `PUBLIC_LEAN` flag** (on unless `PUBLIC_LEAN=0`) hides, never deletes: *Make it automatic*, owner mode, real email/SMTP, bring-your-own key, the calendar link, check-ins and own deadlines, live Canvas. MCP stays in the repo, not on the site | Robustness is judged on what is reachable. Deleting a third of the app 4 days out risks breaking `main` (auto-deploys); a flag keeps every test green and is reversible |
| **No owner mode, no SMTP on the public app** | No real irreversible action left on the public URL; the email gate is still shown, sending to a demo outbox |
| **AI plan cached by snapshot hash + pretend date; recorded known-good run on the default student** (`chief/replay.py`, `recordings/demo_default.json`) | Judges see an AI plan at $0, even with a drained key or a Parley outage; the same data never pays twice. The demo opens on a fixed pretend moment (Thu Dec 3, 9:00 AM) so the recording stays valid |
| **One shared key, fixed to gpt-5.4-mini**: $0.10/run, $5/day, $10 total (Thom's Parley key; he pastes it) | Visitors can run new data; the caps bound the worst case |
| **Claims restated**: injection flagging is best effort; the guarantee is structural (order, dates, links, done-state from code). Canvas tokens are full-access (the app only makes GET calls) | The earlier "every injection is flagged" and "read-only token" were false; red-teamers would have filed them |
| **Announcement change-claims get a "check this date" badge by code**; the Canvas date and order never change | Real extensions happen, but announcements are untrusted: tell the student to check, don't believe the text |
| **Kind of work needs evidence**: exam/project lead time only with 20+ points or an exam/project group | A 5-pt "Exam prep reading" outranked a 160-pt project |
| **Owner link (Nov 29)**: `/?owner` + a 20+ character passcode lifts the daily/total caps and rate limits for Thom's own runs only | Thom's Parley credit is for this project; visitors stay capped. A passcode box only on an unlisted link, no global lockout, nothing else unlocked |
| **Evals split**: held-out (01-07, 09-12; 16-23 written blind by a Claude subagent on Nov 28) vs regression (08, 13-15, 24-25); plain-model baseline, 3 runs | Never quote 15/15 as held-out; the baseline is the measured answer to "why not just ask Claude?" |

## v3 decisions (Nov 27)

| Decision | Why |
|---|---|
| **Streamlit on Streamlit Community Cloud** (not Railway) | Free, deploys from the public GitHub repo in minutes, matches the "shareable app" format. No database needed because we store nothing. |
| **Synthetic demo student is the default**, editable in the app | TA's request. Judges and red-teamers can test every feature without credentials and can modify the data (add injected announcements, move dates, paste a new semester). |
| **Synthetic data = seeded code, not an LLM-written course, not a scrape of everyone's Canvas** | Evan asked how synthetic data would be made. Scraping all of our Canvas courses into a shared Drive would copy grades, submissions and course materials (privacy + copyright), and an LLM-written fake course gives dates you can't reproduce. Instead `chief/synth.py` copies only the *shape* of a real semester (8 courses, ~half of graded items undated, typical due times like 4 PM / 11:59 PM, point distribution, case preps, syllabus-only exams) as aggregate numbers, and generates fictional courses with dates relative to "today", plus planted traps. Same seed, same data: reproducible for evals and the video. |
| **Live Canvas via token paste, on the public URL** | Anyone can see their own semester. OAuth needs an MIT IS&T developer key with unknown turnaround; token paste is 3 clicks. The token lives in session memory only, requests are GET-only, and the Canvas host is allow-listed (default `canvas.mit.edu`). |
| **Calendar link (ICS) instead of Microsoft/Google sign-in** | MIT may block unverified Microsoft apps (admin consent); Google Drive scopes need review. An ICS link works for Outlook, Google and Canvas' own feed. |
| **Google Drive dropped** (Nov 27: back as an optional, swappable mirror) | Canvas already has the course files; Drive added little for the risk. Since Nov 27 the student's own private copy can mirror Canvas files to Google Drive (or any rclone remote) with the `drive.file` scope and `rclone copy` (never deletes); our server never touches it. |
| **Real email, but only to the Canvas profile address**, after an in-app preview and a Send click; rate-limited; demo mode only uses an outbox (Nov 28: and only if that address is on the owner's allow-list, `OWNER_EMAILS`) | Delivers the "plan in your inbox" value while making it impossible to email anyone else (the recipient never comes from user input or course data). The allow-list keeps the public site from emailing strangers from the team's sender; students get their email from their own copy instead. |
| **No scheduled job on our server** (Nov 27: the schedule runs in the student's own private copy) | Recurring sends from our server would require storing tokens (encryption, database, consent, unsubscribe). Instead, *Make it automatic* writes a GitHub Actions workflow for the student's PRIVATE copy of the repo (*Use this template*): their token, their sender, their schedule, nothing stored by us. See docs/SETUP.md. |
| **Deterministic scorer decides the order; the LLM explains** | Injection can't reorder the plan; the same data always gives the same plan; evals are reproducible. The LLM adds what code can't: reading syllabi, connecting announcements to items, first steps. |
| **Bring your own key, or the app's shared key with caps** | Team decides at the end (see START_HERE). During development each teammate uses their own Parley key. Parley also serves Claude, Gemini and GPT models through one endpoint. |
| **MCP server** | "Connect your own Claude": the same read-only tools in Claude Desktop / Claude Code, run locally with your own token. |

## Budget

One agent run on gpt-5.4-mini costs about **$0.015** (the recorded default run: 5 model calls, 24 tool calls, 14 s). The public app's shared key is capped at $0.10 a run, $5 a day and $10 in total. Each teammate develops with their own Parley key.

## After Dec 4

For spring, the full version (tag `full-version`, `PUBLIC_LEAN=0`) is the personal tool: live Canvas, the scheduled email from your own private copy, check-ins. Open questions then: a Canvas developer key (OAuth) from MIT IS&T instead of token paste; a sender account for the email.
