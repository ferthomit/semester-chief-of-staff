# Friend feedback log

Paste each friend's replies below as a new entry. Evan forwards responses here; Claude triages
against `chief/` code and `docs/RED_TEAM.md` findings log conventions.

Format per entry:

```
## [Name/initials] — [date]

1. Tried: ...
2. Observed: ...
3. Expected: ...
4. Notes: ...
5. Rating: X/5

Triage: [pending | matches known issue in docs/RED_TEAM.md | new finding | not a bug]
```

---

## Friend 1 — 2026-12-01

1. Tried: In "Under the hood" → demo data section, typed random/spam characters into a field. Also edited a date's year to something like "4000".
2. Observed: Random characters produced an error banner: "Done: 0 model calls, 0 tool calls, $0.000, 0.0s" then "falling back to the code-only plan: unexpected error (TypeError)" — app did not crash, fell back to the code-only plan. Setting the year to ~4000 made the "Priorities" section disappear entirely; pressing "AI plan" again brought it back.
3. Expected: Not stated explicitly — reporter wasn't sure if this counted as "breaking" it, flagging it for us to judge.
4. Notes: Thought the tool was pretty useful, said they might use it for real. Hasn't tried it on their own assignments yet, so treat the rating with a grain of salt.
5. Rating: 5/5 (self-caveated — no real-use testing yet)

Triage: pending — the TypeError on malformed demo-data input and the disappearing "Priorities" section on an out-of-range year both look like real edge-case bugs worth checking against `chief/` input validation and `docs/RED_TEAM.md`'s edge-case findings (3.x series).
