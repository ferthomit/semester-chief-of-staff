"""Mirror your Canvas course files into a folder; rclone then copies it to Google Drive
(or OneDrive, Dropbox, any rclone remote). Runs in your own private repo's workflow:

    python -m chief.sync --out mirror [--max-file-mb 50] [--max-total-mb 2000]
                         [--skip-list remote_listing.json]

Layout: mirror/<Course name>/<folder path>/<file>, plus mirror/DEADLINES.md (the plan
computed by code, and every dated item). Students often may not list a course's Files
(HTTP 403): the File items of the course's modules are used then, filed under the
module's name.

- --skip-list: the output of `rclone lsjson -R --files-only <remote>`. A file whose
  relative path and size are already there is not downloaded again.
- Names come from Canvas (untrusted): each path part is sanitized (no "..", no slashes,
  no control or reserved characters) and the final path is checked to stay inside --out.
- Size caps per file and per run. Same token rules as the app's Canvas client (it is
  reused): the token goes only to the Canvas host; file-storage hops never get it.
- Logs show counts only: never file names, course names, contents or tokens.
Exit codes: 0 ok, 2 configuration missing, 1 failure (e.g. the token was refused).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Optional

from chief.sources.base import SourceError

EXIT_OK, EXIT_FAIL, EXIT_CONFIG = 0, 1, 2
MB = 1024 * 1024
MAX_PART = 120                   # characters per path part
MAX_LISTING_BYTES = 64 * MB      # rclone listing we are willing to read
SYNC_MAX_REQUESTS = 10_000       # Canvas request budget for one sync run
SYNC_MAX_PAGES = 50              # pages per listing (100 rows each)
DEADLINES_FILE = "DEADLINES.md"

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def log(msg: str) -> None:
    print(f"sync: {msg}", flush=True)


# --------------------------------------------------------------------------- names

def safe_name(raw: object, fallback: str = "untitled") -> str:
    """One safe path part: no separators, control/bidi characters, Windows-reserved
    characters or names, leading/trailing dots or spaces; at most MAX_PART characters
    (the extension is kept when shortening)."""
    s = unicodedata.normalize("NFC", str(raw if raw is not None else ""))
    s = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in s)
    s = _BAD_CHARS.sub("_", s)
    s = " ".join(s.split()).strip(" .")
    if not s:
        return fallback
    stem, dot, ext = s.rpartition(".")
    if (stem if dot else s).lower() in _RESERVED:
        s = "_" + s
    if len(s) > MAX_PART:
        stem, dot, ext = s.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            s = stem[:MAX_PART - len(ext) - 1].rstrip(" .") + "." + ext
        else:
            s = s[:MAX_PART].rstrip(" .")
    return s or fallback


def _with_id(name: str, ident: object) -> str:
    """'notes.pdf' -> 'notes (123).pdf' (to tell apart two files with the same name)."""
    stem, dot, ext = name.rpartition(".")
    tag = safe_name(f"({ident})", "(2)")
    return f"{stem} {tag}.{ext}" if dot and stem else f"{name} {tag}"


def _norm_rel(path: str) -> str:
    return unicodedata.normalize("NFC", str(path)).strip("/")


def _inside(base: Path, rel_parts: list[str]) -> Optional[Path]:
    """base/<parts>, or None if it would resolve outside `base`."""
    if any(p in ("", ".", "..") or "/" in p or "\\" in p for p in rel_parts):
        return None
    target = base.joinpath(*rel_parts)
    try:
        target.resolve().relative_to(base.resolve())
    except (ValueError, OSError):
        return None
    return target


# --------------------------------------------------------------------------- listing

def load_remote_listing(path: Optional[str]) -> dict[str, Optional[int]]:
    """{relative path: size or None} from `rclone lsjson -R --files-only` output.
    A missing, huge or malformed listing counts as empty (everything is downloaded)."""
    if not path:
        return {}
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size > MAX_LISTING_BYTES:
            return {}
        data = json.loads(p.read_text(encoding="utf-8", errors="replace") or "[]")
    except (OSError, ValueError, RecursionError):
        return {}
    out: dict[str, Optional[int]] = {}
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict) or row.get("IsDir") or not isinstance(row.get("Path"), str):
            continue
        size = row.get("Size")
        out[_norm_rel(row["Path"])] = size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None
    return out


def _folder_map(src, cid: int) -> dict[int, list[str]]:
    """{folder id: sanitized path parts below the course's root folder}; {} if hidden."""
    from chief.sources.canvas_live import _as_int
    rows = src._api_list(f"/courses/{cid}/folders", [("per_page", "100")],
                         what=f"the folders of course {cid}", missing_ok=True)
    out: dict[int, list[str]] = {}
    for f in rows:
        fid = _as_int(f.get("id"))
        if fid is None:
            continue
        parts = str(f.get("full_name") or "").split("/")[1:]       # drop the root ("course files")
        out[fid] = [safe_name(p, "folder") for p in parts if p.strip(" .")]
    return out


def _module_files(src, cid: int) -> Iterator[tuple[list[str], dict[str, Any]]]:
    """(folder parts, file object) for each File item of the course's modules."""
    from chief.sources.canvas_live import _as_int
    modules = src._api_list(f"/courses/{cid}/modules", [("include[]", "items"), ("per_page", "100")],
                            what=f"the modules of course {cid}", missing_ok=True)
    seen: set[int] = set()
    for m in modules:
        items = m.get("items")
        mid = _as_int(m.get("id"))
        if not isinstance(items, list):
            if mid is None:
                continue
            # Canvas leaves "items" out of big modules: fetch them separately.
            items = src._api_list(f"/courses/{cid}/modules/{mid}/items", [("per_page", "100")],
                                  what=f"the module items of course {cid}", missing_ok=True)
        folder = [safe_name(m.get("name"), f"Module {mid or ''}".strip())]
        for it in items:
            if not isinstance(it, dict) or it.get("type") != "File":
                continue
            fid = _as_int(it.get("content_id"))
            if fid is None or fid <= 0 or fid in seen:
                continue
            seen.add(fid)
            info = src._api_object(f"/courses/{cid}/files/{fid}", None,
                                   what=f"a file of course {cid}", missing_ok=True)
            if info:
                yield folder, info


def course_files(src, cid: int) -> tuple[list[tuple[list[str], dict[str, Any]]], bool]:
    """([(folder parts, file object)], used_modules)."""
    from chief.sources.canvas_live import _as_int
    files = src.files(cid)
    if files is None:
        return list(_module_files(src, cid)), True
    folders = _folder_map(src, cid) if files else {}
    return [(folders.get(_as_int(f.get("folder_id")) or -1, []), f) for f in files], False


# --------------------------------------------------------------------------- deadlines

def deadlines_markdown(plan, ws) -> str:
    """DEADLINES.md: the code-only plan, then every dated item (open first)."""
    from chief import render
    from chief.dates import fmt_local
    from chief.guard import defang
    from chief.normalize import is_duplicate

    def cell(s: object) -> str:
        return render._mdesc(defang(str(s if s is not None else "")))

    def row(it) -> str:
        due = fmt_local(it.due_utc, ws.tzname, it.time_known)
        title = cell(it.title)
        if render._safe_url(it.url):
            title = f"[{title}]({it.url.replace('(', '%28').replace(')', '%29')})"
        pts = f"{it.points:g}" if it.points is not None else ""
        return f"| {due} | {cell(it.course_name)} | {title} | {cell(it.kind)} | {pts} | {cell(it.status)} |"

    head = ["| Due | Course | Item | Kind | Points | Status |", "|---|---|---|---|---|---|"]
    dated = sorted((it for it in ws.items.values() if it.due_utc is not None and not is_duplicate(it)),
                   key=lambda i: (i.due_utc, i.course_name, i.title))
    soon = [it for it in dated if not it.done and (it.due_utc >= ws.now - timedelta(days=1) or it.status == "missing")]
    soon_ids = {id(it) for it in soon}
    rest = [it for it in dated if id(it) not in soon_ids]
    lines = ["# Deadlines", "",
             f"Updated {fmt_local(ws.now, ws.tzname)} ({ws.tzname}) from Canvas by Semester chief of staff, "
             "code only (no AI). This file is rewritten on every run.", "",
             render.plan_markdown(plan).replace("# Plan for", "## Plan for", 1).rstrip(), "",
             f"## Open and upcoming ({len(soon)})", ""]
    lines += head + [row(it) for it in soon] if soon else ["Nothing open with a date."]
    if rest:
        lines += ["", f"## Done or past ({len(rest)})", ""] + head + [row(it) for it in rest]
    return "\n".join(lines) + "\n"


def write_deadlines(src, out_dir: Path, now: Optional[datetime] = None) -> int:
    """Write out_dir/DEADLINES.md; returns the number of dated items."""
    from chief.agent import scorer_only_plan
    from chief.dates import DEFAULT_TZ, get_tz, utcnow
    from chief.tools import Workspace
    prof = src.profile()
    prof = prof if isinstance(prof, dict) else {}
    ws = Workspace(source=src, now=now or utcnow(), tzname=get_tz(str(prof.get("time_zone") or DEFAULT_TZ)).key)
    plan = scorer_only_plan(ws)
    (out_dir / DEADLINES_FILE).write_text(deadlines_markdown(plan, ws), encoding="utf-8")
    return sum(1 for it in ws.items.values() if it.due_utc is not None)


# --------------------------------------------------------------------------- sync

@dataclass
class SyncStats:
    courses: int = 0
    courses_via_modules: int = 0
    listed: int = 0
    downloaded: int = 0
    bytes: int = 0
    skipped_remote: int = 0
    skipped_local: int = 0
    skipped_too_big: int = 0
    skipped_total_cap: int = 0
    skipped_locked: int = 0
    skipped_bad_name: int = 0
    failed: int = 0
    deadline_items: int = 0
    errors: list[str] = field(default_factory=list)

    def line(self) -> str:
        return (f"courses={self.courses} (via modules: {self.courses_via_modules}) files_listed={self.listed} "
                f"downloaded={self.downloaded} ({self.bytes / MB:.1f} MB) already_in_cloud={self.skipped_remote} "
                f"already_local={self.skipped_local} too_big={self.skipped_too_big} over_run_cap={self.skipped_total_cap} "
                f"locked={self.skipped_locked} bad_name={self.skipped_bad_name} failed={self.failed} "
                f"deadline_items={self.deadline_items}")


def _download(src, url: str, dest: Path, cap: int) -> Optional[int]:
    """Stream into dest.part, then rename. Returns the size, or None (nothing left)."""
    tmp = dest.with_name(dest.name + ".part")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "wb") as f:
            ok = src.download_file(url, f, max_bytes=cap, max_seconds=30 + cap / (2 * MB))
        if not ok:
            tmp.unlink(missing_ok=True)
            return None
        os.replace(tmp, dest)
        return dest.stat().st_size
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def run_sync(src, out_dir: Path | str, *, max_file_bytes: int = 50 * MB, max_total_bytes: int = 2000 * MB,
             remote: Optional[dict[str, Optional[int]]] = None, now: Optional[datetime] = None,
             deadlines: bool = True) -> SyncStats:
    """Mirror every course's files into out_dir (and write DEADLINES.md). A SourceError
    that is not about one course (e.g. the token was refused) is raised."""
    from chief.sources.canvas_live import RequestLimitReached
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    remote = remote or {}
    stats = SyncStats()
    if deadlines:
        try:
            stats.deadline_items = write_deadlines(src, out, now)
        except SourceError:
            raise                                  # e.g. the token was refused: nothing else will work
        except Exception as e:                     # a bug in the summary must not stop the mirror
            stats.errors.append(f"deadlines ({type(e).__name__})")
    try:
        _sync_courses(src, out, stats, max_file_bytes=max_file_bytes, max_total_bytes=max_total_bytes,
                      remote=remote)
    except RequestLimitReached:
        stats.errors.append("Canvas request limit reached: the next run continues where this one stopped")
    return stats


