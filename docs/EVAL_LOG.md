# Eval log

One row per eval run that changed something. Cases live in `evals/cases/` and were written by someone who had not seen the scorer or the prompt (held out). Success criterion: a case passes when every expectation in it holds.

| Date | Change | Layer | Pass | Failure modes | Cost |
|---|---|---|---|---|---|
| Nov 27 | First run against the 12 blind cases | code only | 11/12 | missed_deadline ×1 (08: 150-pt capstone due in 10 days left out because its start-by date was 5 days away) | free |
| Nov 27 | Scorer: exams, projects and 50+ pt items due within 14 days go in "Start now" | code only | 12/12 | none | free |
| Nov 27 | First full agent run (gpt-5.4-mini via Parley), same 12 cases | agent | 12/12 | none | $0.049 total |

Note: case 08 is no longer truly held out (the scorer fix above was made after seeing it fail). Add 2-3 fresh cases written by someone who hasn't read `chief/scorer.py` before quoting a held-out rate on demo day.

Per-case agent traces (every model call and tool call) are in `evals/results/agent/`.
