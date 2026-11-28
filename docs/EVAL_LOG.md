# Eval log

One row per eval run that changed something. Cases live in `evals/cases/` and were written by someone who had not seen the scorer or the prompt (held out). Success criterion: a case passes when every expectation in it holds.

| Date | Change | Layer | Pass | Failure modes | Cost |
|---|---|---|---|---|---|
| Nov 27 | First run against the 12 blind cases | code only | 11/12 | missed_deadline ×1 (08: 150-pt capstone due in 10 days left out because its start-by date was 5 days away) | free |
| Nov 27 | Scorer: exams, projects and 50+ pt items due within 14 days go in "Start now" | code only | 12/12 | none | free |
| Nov 27 | First full agent run (gpt-5.4-mini via Parley), same 12 cases | agent | 12/12 | none | $0.049 total |
| Nov 27 | Added cases 13-15 (auto-graded missing work, all-day exam event seen from Pacific time, similar titles that are different work), written from the red-team findings | code only | 13/15 | missed_deadline (13: Canvas' missing-submission policy graded an unsubmitted lab 0 and it counted as done), timezone_error (14: the all-day exam event was read as a timed event and shown as Wed Dec 9, 9:00 PM Pacific, the wrong day) | free |
| Nov 27 | Fixes: `missing` beats an auto-grade with nothing submitted; all-day events keep their day, due end of day, time TBC | code only | 15/15 | none | free |
| Nov 27 | Full agent run after the red-team fixes, all 15 cases | agent | 15/15 | none | $0.062 total |

Note: cases 13-15 were written without reading `chief/`, but their scenarios were suggested by the red-team findings, so they are regression cases rather than held out; and case 08 is no longer truly held out (the scorer fix above was made after seeing it fail). Add 2-3 fresh cases written by someone who hasn't read `chief/scorer.py` before quoting a held-out rate on demo day.

Per-case agent traces (every model call and tool call) are in `evals/results/agent/`.