def _sync_courses(src, out: Path, stats: SyncStats, *, max_file_bytes: int, max_total_bytes: int,
                  remote: dict[str, Optional[int]]) -> None:
    from chief.sources.canvas_live import RequestLimitReached, _as_int
    claimed: set[str] = {DEADLINES_FILE.lower()}
    used_course_dirs: set[str] = set()
    for course in src.courses():
        cid = _as_int(course.get("id"))
        if cid is None:
            continue
        stats.courses += 1
        cdir = safe_name(course.get("name"), f"Course {cid}")
        if cdir.lower() in used_course_dirs or cdir == DEADLINES_FILE:
            cdir = _with_id(cdir, cid)
        used_course_dirs.add(cdir.lower())
        try:
            entries, via_modules = course_files(src, cid)
        except RequestLimitReached:
            raise
        except SourceError as e:
            stats.errors.append(f"course listing ({type(e).__name__})")
            continue
        stats.courses_via_modules += int(via_modules)
        for folder, info in entries:
            stats.listed += 1
            fid = _as_int(info.get("id"))
            name = safe_name(info.get("display_name") or info.get("filename"), f"file-{fid or 'x'}")
            parts = [cdir, *folder, name]
            rel = "/".join(parts)
            if rel.lower() in claimed:                     # two files with one name in one folder
                parts[-1] = _with_id(name, fid if fid is not None else stats.listed)
                rel = "/".join(parts)
            claimed.add(rel.lower())
            dest = _inside(out, parts)
            if dest is None:
                stats.skipped_bad_name += 1
                continue
            url = info.get("url")
            if info.get("locked_for_user") or info.get("hidden_for_user") or not isinstance(url, str) or not url:
                stats.skipped_locked += 1
                continue
            size = _as_int(info.get("size"))
            key = _norm_rel(rel)
            if key in remote and (size is None or remote[key] is None or remote[key] == size):
                stats.skipped_remote += 1
                continue
            if dest.is_file() and size is not None and dest.stat().st_size == size:
                stats.skipped_local += 1
                continue
            if size is not None and size > max_file_bytes:
                stats.skipped_too_big += 1
                continue
            room = max_total_bytes - stats.bytes
            if (size is not None and size > room) or room <= 0:
                stats.skipped_total_cap += 1
                continue
            try:
                got = _download(src, url, dest, min(max_file_bytes, room))
            except RequestLimitReached:
                raise
            except SourceError:
                got = None
            if got is None:
                stats.failed += 1
                continue
            stats.downloaded += 1
            stats.bytes += got


