# Handover: rank by share of the final grade (for Alexandre, Dec 2)

**Status:** draft branch `handover-grade-share`, **not merged, not live**. The live app is `main` (robustness fixes, PR #2). Merging this changes the ranking, the demo student and the numbers quoted in docs/VIDEO_SCRIPT.md: agree the timing with Thom first.

## Why (Thom, reviewing his own week on Dec 2)

1. **Raw points are not comparable across courses.** His #1 was a 160-point project in 15.456, above a 10-point homework in 15.457; the scorer gave `min(points / 100, 1) * 0.5`, so points from different courses were compared as if they were the same currency.
2. **"First step: Open it, skim every question, and do the first one now."** This is the code fallback (`chief/agent.py` `_default_note`), the same sentence for every assignment. Not useful.
3. **"Due in the next 7 days"** is a bucket name, but it reads as the due date (his HW6 was due in 41 hours).
4. **He wants verbatim syllabus facts** next to the item (how much homework vs projects vs exams count) and a link to the syllabus. A short summary of what the assignment asks is welcome only if it is specific.

## What we agreed

- **Rank by each item's share of the course grade, computed by code (no AI):**
  - Canvas weighted course (`apply_assignment_group_weights`): share = group weight / (sum of the weights of groups that hold graded work) × points / (points of the graded work in that group). Shown as "≈16% of grade".
  - Any other course: share = points / points of the course's graded work, only with at least 4 graded assignments worth 50+ points in all. Shown as "≈16% of Canvas points" (honest: Canvas may not hold every graded component).
  - Share unknown (syllabus items, events, small courses, old snapshots): the old scorer, byte for byte.
  - In the scorer, a share counts like points × 10 (10% of the grade weighs what 100 points did); "major" (start now) means 10%+ of the grade.
- **Display:** the share instead of bare points; no bucket label except "Overdue" and the no-date label; a **syllabus** link next to "open in Canvas", built only from the item's own Canvas URL.
- **First step:** generic steps removed (the overdue one stays). Instead, when the description has one, a verbatim line picked by code: "From the instructions: “…”" (a deliverable sentence, 20-200 characters, skipping suspicious, dated or boilerplate sentences). A model-written step is shown only if it shares 4+ consecutive words with the instructions.
- **Syllabus grading line**, verbatim: "Syllabus: “Problem sets 25%”", matched to the item by its group name or title, when the syllabus was read.
- **Demo student:** 7 weighted courses and 1 unweighted (FIN 556), with specific instructions on the top items.

## What is on the branch

- New: `chief/grades.py` (share maths, scorer helpers, syllabus URL), `chief/quotes.py` (instruction line, syllabus grading line, grounding check), `tests/test_grade_share.py` (62 tests).
- Changed: `chief/scorer.py`, `chief/agent.py`, `chief/models.py` (Item: `grade_share`, `grade_basis`, `grade_group`), `chief/sources/base.py` and `canvas_live.py` (`assignment_groups()`), `chief/tools.py`, `chief/synth.py`, `chief/summary.py`, `chief/render.py`, `app.py` (the priority entry only), `docs/EVAL_LOG.md` (one row).

Demo top 5 after the change ("Priorities by Thu 12/10"): FIN 556 Problem Set 6 ≈8.4% of Canvas points · FIN 531 Term sheet memo ≈15% of grade · CS 576 Homework 7 ≈4.9% · FIN 533 Problem Set 4 ≈6.7% · FIN 557 Homework 6 ≈4.5%. Milestone 2 (≈23%) becomes "start now"; the missing pitch book shows ≈50%.

## To finish (about 45 minutes and $0.02)

1. **Re-record the demo run** (the demo data changed, so the stored run no longer matches): `PARLEY_API_KEY=... python scripts/record_demo_run.py` with the key from your own environment (never in a file or a chat), then `python scripts/record_demo_run.py --check`.
2. **Full suite:** 42 tests fail today (tests/test_dec1_app.py 28, tests/test_lean.py 12, tests/test_summary.py 2), all with the untouched demo student showing no plan (`'NoneType' object has no attribute 'usage'`) because the recording does not match. Re-recording should clear them; check.
3. **Evals:** `python -m evals.run_evals` is already 25/25. Case 01 keeps its order with higher scores; in case 04 "Exam Review Worksheet" (10 of the course's 85 points) joins the plan as start now. Held-out and blind cases were not edited.
4. **docs/VIDEO_SCRIPT.md** quotes "score 154.0 … 160 points" and the old order: update it only if this merges before the video is recorded.
5. Pull request, a teammate's approval (main is protected), merge. Run the four checks of ITERATION_LOG "Deploy a fix in the hour" first.

## Known limits and open decisions

- Shares overstate homework when exams or participation are not in Canvas (the weighted rule renormalizes over groups that hold graded work, as Canvas does). The syllabus grading line is the honest counterweight; using it to compute a share is not built.
- Drop-lowest rules are ignored ("≈"); duplicate postings count twice in the denominator.
- `normalize.guess_kind` still needs 20+ raw points to call an item a project, so a 10-point memo worth 15% stays an "assignment".
- The recorded model first steps all paraphrase, so the grounding rule drops them and the instructions line shows instead. Asking the model to quote the instructions means a prompt change: re-record, `python -m evals.run_evals --agent`, a row in EVAL_LOG.md, and the two other teammates' approval.
- One extra Canvas request per weighted course (counts toward the per-plan request cap).
- The syllabus link is hidden on the demo (fictional host, like "open in Canvas"); the grading line needs the syllabi read (AI plan or the recorded run), not the Quick plan.

## Useful findings from the Dec 1-2 red team and research

- **Dates:** testers typed years like 4000; impossible dates are now refused, and dates more than ~180 days away show their year (shipped in PR #2). A date-only due typed in the demo editor means 23:59 local.
- **Labels:** students read group names as due dates; prefer the relative time ("in 41 hours") already on the line.
- **Odd numbers:** NaN, Infinity and 400-digit points are treated as unknown in normalize, the scorer and the laptop sync (shipped).
- **Canvas data used here:** `GET /courses/:id/assignment_groups` (`group_weight`, `rules.drop_lowest`), the course's `apply_assignment_group_weights`, and each assignment's `assignment_group_id`, `omit_from_final_grade`, `grading_type`.
- **Policy risk:** Canvas's API docs say apps used by several people should use OAuth rather than pasted tokens; an MIT Canvas admin can revoke tokens. Fine for the hackathon, worth saying if asked.
- **Testing:** test runs share `~/.semester-chief/ledger.json`; when two suites run at once, give each `CHIEF_DATA_DIR=<its own temp folder>` or rate-limit tests fail at random.
- Full write-ups (in Thom's Drive, not in the repo): "Streamlit app robustness attacks" and "Student deadline agent landscape".
