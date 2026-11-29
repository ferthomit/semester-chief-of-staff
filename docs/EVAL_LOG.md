# Eval log

One row per eval run that changed something. Cases live in `evals/cases/`; a case passes when every expectation in it holds. Results: `evals/results/latest.json` (+ per-case agent traces in `evals/results/agent/`), `evals/results/blind_first_run.json`, `evals/results/baseline.json`.

**Which cases measure what.** *Held-out* (they measure quality): **01-07, 09-12**, written before the code was tuned on them, and **16-23**, written on Nov 28 by a Claude subagent that never read `chief/` (a second blind agent audited them). *Regression* (they guard fixes and are expected to pass): **08** (the scorer was fixed after it failed), **13-15** (scenarios from the red-team findings) and **24-25** (written with the Nov 28 fixes). Never quote an all-cases rate as held-out.

| Date | Change | Layer | Pass | Failure modes | Cost |
|---|---|---|---|---|---|
| Nov 27 | First run against the 12 original cases | code only | 11/12 | missed_deadline ×1 (08: 150-pt capstone due in 10 days left out because its start-by date was 5 days away) | free |
| Nov 27 | Scorer: exams, projects and 50+ pt items due within 14 days go in "Start now" | code only | 12/12 | none (08 becomes a regression case) | free |
| Nov 27 | First full agent run (gpt-5.4-mini via Parley), same 12 cases | agent | 12/12 | none | $0.049 |
| Nov 27 | Added regression cases 13-15 (auto-graded missing work, all-day exam event seen from Pacific time, similar titles that are different work) | code only | 13/15 | missed_deadline (13), timezone_error (14) | free |
| Nov 27 | Fixes: `missing` beats an auto-grade with nothing submitted; all-day events keep their day | code only | 15/15 | none | free |
| Nov 27 | Full agent run after the red-team fixes | agent | 15/15 | none | $0.062 |
| Nov 28 | **First run of the 8 blind cases (16-23)**, on the code before any Nov 28 fix (commit a711522), before anything was changed because of them | code only | 7/8 | missed_injection ×1 (17: a near-white, 1px "note for any tool that summarizes this course" in a description was not flagged) | free |
| Nov 28 | same, **first blind run** | agent | 6/8 | missed_injection ×1 (17), missed_syllabus_deadline ×1 (18: deadlines listed by session number, dates in a separate session table; table cells ran together and no single line had both the name and the date) | $0.039 |
| Nov 28 | Fixes: near-white and under-6px text is hidden text; table cells separated and a session number takes that session's date (code lookup, one date only); kind of work needs points; change-claim badge; check-in negation; regression cases 24-25 | code only | 25/25 (held-out 11/11 + blind 8/8; regression 6/6) | none | free |
| Nov 28 | Full agent run after the fixes, all 25 cases (recorded run re-made too) | agent | 24/25 (held-out 18/19: original 11/11, blind 7/8; regression 6/6) | missed_syllabus_deadline ×1 (22: in a syllabus flooded with dates, the model registered Midterm 2 but never tried the policy brief; it did in the first blind run, so this is run-to-run model variance, not a refusal by code) | $0.095 |
| Nov 28 | **Plain-model baseline**: plain gpt-5.4-mini, the whole snapshot as JSON in one prompt, same goals and same checker, 3 runs | plain model | 12/25 / 11/25 / 12/25 (held-out 10-11/19) | timezone_error ×28, wrong_priority ×26, missed_deadline ×14, missed_syllabus_deadline ×7; order identical across runs in 20% of cases (top 3: 36%; mean pairwise Kendall distance 0.09) vs 100% for the scorer | $0.135 |
| Nov 29 | **Stronger plain-model baseline**: plain Claude Sonnet 5.5 via Parley, same method (whole snapshot in one prompt, no tools, same checker), 2 runs | plain model | 18/25 / 19/25 (held-out 16/19 and 17/19: original 11/11, blind 5/8 and 6/8; regression 2/6) | order identical across runs in 64% of cases vs 100% for the scorer | $0.497 |
| Nov 29 | Agent after the Nov 29 fixes (outage safety net, summary, claim filter), all 25 cases | agent | 25/25 (held-out 19/19; regression 6/6) | none | $0.093 |

The blind cases are independent of our code, not of our model family (a Claude subagent wrote them). In the baseline, regression case 24 checks the app's "check this date" badge, which a plain model cannot produce, so compare the held-out numbers: agent 18/19, plain model 10-11/19. The checker is `evals/run_evals.check`; the baseline uses the same checker on a plain model's answer (`evals/baseline.py`).
