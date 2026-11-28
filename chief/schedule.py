"""From "every Sunday at 6pm" to a GitHub Actions schedule in the student's private repo.

Three public functions (the app calls them; nothing here uses a model or the network):

- parse_schedule(text, tzname) -> Schedule | None
      Deterministic reading of common phrasings ("every Sunday at 6pm", "daily at 7:30",
      "every weekday at 8", "Mon and Thu at 9pm", "twice a week", "every morning").
      None when the text has no day, frequency or time in it (or asks for something a
      weekly cron cannot express: monthly, every other week, hourly).
- render_workflow(schedule, *, drive_sync, remote_name="gdrive") -> str
      The complete .github/workflows/semester-chief.yml for the student's private copy.
- claude_setup_prompt(schedule, *, drive_sync) -> str
      A prompt the student pastes into Claude Code to do the whole setup with `gh`.

GitHub reads cron times in UTC. The cron is computed with the time zone's offset TODAY,
so after a daylight-saving change the email arrives one hour earlier or later; every
Schedule carries a warning that says when and by how much.

`python -m chief.schedule "every Sunday at 6pm" --tz America/New_York [--drive]` prints
a workflow; `python -m chief.schedule --template` prints the file shipped in this repo.
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

TEMPLATE_REPO = "ferthomit/semester-chief-of-staff"
WORKFLOW_FILE = "semester-chief.yml"
DEFAULT_REMOTE = "gdrive"
DEFAULT_TIME = (7, 0)            # when a day is given but no time
MAX_TEXT = 300

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")  # date.weekday() order
WEEKDAY_SET = frozenset(range(5))
ALL_DAYS = frozenset(range(7))

_DAY_WORDS: dict[str, int] = {}
for _i, _names in enumerate((("mon", "monday"), ("tue", "tues", "tuesday"), ("wed", "weds", "wednesday"),
                             ("thu", "thur", "thurs", "thursday"), ("fri", "friday"),
                             ("sat", "saturday"), ("sun", "sunday"))):
    for _n in _names:
        _DAY_WORDS[_n] = _i
        _DAY_WORDS[_n + "s"] = _i          # "mondays", "thurs" -> "thurss" is harmless
_RANGE_WORDS = {"-", "to", "through", "thru", "till", "until"}

_PERIODS = {"morning": (7, 0), "afternoon": (14, 0), "evening": (19, 0), "night": (21, 0),
            "tonight": (21, 0), "noon": (12, 0), "midday": (12, 0), "midnight": (0, 0)}
_PM_PERIODS = {"afternoon", "evening", "night", "tonight"}

_UNSUPPORTED = re.compile(
    r"\b(months?|monthly|fortnight\w*|bi-?weekly|every\s+other|every\s+(?:2|3|4|two|three|four)\s+(?:weeks|days)|"
    r"hours?|hourly|minutes?|years?|yearly|annual\w*|quarter\w*)\b")
_AMPM = re.compile(r"\b(\d{1,2})(?::([0-5]\d))?\s*(am|pm)\b")
_HHMM = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_NOON = re.compile(r"\b(noon|midday|midnight)\b")
_HFR = re.compile(r"\b([01]?\d|2[0-3])h([0-5]\d)?\b")                    # "18h", "18h30"
_AT_HOUR = re.compile(r"(?:\b(?:at|around|by)\s+|@\s*)([01]?\d|2[0-3])\b(?!\s*:)")
_TIMES_A_WEEK = re.compile(r"\b(once|twice|thrice|one\s+time|two\s+times|three\s+times|[123]\s*(?:x|times))\s+"
                           r"(?:a|per|each|every)\s+week\b")
_COUNT = {"once": 1, "one time": 1, "twice": 2, "two times": 2, "thrice": 3, "three times": 3}
_EXCEPT = re.compile(r"\b(?:except(?:\s+on)?|excluding|but\s+not(?:\s+on)?|not\s+on|other\s+than)\b")
_CRON_RE = re.compile(r"^[0-9*,\-/]+( [0-9*,\-/]+){4}$")
_REMOTE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-]{0,40}$")


@dataclass
class Schedule:
    cron: str                 # GitHub Actions cron, in UTC: "0 23 * * 0"
    human: str                # "Every Sunday at 6:00 PM (America/New_York)"
    kind: str                 # "weekly" | "daily" | "weekdays" | "custom"
    local_time: str           # "18:00", in the student's time zone
    days: list[str]           # ["Sunday"], Monday-first order
    warnings: list[str] = field(default_factory=list)
    tzname: str = "UTC"


# --------------------------------------------------------------------------- parsing

def _normalize(text: str) -> str:
    t = text[:MAX_TEXT].lower()
    t = re.sub(r"\b([ap])\.\s?m\b\.?", r"\1m", t)          # "6 p.m." -> "6 pm"
    t = t.replace("o'clock", "").replace("’", "'")
    t = re.sub(r"[,;!?()\"]", " ", t)
    t = re.sub(r"\s*[-–—]\s*", " - ", t)                   # "mon-fri" -> "mon - fri"
    return " ".join(t.split())


def _find_times(t: str) -> tuple[list[tuple[int, int]], list[str], bool]:
    """(times found in order, warnings, whether the first one had no am/pm)."""
    found: list[tuple[int, int, int, bool]] = []          # (position, hour, minute, bare)
    masked = t
    warnings: list[str] = []

    def take(rx: re.Pattern, conv) -> None:
        nonlocal masked
        for m in list(rx.finditer(masked)):
            hm = conv(m)
            if hm is not None:
                found.append((m.start(), hm[0], hm[1], hm[2]))
            masked = masked[:m.start()] + " " * (m.end() - m.start()) + masked[m.end():]

    def ampm(m: re.Match):
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if m.group(3) == "pm" else 0)
        return h, mi, False

    take(_AMPM, ampm)
    take(_HHMM, lambda m: (int(m.group(1)), int(m.group(2)), False))
    take(_HFR, lambda m: (int(m.group(1)), int(m.group(2) or 0), False))
    take(_AT_HOUR, lambda m: (int(m.group(1)), 0, True))
    take(_NOON, lambda m: (0 if m.group(1) == "midnight" else 12, 0, False))
    found.sort()
    times = [(h, mi) for _, h, mi, _ in found]
    bare = bool(found) and found[0][3]
    if len(times) > 1:
        warnings.append(f"Only one time per day is supported: using {_fmt12(*times[0])}.")
    return times, warnings, bare


def _find_days(t: str) -> tuple[set[int], bool]:
    """(weekday numbers, whether the text says 'every day')."""
    words = t.split()
    days: set[int] = set()
    daily = bool(re.search(r"\b(daily|everyday|every\s+day|each\s+day|all\s+week|7\s+days\s+a\s+week)\b", t))
    if re.search(r"\b(weekdays?|workdays?|work\s+days?|business\s+days?)\b", t):
        days |= WEEKDAY_SET
    if re.search(r"\bweekends?\b", t):
        days |= {5, 6}
    i = 0
    while i < len(words):
        w = words[i]
        if w in _DAY_WORDS:
            if i + 2 < len(words) and words[i + 1] in _RANGE_WORDS and words[i + 2] in _DAY_WORDS:
                a, b = _DAY_WORDS[w], _DAY_WORDS[words[i + 2]]
                k = a
                while True:
                    days.add(k)
                    if k == b:
                        break
                    k = (k + 1) % 7
                i += 3
                continue
            days.add(_DAY_WORDS[w])
        i += 1
    return days, daily


def _fmt12(h: int, m: int) -> str:
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _cron_days(days: set[int], shift: int) -> str:
    """Python weekdays (Mon=0) shifted by `shift` days -> cron day-of-week field (Sun=0)."""
    if set(days) == ALL_DAYS:
        return "*"
    nums = sorted({((d + shift) % 7 + 1) % 7 for d in days})
    parts: list[str] = []
    run = [nums[0]]
    for n in nums[1:] + [None]:
        if n is not None and n == run[-1] + 1:
            run.append(n)
            continue
        parts.append(f"{run[0]}-{run[-1]}" if len(run) >= 3 else ",".join(str(x) for x in run))
        if n is not None:
            run = [n]
    return ",".join(parts)


def _zone(tzname: str) -> tuple[ZoneInfo, str, list[str]]:
    try:
        name = str(tzname or "").strip()
        if not name or len(name) > 64:
            raise ValueError
        return ZoneInfo(name), name, []
    except Exception:
        shown = re.sub(r"[^A-Za-z0-9_/+\-]", "", str(tzname or ""))[:40] or "(none)"
        return ZoneInfo("UTC"), "UTC", [f"Unknown time zone {shown}: times are read as UTC."]


def _next_offset_change(tz: ZoneInfo, today: date, at: time) -> Optional[tuple[date, timedelta]]:
    """First day within ~13 months whose UTC offset (at the schedule's local time) differs
    from today's, with the new offset."""
    base = datetime.combine(today, at, tzinfo=tz).utcoffset()
    for i in range(1, 400):
        d = today + timedelta(days=i)
        off = datetime.combine(d, time(12, 0), tzinfo=tz).utcoffset()
        if off != base:
            return d, off
    return None


def parse_schedule(text: str, tzname: str, *, now: Optional[datetime] = None) -> Optional[Schedule]:
    """Read a one-sentence schedule. Returns None when it cannot be understood.

    `now` (aware) fixes "today" for the UTC conversion; default: the current time."""
    if not isinstance(text, str) or not text.strip():
        return None
    t = _normalize(text)
    if _UNSUPPORTED.search(t):
        return None
    tz, tzshown, warnings = _zone(tzname)

    parts = _EXCEPT.split(t, maxsplit=1)
    main, excluded = parts[0], (parts[1] if len(parts) == 2 else "")
    times, time_warn, bare = _find_times(t)          # a time may follow the "except ..." part
    days, daily = _find_days(main)
    periods = re.findall(r"\b(mornings?|afternoons?|evenings?|nights?|tonight|noon|midday|midnight)\b", main)
    period = periods[0].removesuffix("s") if periods else None
    count_m = _TIMES_A_WEEK.search(main)
    count = 0
    if count_m:
        word = " ".join(count_m.group(1).split())
        count = _COUNT.get(word) or int(word[0])        # "2x" / "3 times" -> the digit
    weekly_word = bool(re.search(r"\b(weekly|every\s+week|each\s+week|once\s+a\s+week)\b", main))

    if not (times or days or daily or period or count or weekly_word):
        return None

    # --- time of day
    if times:
        h, m = times[0]
        if bare and period in _PM_PERIODS and 1 <= h <= 11:
            h += 12                                    # "every evening at 6" -> 18:00
        elif bare and 1 <= h <= 6 and not period:
            warnings.append(f"Read 'at {h}' as {_fmt12(h, 0)}; write {h}pm if you meant the evening.")
        warnings += time_warn
    elif period:
        h, m = _PERIODS[period]
    else:
        h, m = DEFAULT_TIME
        warnings.append(f"No time given: {_fmt12(h, m)}.")

    # --- days
    if daily or (not days and period and not count and not weekly_word):
        days = set(ALL_DAYS)
    if not days:
        if count >= 2:
            days = {0, 3} if count == 2 else {0, 2, 4}
            warnings.append(f"No days given: {_join([WEEKDAYS[d] for d in sorted(days)])}.")
        elif count == 1 or weekly_word:
            days = {6}
            warnings.append("No day given: Sunday.")
        else:
            days = set(ALL_DAYS)
            warnings.append("No day given: every day.")
    if excluded:
        ex_days, ex_daily = _find_days(excluded)
        days -= ex_days
        if not days or ex_daily:
            return None

    # --- UTC conversion (today's offset)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = now.astimezone(tz).date()
    local = datetime.combine(today, time(h, m), tzinfo=tz)
    utc = local.astimezone(timezone.utc)
    shift = (utc.date() - today).days
    cron = f"{utc.minute} {utc.hour} * * {_cron_days(days, shift)}"

    # --- words
    names = [WEEKDAYS[d] for d in sorted(days)]
    if set(days) == ALL_DAYS:
        kind, when = "daily", "Every day"
    elif set(days) == WEEKDAY_SET:
        kind, when = "weekdays", "Every weekday (Monday to Friday)"
    elif len(days) == 1:
        kind, when = "weekly", f"Every {names[0]}"
    else:
        kind, when = "custom", f"Every {_join(names)}"
    human = f"{when} at {_fmt12(h, m)} ({tzshown})"

    utc_hm = f"{utc.hour:02d}:{utc.minute:02d} UTC"
    change = _next_offset_change(tz, today, time(h, m))
    if change:
        d, new_off = change
        new_local = (local + (new_off - local.utcoffset())).time()
        later = "later" if new_off > local.utcoffset() else "earlier"
        warnings.append(
            f"GitHub runs schedules in UTC: {utc_hm} is {_fmt12(h, m)} in {tzshown} today. After the clocks "
            f"change on {d.strftime('%b')} {d.day}, {d.year} it will arrive at {_fmt12(new_local.hour, new_local.minute)} "
            f"(one hour {later}) until you update the cron (make a new one on the setup page).")
    else:
        warnings.append("GitHub runs schedules in UTC, like this one." if tzshown == "UTC" else
                        f"GitHub runs schedules in UTC: {utc_hm} is {_fmt12(h, m)} in {tzshown}.")
    warnings.append("GitHub can start scheduled runs a few minutes late, more at busy times.")
    return Schedule(cron=cron, human=human, kind=kind, local_time=f"{h:02d}:{m:02d}", days=names,
                    warnings=warnings, tzname=tzshown)


# --------------------------------------------------------------------------- workflow

def _comment(text: str) -> str:
    """One safe YAML comment line's text (no newlines, no control characters)."""
    return re.sub(r"[\x00-\x1f\x7f]", " ", str(text))[:200]


def _check_schedule(schedule: Schedule) -> None:
    if not isinstance(schedule, Schedule) or not _CRON_RE.fullmatch(str(schedule.cron or "")):
        raise ValueError("Not a valid schedule (expected a Schedule with a 5-field cron).")


def _remote(remote_name: str) -> str:
    name = str(remote_name or "").strip().rstrip(":")
    return name if _REMOTE_RE.match(name) else DEFAULT_REMOTE


_SETUP_STEPS = """\
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
          cache: pip
      - name: Install
        run: pip install -r requirements.txt
"""


def _workflow_yaml(on_block: str, header: list[str], *, drive_sync: bool, remote: str) -> str:
    head = "\n".join("# " + _comment(line) if line else "#" for line in header)
    mirror_env = ("          HAS_RCLONE_CONFIG: ${{ secrets.RCLONE_CONFIG != '' }}\n" if drive_sync else "")
    mirror_out = ("      mirror: ${{ steps.secrets.outputs.mirror }}\n" if drive_sync else "")
    mirror_check = ("""\
          if [ "$HAS_CANVAS_TOKEN" = "true" ] && [ "$HAS_RCLONE_CONFIG" = "true" ]; then
            echo "mirror=true" >> "$GITHUB_OUTPUT"
          else
            echo "mirror=false" >> "$GITHUB_OUTPUT"
          fi
""" if drive_sync else "")
    out = f"""{head}
name: Semester chief

on:
{on_block}
permissions:
  contents: read

concurrency:
  group: semester-chief
  cancel-in-progress: false

jobs:
  check:
    name: Check setup
    runs-on: ubuntu-latest
    timeout-minutes: 5
    outputs:
      digest: ${{{{ steps.secrets.outputs.digest }}}}
{mirror_out}    steps:
      - name: Check that the secrets are set
        id: secrets
        env:
          HAS_CANVAS_TOKEN: ${{{{ secrets.CANVAS_TOKEN != '' }}}}
          HAS_EMAIL_TO: ${{{{ secrets.EMAIL_TO != '' }}}}
{mirror_env}        run: |
          if [ "$HAS_CANVAS_TOKEN" = "true" ] && [ "$HAS_EMAIL_TO" = "true" ]; then
            echo "digest=true" >> "$GITHUB_OUTPUT"
          else
            echo "digest=false" >> "$GITHUB_OUTPUT"
            echo "::notice title=Not set up yet::Add the CANVAS_TOKEN and EMAIL_TO secrets (Settings > Secrets and variables > Actions) to get your email. See docs/SETUP.md. Nothing was sent."
          fi
{mirror_check}
  digest:
    name: Priorities email
    needs: check
    if: needs.check.outputs.digest == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 20
    steps:
{_SETUP_STEPS}      - name: Build and send the email
        env:
          CANVAS_URL: ${{{{ secrets.CANVAS_URL }}}}
          CANVAS_TOKEN: ${{{{ secrets.CANVAS_TOKEN }}}}
          EMAIL_TO: ${{{{ secrets.EMAIL_TO }}}}
          SMTP_HOST: ${{{{ secrets.SMTP_HOST }}}}
          SMTP_PORT: ${{{{ secrets.SMTP_PORT }}}}
          SMTP_USER: ${{{{ secrets.SMTP_USER }}}}
          SMTP_PASSWORD: ${{{{ secrets.SMTP_PASSWORD }}}}
          SMTP_FROM: ${{{{ secrets.SMTP_FROM }}}}
          PARLEY_API_KEY: ${{{{ secrets.PARLEY_API_KEY }}}}
          ANTHROPIC_API_KEY: ${{{{ secrets.ANTHROPIC_API_KEY }}}}
          OPENAI_API_KEY: ${{{{ secrets.OPENAI_API_KEY }}}}
          DIGEST_PROVIDER: ${{{{ vars.DIGEST_PROVIDER }}}}
          DIGEST_MODEL: ${{{{ vars.DIGEST_MODEL }}}}
        run: python -m chief.digest
"""
    if drive_sync:
        out += f"""
  mirror:
    name: Cloud folder mirror
    needs: check
    if: needs.check.outputs.mirror == 'true'
    runs-on: ubuntu-latest
    timeout-minutes: 60
    env:
      RCLONE_REMOTE: ${{{{ secrets.RCLONE_REMOTE || '{remote}:Canvas' }}}}
    steps:
{_SETUP_STEPS}      - name: Install rclone
        run: |
          sudo apt-get update -qq
          sudo apt-get install -y -qq rclone
      - name: Write the rclone config
        env:
          RCLONE_CONFIG_TEXT: ${{{{ secrets.RCLONE_CONFIG }}}}
        run: |
          mkdir -p ~/.config/rclone
          printf '%s\\n' "$RCLONE_CONFIG_TEXT" > ~/.config/rclone/rclone.conf
          chmod 600 ~/.config/rclone/rclone.conf
      - name: List what the cloud folder already has
        run: |
          rclone lsjson -R --files-only "$RCLONE_REMOTE" > remote_listing.json 2>/dev/null || echo "[]" > remote_listing.json
      - name: Download new Canvas files
        env:
          CANVAS_URL: ${{{{ secrets.CANVAS_URL }}}}
          CANVAS_TOKEN: ${{{{ secrets.CANVAS_TOKEN }}}}
        run: python -m chief.sync --out mirror --skip-list remote_listing.json
      - name: Copy them to the cloud folder (copy never deletes)
        run: |
          rclone copy mirror "$RCLONE_REMOTE" --log-level ERROR
      - name: Remove the rclone config
        if: always()
        run: |
          rm -f ~/.config/rclone/rclone.conf
"""
    return out


def render_workflow(schedule: Schedule, *, drive_sync: bool, remote_name: str = DEFAULT_REMOTE) -> str:
    """The complete workflow file for the student's PRIVATE copy of the repository:
    their schedule plus a manual "Run workflow" button; a setup check that skips (green,
    with a notice) while CANVAS_TOKEN / EMAIL_TO are missing; the email job; and, with
    drive_sync, a job that mirrors Canvas files to RCLONE_REMOTE (default <remote>:Canvas)."""
    _check_schedule(schedule)
    remote = _remote(remote_name)
    header = [
        "Semester chief of staff: your priorities email, on your schedule.",
        f"Schedule: {schedule.human}",
        f'GitHub reads cron in UTC: "{schedule.cron}" is that time at today\'s UTC offset.',
        "After a daylight-saving change it arrives one hour earlier or later; GitHub may also",
        "start a few minutes late. Make a new cron on the setup page, or edit the line below.",
        "Your settings live in Settings > Secrets and variables > Actions (see docs/SETUP.md).",
    ]
    on_block = f'  schedule:\n    - cron: "{schedule.cron}"\n  workflow_dispatch: {{}}\n'
    return _workflow_yaml(on_block, header, drive_sync=drive_sync, remote=remote)


def render_template() -> str:
    """The workflow shipped in the public template repo (.github/workflows/semester-chief.yml).
    It never runs by itself: manual runs only, a commented-out schedule, and a setup check
    that finds no secrets on the public repo and stops (green) with a notice."""
    header = [
        "Semester chief of staff: your priorities email, on your schedule.",
        "",
        "This copy does NOT run on a schedule. In your own PRIVATE copy of the repository",
        "(Use this template > Private), either paste the file made on the setup page, or",
        'remove the "#" in front of the two schedule lines below and set your time IN UTC',
        '(example: "0 23 * * 0" = Sundays 23:00 UTC = 6 PM in New York in winter).',
        "Settings go in Settings > Secrets and variables > Actions. Guide: docs/SETUP.md.",
    ]
    on_block = ('  workflow_dispatch: {}\n'
                '  # schedule:\n'
                '  #   - cron: "0 23 * * 0"\n')
    return _workflow_yaml(on_block, header, drive_sync=True, remote=DEFAULT_REMOTE)


# --------------------------------------------------------------------------- Claude Code prompt

def claude_setup_prompt(schedule: Schedule, *, drive_sync: bool) -> str:
    """A plain prompt for Claude Code that sets everything up with the GitHub CLI. The
    student types every secret themselves; Claude never sees or echoes one."""
    _check_schedule(schedule)
    workflow = render_workflow(schedule, drive_sync=drive_sync)
    remote = f"{DEFAULT_REMOTE}:Canvas"
    mirror_secrets = (f"""
   rclone config show {DEFAULT_REMOTE} | gh secret set RCLONE_CONFIG --repo OWNER/REPO
      (needs rclone on my laptop with a remote named "{DEFAULT_REMOTE}"; if I don't have it yet, walk me
      through `rclone config` first: new remote, name {DEFAULT_REMOTE}, type drive, scope drive.file;
      see docs/SETUP.md, "Optional: mirror your Canvas files")""" if drive_sync else "")
    mirror_setting = (f"""
   - RCLONE_REMOTE: the cloud folder, like {remote} (remote name, colon, folder)""" if drive_sync else "")
    secret_kinds = "Canvas token, passwords, API keys" + (", rclone config" if drive_sync else "")
    mirror_line = (f"Cloud folder mirror: yes (Canvas files copied with rclone to {remote}, or the folder I choose)."
                   if drive_sync else "Cloud folder mirror: no.")
    return f"""Set up "Semester chief of staff" for me: a scheduled email with my Canvas priorities and a calendar file of my deadlines, sent by GitHub Actions from my own PRIVATE copy of the template repository https://github.com/{TEMPLATE_REPO}.

My schedule: {schedule.human}. GitHub cron (UTC): "{schedule.cron}".
{mirror_line}

Rules:
- Never ask me to paste a secret ({secret_kinds}) into this chat, and never read, print, echo, log or save a secret or a file that contains one. For each secret, give me the exact `gh secret set` command and I will run it myself in a separate terminal window: gh asks for the value without showing it.
- The new repository must be private. Change nothing else on my GitHub account.
- Don't send any email yourself; the workflow does that.

Steps:
1. Check that the GitHub CLI works: `gh auth status`. If it is missing or logged out, ask me to install it and run `gh auth login` myself, then continue.
2. Create my private copy from the template and clone it (ask me first if I want a different name):
   gh repo create semester-chief --template {TEMPLATE_REPO} --private --clone
   Then work inside that folder. Below, OWNER/REPO means my new repository; fill it in for me.
3. Settings that are not secret: ask me for these values, then set each one with `gh secret set NAME --body "VALUE" --repo OWNER/REPO`:
   - CANVAS_URL: my school's Canvas address, like https://canvas.example.edu
   - EMAIL_TO: the ONE address that receives the email
   - SMTP_HOST and SMTP_PORT: my mail server (Gmail: smtp.gmail.com and 587)
   - SMTP_USER and SMTP_FROM: the account that sends (Gmail: my Gmail address, for both){mirror_setting}
4. Secrets I type myself: tell me to run these one at a time in my own terminal, and wait until I say done:
   gh secret set CANVAS_TOKEN --repo OWNER/REPO
      (Canvas > Account > Settings > Approved integrations > New access token, with an expiry date)
   gh secret set SMTP_PASSWORD --repo OWNER/REPO
      (Gmail: an App Password, which needs 2-Step Verification; not my normal password)
   gh secret set PARLEY_API_KEY --repo OWNER/REPO
      (or ANTHROPIC_API_KEY or OPENAI_API_KEY; skip all three for the free plan computed by code only){mirror_secrets}
   Then run `gh secret list --repo OWNER/REPO` (it shows names only) and check that nothing is missing.
5. Replace .github/workflows/{WORKFLOW_FILE} with exactly this content, then commit and push it to the default branch:

```yaml
{workflow.rstrip()}
```

6. Start one run now: `gh workflow run {WORKFLOW_FILE} --repo OWNER/REPO`, wait a few seconds, then follow it with `gh run watch --repo OWNER/REPO` (choose the newest run). Tell me whether each job succeeded. If one failed, show me only the failed step's name and its error line (the logs contain counts and status only, never my data) and help me fix that setting; docs/SETUP.md has a Troubleshooting section.
7. Finish by telling me: check my inbox (and spam) for the email with deadlines.ics attached; the next one comes {schedule.human[0].lower() + schedule.human[1:]}; to stop it, run `gh workflow disable {WORKFLOW_FILE} --repo OWNER/REPO`; and delete the Canvas token in Canvas when I no longer need it.
"""


# --------------------------------------------------------------------------- CLI

def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m chief.schedule", description=__doc__.split("\n\n")[0])
    ap.add_argument("text", nargs="?", default="", help='e.g. "every Sunday at 6pm"')
    ap.add_argument("--tz", default="America/New_York", help="IANA time zone, e.g. Europe/Paris")
    ap.add_argument("--drive", action="store_true", help="add the cloud folder mirror job")
    ap.add_argument("--prompt", action="store_true", help="print the Claude Code setup prompt instead")
    ap.add_argument("--template", action="store_true", help="print the workflow shipped in the template repo")
    args = ap.parse_args(argv)
    if args.template:
        sys.stdout.write(render_template())
        return 0
    sched = parse_schedule(args.text, args.tz)
    if sched is None:
        print('Could not read that schedule. Try "every Sunday at 6pm" or "weekdays at 7:30am".', file=sys.stderr)
        return 2
    for w in sched.warnings:
        print(f"# note: {w}", file=sys.stderr)
    sys.stdout.write(claude_setup_prompt(sched, drive_sync=args.drive) if args.prompt
                     else render_workflow(sched, drive_sync=args.drive))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
