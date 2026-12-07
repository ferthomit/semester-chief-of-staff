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
- **Handoff (Nov 29):** the owner link, the week in Thom's weekly-plan format, a minimal Priorities tab, browser read-aloud, and the prepared red-team fixes (below). Thom hands over to the team: record, submit, then try to break it and fix what breaks.

## Lean decisions (Nov 28) — these override the v3 table below where they differ

| Decision | Why |
|---|---|
| **One `PUBLIC_LEAN` flag** (on unless `PUBLIC_LEAN=0`) hides, never deletes: *Make it automatic*, owner mode, real email/SMTP, bring-your-own key (the student's own Parley key came back Dec 3-4, below), the calendar link, check-ins and own deadlines, live Canvas (back on Nov 29 as *My Canvas*, behind `PUBLIC_CONNECT`; since Dec 2 the lean app opens on it). MCP stays in the repo, not on the site | Robustness is judged on what is reachable. Deleting a third of the app 4 days out risks breaking `main` (auto-deploys); a flag keeps every test green and is reversible |
| **No owner mode, no SMTP on the public app** (Nov 29: only an owner link that lifts caps, below) | No real irreversible action left on the public URL; the email gate is still shown, sending to a demo outbox |
| **AI plan cached by snapshot hash + pretend date + model; recorded known-good run on the default student** (`chief/replay.py`, `recordings/demo_default.json`) | Judges see an AI plan at $0, even with a drained key or a Parley outage; the same data never pays twice. The demo opens on a fixed pretend moment (Thu Dec 3, 9:00 AM) so the recording stays valid |
| **One shared key, fixed to gpt-5.4-mini**: $0.10/run, $5/day, $10 total (Thom's Parley key; he pastes it). Superseded: Dec 3, $3 per person; Dec 4, the student's own key (below) | Visitors can run new data; the caps bound the worst case |
| **Claims restated**: injection flagging is best effort; the guarantee is structural (order, dates, links, done-state from code). Canvas tokens are full-access (the app only makes GET calls) | The earlier "every injection is flagged" and "read-only token" were false; red-teamers would have filed them |
| **Announcement change-claims get a "check this date" badge by code**; the Canvas date and order never change | Real extensions happen, but announcements are untrusted: tell the student to check, don't believe the text |
| **Kind of work needs evidence**: exam/project lead time only with 20+ points or an exam/project group | A 5-pt "Exam prep reading" outranked a 160-pt project |
| **Evals split**: held-out (01-07, 09-12; 16-23 written blind by a Claude subagent on Nov 28) vs regression (08, 13-15, 24-25); plain-model baseline, 3 runs | Never quote 15/15 as held-out; the baseline is the measured answer to "why not just ask Claude?" |

## Nov 29 decisions (the handoff) — on top of the lean decisions

| Decision | Why |
|---|---|
| **Owner link**: `/?owner` shows a passcode box (only there); a 20+ character `OWNER_PASSCODE` unlocks that session: its runs on the shared key skip the daily/total caps and the AI-run rate limits and are not booked against visitors' caps. Per-run limits and the free-recompute limits stay; nothing else unlocks (no email, no other key). **5 tries per session per hour, no per-visitor or global limit** | Thom's Parley credit is for this project, and our own demo must run even when visitors used up the limits. A per-visitor or global limit is shared on venue wifi and would let anyone, or Thom's own reloads, lock him out; 20 random characters can't be guessed |
| **The week in Thom's weekly-plan format** (`chief/summary.py`, code only): *Priorities by <day>* (top 5 overdue or due in 7 days), *Important, not urgent* (exams, projects, 50+ pt work further out), *Exam dates* (other exams in 60 days); optional, ungraded and bonus work, readings with no points, class sessions and other events left out. The email, `plan.md` and the HTML start with it | It is how Thom plans his own week (his weekly-plan email: priorities numbered with due dates, then important but less urgent). Five lines read faster than 13 cards, on a phone too. Same scorer, so the summary and the plan never disagree, and no model text can steer it |
| **Minimal Priorities tab**: one caption, the week, each line opening its 🤖 why, first step and *Why this rank*; warnings, everything else and the AI's overview collapsed; the Calendar tab opens with the same week | The answer first, the evidence one tap away |
| **Read aloud with the browser's own voice** (Web Speech API; removed Dec 3, below). ElevenLabs (a chosen voice), speech input and a style box are deferred to after Dec 4 | No key, no cost, no new input or third-party service on the public app; each deferred feature adds an input, a key or spend that judging the agent doesn't need |
| **The HTML-title trap left the demo** ("Lab 8 write-up `<img src=x onerror=alert(1)>`"); 12 traps remain | It looked like a glitch to a user: a robustness demo must look like what a user expects. Escaping is still tested, and red-teamers can still put HTML in a title |
| **Prepared red-team answers turned into code**: model notes, summary or warnings that claim an action are removed, with a code warning (P2); bidi controls stripped (P7); model-written warnings marked 🤖 | Cheap fixes we could ship before the event, instead of explaining them on the day |
| **A provider outage never says "Nothing is due"**: the code-only fallback gets its own time budget, an incomplete plan says so, and connecting to the provider times out after 10 s | Found by the Nov 29 agent eval (case 06): Parley hung for 225 s and the fallback plan came back empty |

## Dec 3-4 decisions — on top of the above

| Decision | Why |
|---|---|
| **The student's own Parley key for all AI** (Dec 3, optional: past $3 per person on the team's key, or by choice; Dec 4, required: `ALLOW_SHARED_AI` defaults to "0", and the team's key serves only the unlocked owner session) | Red team, Dec 4: the question and run limits a shared key needs got in the way ("asked many questions this hour"), and one team credit was the only backstop. A student's own monthly credit, which the app stops using at 90% ($27) or $10, bounds the worst case per student. No question or hourly run limit on their own key; per-run caps stay |
| **Chat** (Dec 3, chief/ask.py: a small read-only agent, 8 tools) | Questions about the courses (an assignment, a course's deadlines, where the slides are) without leaving the week. Read-only tools, caps per question, links from Canvas data (never the model) and "I don't know" rather than a guess keep it inside the plan's guarantees |
| **Read aloud removed** (Dec 3) | Voices varied by browser, some browsers have none, and some voices are online services the plan's text (course names, titles, dates) would reach |
| **Submitted? Yes / No replaces Ignore** (Dec 4, classmate feedback) | A team assignment a teammate handed in showed as overdue. Canvas first: the question appears only when Canvas has no submission |
| **The email gate on the demo student only** (Dec 4) | The public app never emails real data |
| **📧 Weekly email draft** (Dec 6, Thom; chief/weekmail.py) | A template filled by code from the week, opened in the student's own email app (mailto:, no recipient), where they write and send it. The voice stays the student's: no AI writes it, nothing is sent or stored by the app |

## v3 decisions (Nov 27)

| Decision | Why |
|---|---|
| **Streamlit on Streamlit Community Cloud** (not Railway) | Free, deploys from the public GitHub repo in minutes, matches the "shareable app" format. No database needed because we store nothing. |
| **Synthetic demo student is the default**, editable in the app | TA's request. Judges and red-teamers can test every feature without credentials and can modify the data (add injected announcements, move dates, paste a new semester). Superseded Dec 2: the app opens on *My Canvas*; the demo student is at `?demo` or Under the hood → Demo student. |
| **Synthetic data = seeded code, not an LLM-written course, not a scrape of everyone's Canvas** | Evan asked how synthetic data would be made. Scraping all of our Canvas courses into a shared Drive would copy grades, submissions and course materials (privacy + copyright), and an LLM-written fake course gives dates you can't reproduce. Instead `chief/synth.py` copies only the *shape* of a real semester (8 courses, ~half of graded items undated, typical due times like 4 PM / 11:59 PM, point distribution, case preps, syllabus-only exams) as aggregate numbers, and generates fictional courses with dates relative to "today", plus planted traps. Same seed, same data: reproducible for evals and the video. |
| **Live Canvas via token paste, on the public URL** | Anyone can see their own semester. OAuth needs an MIT IS&T developer key with unknown turnaround; token paste is 3 clicks. The token lives in session memory only, requests are GET-only, and the Canvas host is allow-listed (default `canvas.mit.edu`). |
| **Calendar link (ICS) instead of Microsoft/Google sign-in** | MIT may block unverified Microsoft apps (admin consent); Google Drive scopes need review. An ICS link works for Outlook, Google and Canvas' own feed. |
| **Google Drive dropped** (Nov 27: back as an optional, swappable mirror) | Canvas already has the course files; Drive added little for the risk. Since Nov 27 the student's own private copy can mirror Canvas files to Google Drive (or any rclone remote) with the `drive.file` scope and `rclone copy` (never deletes); our server never touches it. |
| **Real email, but only to the Canvas profile address**, after an in-app preview and a Send click; rate-limited; demo mode only uses an outbox (Nov 28: and only if that address is on the owner's allow-list, `OWNER_EMAILS`) | Delivers the "plan in your inbox" value while making it impossible to email anyone else (the recipient never comes from user input or course data). The allow-list keeps the public site from emailing strangers from the team's sender; students get their email from their own copy instead. |
| **No scheduled job on our server** (Nov 27: the schedule runs in the student's own private copy) | Recurring sends from our server would require storing tokens (encryption, database, consent, unsubscribe). Instead, *Make it automatic* writes a GitHub Actions workflow for the student's PRIVATE copy of the repo (*Use this template*): their token, their sender, their schedule, nothing stored by us. See docs/SETUP.md. |
| **Deterministic scorer decides the order; the LLM explains** | Injection can't reorder the plan; the same data always gives the same plan; evals are reproducible. The LLM adds what code can't: reading syllabi, connecting announcements to items, first steps. |
| **Bring your own key, or the app's shared key with caps** | Decided Nov 28: the public app uses one shared key (lean decisions above); your own key only in the full app. Superseded Dec 3-4: the student's own Parley key (Dec 3-4 decisions, above). During development each teammate uses their own Parley key. Parley also serves Claude, Gemini and GPT models through one endpoint. |
| **MCP server** | "Connect your own Claude": the same read-only tools in Claude Desktop / Claude Code, run locally with your own token. |

## Budget

One agent run on gpt-5.4-mini costs about **$0.015** (the recorded default run, re-made Nov 29: 5 model calls, 27 tool calls, 15.5 s, $0.0145). Since Dec 4 visitors' runs are on their own Parley key. The team's key serves only the owner session: $0.10 a run, with no daily or total cap (the owner session skips `SHARED_DAILY_CAP_USD` / `SHARED_TOTAL_CAP_USD`; they apply only to visitors once `ALLOW_SHARED_AI=1` reopens the key, at $3 each). During the hackathon each teammate developed with their own Parley key.

## After Dec 4

Deferred on Nov 29, to keep the public app lean: read-aloud with an ElevenLabs voice we choose, speech input, and a style box (tone and length of the plan).

For spring, the full version (tag `full-version`, `PUBLIC_LEAN=0`) is the personal tool: live Canvas, the scheduled email from your own private copy, check-ins. Open questions then: a Canvas developer key (OAuth) from MIT IS&T instead of token paste; a sender account for the email.