# --------------------------------------------------------------------------- CLI

def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m chief.sync", description="Mirror your Canvas files into a folder.")
    ap.add_argument("--out", default="mirror", help="output folder (default: ./mirror)")
    ap.add_argument("--max-file-mb", type=float, default=50.0, help="skip files bigger than this (default 50)")
    ap.add_argument("--max-total-mb", type=float, default=2000.0, help="stop downloading after this much (default 2000)")
    ap.add_argument("--skip-list", default=None, help="rclone lsjson output: files already in the cloud folder")
    ap.add_argument("--no-deadlines", action="store_true", help="do not write DEADLINES.md")
    args = ap.parse_args(argv)

    from chief.digest import ConfigError, canvas_from_env, clean_env
    clean_env()
    try:
        src = canvas_from_env(max_requests=SYNC_MAX_REQUESTS, max_pages=SYNC_MAX_PAGES)
    except ConfigError as e:
        log(f"configuration: {e} See docs/SETUP.md.")
        return EXIT_CONFIG
    except SourceError as e:
        log(f"configuration: {e}")
        return EXIT_CONFIG
    remote = load_remote_listing(args.skip_list)
    if args.skip_list:
        log(f"cloud folder already has {len(remote)} files")
    try:
        stats = run_sync(src, args.out, max_file_bytes=int(max(0.0, args.max_file_mb) * MB),
                         max_total_bytes=int(max(0.0, args.max_total_mb) * MB), remote=remote,
                         deadlines=not args.no_deadlines)
    except SourceError as e:
        log(f"Canvas: {e}")
        return EXIT_FAIL
    except Exception as e:  # no traceback: it could carry file or course names into the logs
        log(f"failed ({type(e).__name__}).")
        return EXIT_FAIL
    finally:
        src.close()
    log(stats.line())
    for err in stats.errors:                       # fixed texts and error class names only
        log(f"note: {err}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
