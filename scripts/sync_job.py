"""The scheduled sync (launchd on macOS, Task Scheduler on Windows, cron on Linux).

    <venv python> <repo>/scripts/sync_job.py --canvas-url https://canvas.mit.edu --out "<folder>"

Same arguments as `python -m chief.sync`. Unlike that command it works from any working
directory (schedulers start jobs elsewhere) and with pythonw.exe (no console window), and
appends its output, with a timestamp, to a log file outside the synced folder:
macOS ~/Library/Logs/semester-chief-of-staff.log, Windows %LOCALAPPDATA%\\semester-chief-
of-staff.log, Linux ~/.cache/semester-chief-of-staff.log (or --log PATH). The log keeps
only counts and fixed messages (never names, contents or the token) and is cut back when
it passes 1 MB. See docs/YOUR_CLAUDE.md.
"""
from __future__ import annotations

import contextlib
import io
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_MAX_BYTES = 1024 * 1024
LOG_NAME = "semester-chief-of-staff.log"


def default_log() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / LOG_NAME
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / LOG_NAME
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / LOG_NAME


def _split_log_arg(argv: list[str]) -> tuple[list[str], Path]:
    rest, log = [], default_log()
    i = 0
    while i < len(argv):
        if argv[i] == "--log" and i + 1 < len(argv):
            log, i = Path(argv[i + 1]).expanduser(), i + 2
            continue
        rest.append(argv[i])
        i += 1
    return rest, log


def _append(log: Path, text: str) -> None:
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size > LOG_MAX_BYTES:
            tail = log.read_bytes()[-LOG_MAX_BYTES // 2:]
            log.write_bytes(tail)
        with open(log, "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass  # a log we cannot write must never stop the sync


def main(argv: list[str] | None = None) -> int:
    args, log = _split_log_arg(list(sys.argv[1:] if argv is None else argv))
    if "--save-token" in args:
        print("Run --save-token with `python -m chief.sync` in a terminal: it needs your keyboard.")
        return 2
    sys.path.insert(0, str(ROOT))
    from chief import sync

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            code = sync.main(args)
        except SystemExit as e:  # argparse errors
            code = e.code if isinstance(e.code, int) else 2
        except Exception as e:  # never a traceback: it could carry names into the log
            print(f"sync: failed ({type(e).__name__}).")
            code = 1
    stamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    out = buf.getvalue().strip() or "sync: (no output)"
    _append(log, "".join(f"{stamp} {line}\n" for line in out.splitlines()) + f"{stamp} exit {code}\n")
    if sys.stdout is not None:   # pythonw.exe has no console
        try:
            print(out)
        except Exception:
            pass
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
