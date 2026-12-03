# Alex: usability and scoring handover (Dec 2)

For Alexandre, who is improving the priorities. Covers the website and the scoring only; security, privacy and robustness are in docs/NAZAR_ROBUSTNESS_HANDOVER.md (docs-only PR #4).

**Status:** the code below is on the draft branch `handover-grade-share` (PR #3), **not merged, not live**. The live app is `main` (PR #2). Merging changes the ranking, the demo student and the numbers in docs/VIDEO_SCRIPT.md: agree the timing with Thom.

## 1. What Thom asked for (reviewing his own week, Dec 2)

1. **Raw points are not comparable across courses.** His #1 was a 160-point project in 15.456, above a 10-point homework in 15.457: the scorer added `min(points / 100, 1) * 0.5`, as if points from different courses were the same currency.
2. **Rescale by units.** GPA is weighted by units, so a course's share of the grade should count in proportion to the course's units/credits, when they are known. A good benchmark to start from; change it if you find better.
3. **"First step: Open it, skim every question, and do the first one now."** It is the code fallback (`chief/agent.py` `_default_note`), the same sentence for every assignment. Not useful.
4. **"Due in the next 7 days"** is a bucket name, but it reads as the due date (his HW6 was due in 41 hours).
5. **Verbatim syllabus facts** next to the item (how much homework vs projects vs exams count) and a link to the syllabus. A short summary of what the assignment asks only if it is specific.

## 2. What is built on the branch (items 1, 3, 4, 5)

- **Share of the course grade, computed by code (no AI)**, in `chief/grades.py`:
  - Canvas weighted course (`apply_assignment_group_weights`): share = group weight / (sum of the weights of the groups that hold graded work) × points / (points of the graded work in that group). Shown as "≈16% of grade".
  - Any other course: share = points / points of the course's graded work, only with at least 4 graded assignments worth 50+ points in all. Shown as "≈16% of Canvas points" (Canvas may not hold every graded component).
  - "Graded" = finite points above 0, not `omit_from_final_grade`, `grading_type` not "not_graded". Odd data (NaN, strings, huge numbers) gives "unknown".
  - Share unknown (syllabus items, events, small courses, old snapshots): the old scorer, byte for byte.
  - Scorer (`chief/scorer.py`): a share counts like points × 10 (10% of the grade weighs what 100 points did); "major" (start now) means 10%+ of the grade.
- **Display** (`app.py`, the priority entry only): the share instead of bare points; no bucket label except "Overdue" and the no-date label; a **syllabus** link next to "open in Canvas", built only from the item's own Canvas URL.
- **First step:** generic steps removed (the overdue one stays). Instead, a verbatim line picked by code (`chief/quotes.py`): "From the instructions: “…”" (a deliverable sentence, 20-200 characters, skipping suspicious, dated or boilerplate sentences). A model-written step shows only if it shares 4+ consecutive words with the instructions.
- **Syllabus grading line**, verbatim: "Syllabus: “Problem sets 25%”", matched to the item by its group name or title, when the syllabus was read.
- **Demo student** (`chief/synth.py`): 7 weighted courses and 1 unweighted (FIN 556), specific instructions on the top items. New top 5: FIN 556 Problem Set 6 ≈8.4% of Canvas points · FIN 531 Term sheet memo ≈15% of grade · CS 576 Homework 7 ≈4.9% · FIN 533 Problem Set 4 ≈6.7% · FIN 557 Homework 6 ≈4.5%.
- Tests: `tests/test_grade_share.py` (62, passing). Evals: deterministic 25/25 (case 01 same order, higher scores; case 04 "Exam Review Worksheet" joins the plan as start now; held-out and blind cases not edited; row in docs/EVAL_LOG.md).

## 3. Not built: units (item 2)

- **Today's ranking uses only the share of the item's own course grade.** Across courses it assumes every course weighs the same, which is wrong when courses carry different units (e.g. 6- vs 12-unit subjects, half-semester subjects).
- **Suggested benchmark:** GPA weight of an item = share of its course grade × (course units / average units of the student's courses), used wherever the share is used today. Courses with unknown units keep the plain share.
- **Where units could come from (open):** the Canvas course data the app fetches today has no units field. Options to weigh: the syllabus (a verbatim "12 units" quote, checked by code like the other quotes), the student typing units next to the short course names in the sidebar, or the subject number in MIT's catalog (a new outside fetch).

## 4. To finish the branch (about 45 minutes and $0.02)

1. **Re-record the demo run** (the demo data changed, so the stored run no longer matches): `PARLEY_API_KEY=... python scripts/record_demo_run.py` with the key from your own environment (never in a file or a chat), then `--check`.
2. **Full suite:** 42 tests fail today (tests/test_dec1_app.py 28, test_lean.py 12, test_summary.py 2), all with the untouched demo student showing no plan (`'NoneType' object has no attribute 'usage'`) because the recording does not match. Re-recording should clear them.
3. **docs/VIDEO_SCRIPT.md** quotes "score 154.0 … 160 points" and the old order: update only if this merges before the video.
4. Run the checks of ITERATION_LOG "Deploy a fix in the hour", then a pull request and a teammate's approval (main is protected).

## 5. Known limits of the branch

- The number of assignments is accounted for through points: a group's weight is split over the graded work in it, so six equal homeworks in a 30% group are ≈5% each. But only work already posted in Canvas counts, so shares are overstated when later assignments are not posted yet, or when exams or participation are not in Canvas (the weighted rule renormalizes over groups that hold graded work, as Canvas does). The syllabus grading line is the honest counterweight; using it to compute a share is not built.
- Drop-lowest rules are ignored ("≈"); duplicate postings count twice in the denominator.
- `normalize.guess_kind` still needs 20+ raw points to call an item a project, so a 10-point memo worth 15% stays an "assignment".
- The recorded model first steps all paraphrase, so the grounding rule drops them and the instructions line shows instead. Asking the model to quote the instructions is a prompt change: re-record, `python -m evals.run_evals --agent`, a row in EVAL_LOG.md, and the two other teammates' approval.
- One extra Canvas request per weighted course (counts toward the per-plan request cap).
- The syllabus link is hidden on the demo (fictional host, like "open in Canvas"); the grading line needs the syllabi read (AI plan or the recorded run), not the Quick plan.

## 6. Other usability items found Dec 1-2, not done

- **Saved token, verify with a real one.** PR #2 now sends a new connection to the browser before Canvas loading and the AI plan (it used to leave after them, so leaving early lost it) and says exactly what is remembered. Check on the live site: connect, wait for "remembered on this browser", close the tab, reopen in the same browser: it should connect by itself. Another browser, the phone or a private window asks again (by design).
- **Switching Demo ↔ My Canvas throws away the plan:** a paid AI plan is lost when you look at the demo and come back (`reset_student_state` on every mode switch). Likewise an edited demo shows an empty week after going to My Canvas and back. Stash and restore per mode, without ever showing one mode's plan in the other.
- **Calendar link:** a link that passes the format check but then fails to download still shows "connected" for one run; the warning appears on the next.
- **Pretend date:** the app's own lists ("Everything else", "Check this date", the data table) format dates against the real clock, not the plan's pretend now, so with a far pretend date some rows show a year and others not. Pass `plan.generated_utc` as `now`.
- **Wording leftovers:** the reason "graded but no due date in Canvas" (`chief/scorer.py` ~113) next to the new label "Counts for a grade, no due date in Canvas"; `scripts/live_check.py` ~194 heading "Graded, no date in Canvas".
- **Tests tied to the wall clock:** dates more than ~180 days from now show their year, and several tests and the evals' `local_due` check use Dec 2026 dates without passing `now`: they will start failing around mid-2027. Pin `chief.dates.utcnow` in tests/conftest.py and pass the case's now in `evals/run_evals.py` (~106).

## 7. Research notes useful for scoring

- Canvas fields used: `GET /courses/:id/assignment_groups` (`group_weight`, `rules.drop_lowest`), the course's `apply_assignment_group_weights`, each assignment's `assignment_group_id`, `omit_from_final_grade`, `grading_type`, `points_possible`.
- Testers read group names as due dates: prefer the relative time ("in 41 hours") already on the line.
- Points can be NaN, Infinity or 400 digits long in odd data: normalize, the scorer and the laptop sync treat them as unknown (PR #2).
- When two test suites run at once they share `~/.semester-chief/ledger.json`: give each `CHIEF_DATA_DIR=<its own temp folder>`, or rate-limit tests fail at random.
- Full write-ups in Thom's Drive (ask him; not in the repo): "Student deadline agent landscape" (competitors, what students use) and "Streamlit app robustness attacks".

## 8. Next feature idea (Thom, Dec 2): a chat on the right

- **What:** a chat panel on the right where the student asks about their priorities and anything in the documents the site already reads (syllabus PDFs, assignment instructions, announcements, course files), with answers that link to the right Canvas page or file.
- **Why, with a real example:** on Dec 2 Thom could not find the hackathon submission deadline. It is only in the instructions PDF ("Deliverables — 11:59pm, Thursday 3 December": app URL and video, submitted on Canvas), not in a Canvas assignment, so a Canvas-based deadline list shows only "Fri Dec 4 (time TBC) Hackathon" from the syllabus. A chat that reads course files would answer in seconds. It also shows that deadlines hide in files other than the syllabus, which today's syllabus-only extraction does not scan.
- **How it could fit the current design (suggestions, not built):**
  - Reuse the agent's read-only tools (assignments, syllabus text, announcements) and the PDF/DOCX text extraction `chief/sources/canvas_live.py` already has for syllabi, extended to course files.
  - Every answer carries a verbatim quote that code checks against the source text (the same check as syllabus deadlines), and links built only from Canvas data (the item's or file's own Canvas URL), never from model text.
  - Dates and order still come from code: the chat explains and points, it does not re-rank.
  - Course text is untrusted: the same hidden-text stripping and flags as the agent; no send or write tools.
  - Cost: the same caps as AI plan (per run, per session, per hour, per day).
  - Layout: Streamlit has no right-hand sidebar; a right column on desktop, and the chat input under the week (or in a popover) on phones.
  - CLAUDE.md's feature freeze applies: after Friday unless the team decides otherwise.
