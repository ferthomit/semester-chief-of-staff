# Make it automatic (5-10 minutes)

Get your priorities by email on your own schedule ("every Sunday at 6pm"), with a calendar file of every deadline attached, and optionally a copy of all your Canvas files in Google Drive. It runs in **your own private copy** of this repository, on GitHub Actions (free for this use). Nothing is stored on our server: your settings live only in your private repository's encrypted secrets.

## What you get

- **An email** at the times you choose: your ranked priorities for the coming week, why each one matters now, and a first step, plus `deadlines.ics` (open it to add every deadline to Outlook, Google or Apple Calendar).
- **Optional: a cloud folder** (Google Drive by default; OneDrive, Dropbox or any [rclone](https://rclone.org) remote) with every course's files, `Course / Folder / file`, plus `DEADLINES.md`. Each run only downloads what is new.
- **No AI key? It still works.** Without a key you get the plan computed by code only (same ranking, shorter notes). With a key, the agent also reads your syllabi and writes the notes.

Prefer not to do it by hand? Skip to [Let Claude Code do it](#let-claude-code-do-it).

## 1. Make your private copy

1. On this repository's GitHub page, click **Use this template → Create a new repository**.
2. Owner: you. Name: `semester-chief` (anything works). Choose **Private**. Click **Create repository**.

Private matters: anyone who can change a repository's workflows can read its secrets. Don't fork it (a fork of a public repository is public) and don't add collaborators you don't fully trust.

## 2. Create a Canvas token

1. In Canvas: **Account → Settings → Approved integrations → + New access token**.
2. Purpose: `chief of staff`. Expires: one week to try it, or the end of the semester.
3. Copy the token (Canvas shows it once). It gives read access to everything your account can see, so treat it like a password.

## 3. An email account that sends

The email comes from an account you control and goes only to the one address in `EMAIL_TO`.

**Gmail (easiest):** turn on 2-Step Verification (Google Account → Security), then create an **App Password** (Google Account → Security → App passwords; name it `semester chief`). Use:

| Setting | Value |
|---|---|
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USER` | your Gmail address |
| `SMTP_PASSWORD` | the 16-character App Password (not your normal password) |
| `SMTP_FROM` | your Gmail address (optional: defaults to `SMTP_USER`) |

**Another provider:** use its SMTP server name, port 587 (STARTTLS) or 465 (SSL), and an app password if it offers one. Some school accounts block SMTP sign-in; a personal Gmail is the reliable choice.

## 4. An AI key (optional)

- **MIT Parley:** your Parley API key, as `PARLEY_API_KEY`.
- **Or** `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`.
- **Or nothing:** the plan computed by code only. You can add a key later.

Each run is capped at $0.25 (a typical run costs about $0.02). To pick a provider or model, add a repository **variable** (not a secret) `DIGEST_PROVIDER` (`parley`, `anthropic`, `openai`) or `DIGEST_MODEL`.

## 5. Add the secrets

In your private repository: **Settings → Secrets and variables → Actions → New repository secret**, one per line:

| Secret | Example | Needed |
|---|---|---|
| `CANVAS_URL` | `https://canvas.example.edu` | yes |
| `CANVAS_TOKEN` | from step 2 | yes |
| `EMAIL_TO` | `you@example.edu` (exactly one address) | yes |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | from step 3 | yes |
| `SMTP_FROM` | `you@example.com` | optional |
| `PARLEY_API_KEY` or `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` | from step 4 | optional |
| `RCLONE_CONFIG`, `RCLONE_REMOTE` | see the cloud folder section | optional |

Until `CANVAS_TOKEN` and `EMAIL_TO` are set, the workflow does nothing (it finishes green, with a note saying what is missing).

## 6. Choose your schedule

**Easy way:** on the website, open *Make it automatic*, describe your schedule in one sentence ("every Sunday at 6pm", "weekdays at 7:30am", "Mon and Thu at 9pm"), and copy the workflow file it gives you. In your repository open `.github/workflows/semester-chief.yml`, click the pencil, replace everything with the new file, and **Commit changes**.

**By hand:** in that file, remove the `#` in front of the two schedule lines and set the cron:

```yaml
  schedule:
    - cron: "0 23 * * 0"
```

The five fields are minute, hour, day of month, month, day of week (0 = Sunday). Or let the code write the file: in a clone of the repository, `python3 -m chief.schedule "every Sunday at 6pm" --tz America/New_York > .github/workflows/semester-chief.yml` (add `--drive` for the cloud folder job; plain Python, nothing to install). **GitHub reads cron in UTC**: 6 PM in New York is 23:00 UTC in winter and 22:00 UTC in summer. A cron set in winter arrives one hour later after the clocks change in March (the website tells you the date); make a new one then if the hour matters. GitHub can also start scheduled runs a few minutes late, more at busy times.

## 7. Run it once

**Actions** tab → **Semester chief** → **Run workflow**. After 2-3 minutes, check your inbox (and the spam folder the first time: mark it "not spam"). From now on it runs on your schedule.

## Optional: mirror your Canvas files to Google Drive

This uses [rclone](https://rclone.org/install/) on your laptop once, to let GitHub copy files into one folder of your Drive.

1. Install rclone, then run `rclone config`:
   - `n` (new remote), name: `gdrive`, storage: `drive`.
   - client_id and client_secret: leave empty.
   - scope: choose **`drive.file`** (rclone can only see the files it creates, not the rest of your Drive).
   - Leave the other questions at their defaults; say yes to "auto config": your browser opens and asks Google for permission.
   - (On a machine without a browser, run `rclone authorize "drive"` on a computer that has one and paste the result.)
2. Add two secrets:
   - `RCLONE_CONFIG`: the output of `rclone config show gdrive` (the `[gdrive]` line and everything under it). From a terminal with the [GitHub CLI](https://cli.github.com): `rclone config show gdrive | gh secret set RCLONE_CONFIG --repo YOU/semester-chief`.
   - `RCLONE_REMOTE`: `gdrive:Canvas` (remote name, colon, folder in your Drive). Without it, `gdrive:Canvas` is used.
3. If your workflow came from the website, turn on the cloud folder option there and paste the new file (the file shipped in the template already has the mirror job). Run the workflow once: a **Cloud folder mirror** job appears next to the email job.

Files bigger than 50 MB are skipped, and a run downloads at most 2 GB (the next run continues). The copy never deletes anything in the folder. If Canvas hides the Files page of a course, the files linked from its Modules are used instead, filed by module.

**OneDrive, Dropbox, Box, any other storage:** run `rclone config` again and choose that storage type instead (`onedrive`, `dropbox`, ...), name it (say `onedrive`), and set `RCLONE_CONFIG` to `rclone config show onedrive` and `RCLONE_REMOTE` to `onedrive:Canvas`. Nothing else changes.

## Let Claude Code do it

If you use [Claude Code](https://claude.com/claude-code) and have the [GitHub CLI](https://cli.github.com) installed, it can do steps 1, 5, 6 and 7 for you. On the website, describe your schedule and copy the **Claude Code prompt**: it contains your workflow file and these rules. Paste it into Claude Code in an empty folder.

What to expect: Claude creates the private repository, asks you for the non-secret settings (Canvas URL, email address, mail server), and gives you one `gh secret set NAME` command per secret to run **yourself, in a separate terminal window** (gh asks for the value without showing it). Never paste a token or password into the chat. Then Claude writes the workflow, pushes it, starts one run and tells you whether it worked.

No website handy? This short prompt works too:

> Set up Semester chief of staff for me from the template https://github.com/ferthomit/semester-chief-of-staff, following its docs/SETUP.md: create a PRIVATE copy with `gh repo create semester-chief --template ferthomit/semester-chief-of-staff --private --clone`, set the non-secret settings after asking me, and give me the `gh secret set` commands for the secrets so I type them myself in my own terminal (never ask me to paste a secret into this chat, and never read or print one). My schedule: every Sunday at 6pm, my time zone America/New_York. Write the workflow with `python3 -m chief.schedule "every Sunday at 6pm" --tz America/New_York > .github/workflows/semester-chief.yml` inside the clone (don't compute the UTC cron yourself), commit and push, run `gh workflow run semester-chief.yml`, and tell me whether it succeeded.

## Troubleshooting

Open **Actions → the run → the red step**. The logs show counts and status only, never your data.

| What you see | What to do |
|---|---|
| Green, with the note "Not set up yet" | `CANVAS_TOKEN` or `EMAIL_TO` is missing (check the spelling of the secret names). |
| `configuration: ... See docs/SETUP.md` (exit code 2) | The line names the missing or invalid setting. `EMAIL_TO` must be one address, no commas. |
| `Canvas rejected the token` | The token expired or was deleted: make a new one (step 2) and update `CANVAS_TOKEN`. |
| `Canvas URL not accepted` / `Could not reach` | `CANVAS_URL` must be your school's Canvas address, like `https://canvas.example.edu`. |
| `email: ... SMTPAuthenticationError` | Gmail needs an App Password (with 2-Step Verification on), not your normal password. |
| No email, run green | Look in spam; check `EMAIL_TO`. |
| The scheduled run did not start | The workflow file must be on the default branch (`main`), with the schedule lines uncommented. Times are UTC, and GitHub can be late at busy times. GitHub turns schedules off after 60 days without activity only in public repositories; yours is private. |
| `The AI step did not finish` in the email | The AI provider was unreachable or hit the $0.25 cap; you still got the plan computed by code. Check the key. |
| Mirror: `didn't find section in config file` | `RCLONE_REMOTE` must start with the remote's name from `RCLONE_CONFIG` (`gdrive:...`). |
| Mirror: token or `invalid_grant` errors | The Drive permission was revoked or expired: run `rclone config reconnect gdrive:` on your laptop and update `RCLONE_CONFIG`. |

## Safety

- **Your secrets live only in your private repository** (GitHub encrypts them and hides them in logs). Our website stores nothing.
- **The logs never contain your data:** only counts (courses, items, files) and status. No titles, course names, file names, addresses or tokens.
- **Read-only:** the code only reads Canvas (GET requests); the token is sent only to your Canvas address; the email goes only to `EMAIL_TO`.
- **The cloud copy never deletes** anything in the folder (`rclone copy`, never `rclone sync`), and with the `drive.file` scope rclone cannot see the rest of your Drive.
- **When you are done:** delete the Canvas token (Canvas → Settings → Approved integrations), delete the Gmail App Password, and disable the workflow (Actions → Semester chief → ⋯ → Disable workflow) or delete the repository.
