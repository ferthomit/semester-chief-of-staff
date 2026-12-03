"""Dec 1 red team of the laptop sync (python -m chief.sync / scripts/sync_job.py into a
Google Drive folder): one regression test per finding (S1-S7). Offline: Canvas is the
FakeCanvas of tests/test_automation.py (canvas.example.edu); the keyring is faked."""
from __future__ import annotations

import os
import sys
import time

import httpx
import pytest

from chief import digest, sync
from chief.sources import canvas_live
from tests import test_automation as ta

HOST = ta.HOST
C1 = ta.C1                                    # "FIN 101_ Corporate Finance"
DRIVE = "GoogleDrive-student@example.com/My Drive/MIT/Fall 2026"   # a path with spaces, like the guide's


@pytest.fixture
def clean_env(monkeypatch):
    for k in digest.ENV_KEYS:
        monkeypatch.setenv(k, "")
        monkeypatch.delenv(k)
    monkeypatch.setitem(sys.modules, "keyring", ta.FakeKeyring())   # never the real Keychain
    return monkeypatch


def _run(out, canvas=None, **kw):
    kw.setdefault("now", ta.SYNC_NOW)
    return sync.run_sync(ta.make_source(canvas or ta.FakeCanvas()), out, **kw)


class StampedCanvas(ta.FakeCanvas):
    """FakeCanvas whose files carry Canvas's own version metadata (modified_at / updated_at)."""

    def __init__(self, stamps=None, **kw):
        super().__init__(**kw)
        self.stamps = stamps or {}

    def file(self, fid, name, folder=None):
        row = super().file(fid, name, folder)
        row["updated_at"] = row["modified_at"] = self.stamps.get(fid, "2026-11-01T12:00:00Z")
        return row


# --------------------------------------------------------------------------- S1

def test_s1_first_sync_keeps_the_students_own_deadlines_and_syllabus(tmp_path):
    out = tmp_path / DRIVE
    course = out / C1
    course.mkdir(parents=True)
    mine = {out / "DEADLINES.md": "# My deadlines\n\n- PS3 due Friday (from my planner)\n",
            course / "Syllabus.md": "# My syllabus notes\n\nMidterm: ask the TA.\n",
            course / "Assignments.md": "my own list\n",
            course / "Announcements.md": "Updated by me, not from Canvas\n"}
    for p, text in mine.items():
        p.write_text(text, encoding="utf-8")

    stats = _run(out, ta.NotesCanvas())
    for p, text in mine.items():                                    # untouched, byte for byte
        assert p.read_text(encoding="utf-8") == text
    gen = out / "DEADLINES (Semester chief of staff).md"
    syl = course / "Syllabus (Semester chief of staff).md"
    assert "from Canvas by Semester chief of staff" in gen.read_text() and "Problem Set 1" in gen.read_text()
    assert syl.read_text().startswith("# Syllabus: FIN 101") and "Midterm exam on December 9" in syl.read_text()
    assert (course / "Assignments (Semester chief of staff).md").is_file()
    assert (course / "Announcements (Semester chief of staff).md").is_file()
    assert stats.kept_yours == 4 and any("kept 4 file(s) of yours" in e for e in stats.errors)

    # Later runs: the same two names, the student's files still untouched, the copies refreshed.
    syl.write_text(syl.read_text().replace("Midterm exam", "OLD"), encoding="utf-8")
    _run(out, ta.NotesCanvas())
    for p, text in mine.items():
        assert p.read_text(encoding="utf-8") == text
    assert "OLD" not in syl.read_text()
    assert not list(out.rglob("*(Semester chief of staff) (Semester chief of staff)*"))

    # A file the tool wrote itself is rewritten in place (no copy); the student deleting
    # their own file gives the name back to the tool, and the old copy is kept fresh.
    other = out / sync.safe_name("../../Secret course") / "Syllabus.md"
    assert other.read_text().startswith("# Syllabus:")
    (out / "DEADLINES.md").unlink()
    _run(out, ta.NotesCanvas())
    assert "by Semester chief of staff" in (out / "DEADLINES.md").read_text()
    assert not (other.parent / "Syllabus (Semester chief of staff).md").exists()


# --------------------------------------------------------------------------- S2

def test_s2_tilde_out_path_goes_to_the_home_folder_not_a_literal_tilde(clean_env, tmp_path):
    home, cwd = tmp_path / "home", tmp_path / "repo"
    cwd.mkdir()
    clean_env.setenv("HOME", str(home))
    clean_env.chdir(cwd)                                             # launchd starts jobs elsewhere
    clean_env.setattr(digest, "canvas_from_env", lambda **kw: ta.make_source(ta.FakeCanvas()))
    listing = home / "remote.json"
    listing.parent.mkdir(parents=True)
    listing.write_text('[{"Path": "%s/Lectures/week1.pdf", "Size": 5}]' % C1)
    assert sync.main(["--out", f"~/Library/CloudStorage/{DRIVE}", "--skip-list", "~/remote.json", "--no-notes"]) == 0
    out = home / "Library" / "CloudStorage" / DRIVE
    assert (out / "DEADLINES.md").is_file() and (out / C1 / "notes.txt").read_bytes() == b"no"
    assert not (out / C1 / "Lectures" / "week1.pdf").exists()        # ~ in --skip-list read too
    assert not (cwd / "~").exists() and not any(p.name == "~" for p in tmp_path.rglob("~"))
    # The same through run_sync directly (scripts call it with a str), and "~nobody/...": no home
    # folder to expand to, so it fails as "cannot write", never as a literal "~nobody" folder here.
    assert sync.run_sync(ta.make_source(ta.FakeCanvas()), f"~/second/{DRIVE}", now=ta.SYNC_NOW, notes=False).downloaded
    assert (home / "second" / DRIVE / "DEADLINES.md").is_file()
    with pytest.raises(sync.OutputNotWritable):
        sync.run_sync(ta.make_source(ta.FakeCanvas()), "~no-such-user-dec1/Fall 2026", now=ta.SYNC_NOW)
    assert sync.load_remote_listing("~no-such-user-dec1/remote.json") == {}
    assert list(cwd.iterdir()) == []


# --------------------------------------------------------------------------- S3

def test_s3_annotated_file_gets_no_fake_canvas_update_copy(tmp_path):
    out = tmp_path / DRIVE
    _run(out, StampedCanvas(), deadlines=False, notes=False)
    week1 = out / C1 / "Lectures" / "week1.pdf"
    update = week1.with_name(sync._with_id(week1.name, "Canvas update"))
    week1.write_bytes(b"week1 + my highlights")                     # the student annotates it

    again = StampedCanvas()
    stats = _run(out, again, deadlines=False, notes=False)
    assert week1.read_bytes() == b"week1 + my highlights"
    assert not update.exists() and not again.got("/files/11/download") and stats.downloaded == 0

    # Canvas's own metadata changes (same size): the newer version is saved next to it, once.
    newer = StampedCanvas(stamps={11: "2026-11-29T09:00:00Z"}, bodies={11: b"WEEK1"})
    _run(out, newer, deadlines=False, notes=False)
    assert week1.read_bytes() == b"week1 + my highlights" and update.read_bytes() == b"WEEK1"
    later = StampedCanvas(stamps={11: "2026-11-29T09:00:00Z"}, bodies={11: b"WEEK1"})
    _run(out, later, deadlines=False, notes=False)
    assert not later.got("/files/11/download")
    update.unlink()                                                  # the student merged and deleted it
    _run(out, StampedCanvas(stamps={11: "2026-11-29T09:00:00Z"}, bodies={11: b"WEEK1"}), deadlines=False, notes=False)
    assert not update.exists()

    # An update copy the student annotated is never replaced by an even newer one.
    _run(out, StampedCanvas(stamps={11: "2026-11-30T09:00:00Z"}, bodies={11: b"v3"}), deadlines=False, notes=False)
    assert update.read_bytes() == b"v3"
    update.write_bytes(b"v3 + notes")
    _run(out, StampedCanvas(stamps={11: "2026-12-01T09:00:00Z"}, bodies={11: b"v4"}), deadlines=False, notes=False)
    assert update.read_bytes() == b"v3 + notes" and week1.read_bytes() == b"week1 + my highlights"

    # A file already there with no record (first run with this version): the baseline, no copy.
    fresh = tmp_path / "fresh"
    (fresh / C1).mkdir(parents=True)
    (fresh / C1 / "notes.txt").write_bytes(b"the student's own notes.txt")
    first = StampedCanvas()
    _run(fresh, first, deadlines=False, notes=False)
    assert (fresh / C1 / "notes.txt").read_bytes() == b"the student's own notes.txt"
    assert not first.got("/files/14/download") and not list(fresh.rglob("*Canvas update*"))
    manifest = sync.load_manifest(fresh)
    assert manifest[f"{C1}/notes.txt"]["id"] == 14 and (fresh / sync.STATE_DIR / sync.MANIFEST_FILE).is_file()


# --------------------------------------------------------------------------- S4

def test_s4_no_saved_token_points_to_save_token_not_setup_md(clean_env, tmp_path, capsys):
    out = str(tmp_path / DRIVE)
    assert sync.main(["--canvas-url", f"https://{HOST}", "--out", out]) == 2
    text = capsys.readouterr().out
    assert text.strip() == f"sync: no Canvas token saved for {HOST}: run --save-token (docs/YOUR_CLAUDE.md step 4)."
    assert not (tmp_path / DRIVE).exists()
    # A bad address on the laptop: no token lookup, the "not accepted" wording, never echoed.
    assert sync.main(["--canvas-url", "https://4242~pasted-token", "--out", out]) == 2
    text = capsys.readouterr().out
    assert "Canvas URL not accepted" in text and "pasted-token" not in text
    # The GitHub Actions flow (secrets in the environment, no --canvas-url) keeps its wording,
    # without the "--demo" this command does not have.
    clean_env.setenv("CANVAS_URL", f"https://{HOST}")
    assert sync.main(["--out", out]) == 2
    text = capsys.readouterr().out
    assert "configuration: CANVAS_URL and CANVAS_TOKEN must both be set. See docs/SETUP.md." in text
    assert "--demo" not in text


# --------------------------------------------------------------------------- S5

_REAL_SOURCE = canvas_live.CanvasSource


def _fake_canvas_class(clean_env, handler):
    def make(url, token, **kw):
        kw.update(transport=httpx.MockTransport(handler), resolve_dns=False)
        src = _REAL_SOURCE(url, token, **kw)
        src.sleep = lambda s: None
        return src

    clean_env.setattr(canvas_live, "CanvasSource", make)


def test_s5_save_token_says_what_went_wrong(clean_env, tmp_path, capsys):
    prompts = []
    clean_env.setattr(sync.getpass, "getpass", lambda prompt="": prompts.append(prompt) or ta.TOKEN)
    kr = sys.modules["keyring"]

    def expired(req):
        return httpx.Response(401, headers={"WWW-Authenticate": 'Bearer realm="canvas-lms"'},
                              json={"errors": [{"message": "Invalid access token."}]})

    _fake_canvas_class(clean_env, expired)
    assert sync.main(["--canvas-url", f"https://{HOST}", "--save-token"]) == 1
    text = capsys.readouterr().out
    assert "Canvas rejected the token (expired, revoked, or for a different school?). Nothing saved." in text
    assert "refused it" not in text

    def offline(req):
        raise httpx.ConnectError("no route to host")

    _fake_canvas_class(clean_env, offline)
    assert sync.main(["--canvas-url", f"https://{HOST}", "--save-token"]) == 1
    text = capsys.readouterr().out
    assert f"could not reach Canvas at {HOST}" in text and "try again later" in text and "refused" not in text

    # A bad address is refused before the token is asked for (nothing typed in vain, never echoed).
    _fake_canvas_class(clean_env, expired)
    asked = len(prompts)
    for bad in (f"https://{HOST}:8443", f"http://{HOST}", "https://4242~pasted-token"):
        assert sync.main(["--canvas-url", bad, "--save-token"]) == 2
        text = capsys.readouterr().out
        assert text.startswith("sync: configuration: Canvas URL not accepted") and "refused" not in text
        assert "pasted-token" not in text
    assert len(prompts) == asked and kr.store == {} and ta.TOKEN not in text

    # The sync itself, offline (e.g. the laptop on a plane): the same "could not reach Canvas".
    clean_env.setenv("CANVAS_TOKEN", ta.TOKEN)
    clean_env.setattr(digest, "canvas_from_env",
                      lambda **kw: canvas_live.CanvasSource(f"https://{HOST}", ta.TOKEN, allowed_hosts=[HOST]))
    _fake_canvas_class(clean_env, offline)
    assert sync.main(["--canvas-url", f"https://{HOST}", "--out", str(tmp_path / DRIVE), "--no-notes"]) == 1
    assert f"sync: could not reach Canvas at {HOST}" in capsys.readouterr().out
    # ... the host not resolving (offline, or a typo) says the same, not "URL not accepted".
    clean_env.setattr(digest, "canvas_from_env", lambda **kw: canvas_live.CanvasSource(
        "https://canvas.invalid-host-dec1.test", ta.TOKEN, allowed_hosts=["canvas.invalid-host-dec1.test"]))
    clean_env.setattr(canvas_live, "CanvasSource", _REAL_SOURCE)
    clean_env.setattr(canvas_live.netguard.socket, "getaddrinfo",
                      lambda *a, **kw: (_ for _ in ()).throw(canvas_live.netguard.socket.gaierror("offline")))
    assert sync.main(["--canvas-url", "https://canvas.invalid-host-dec1.test", "--out", str(tmp_path / DRIVE)]) == 1
    text = capsys.readouterr().out
    assert "sync: could not reach Canvas at canvas.invalid-host-dec1.test" in text and "not accepted" not in text

    # ... and an expired token during the sync: the same words, and what to do next.
    clean_env.setattr(digest, "canvas_from_env",
                      lambda **kw: canvas_live.CanvasSource(f"https://{HOST}", ta.TOKEN, allowed_hosts=[HOST]))
    _fake_canvas_class(clean_env, expired)
    assert sync.main(["--canvas-url", f"https://{HOST}", "--out", str(tmp_path / DRIVE)]) == 1
    assert capsys.readouterr().out.strip() == (
        "sync: Canvas rejected the token (expired, revoked, or for a different school?). "
        "Make a new token, then run --save-token (docs/YOUR_CLAUDE.md step 4).")


# --------------------------------------------------------------------------- S6

@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="root can write to a read-only folder, so the failure cannot be produced")
def test_s6_unwritable_parent_says_cannot_write_to_the_output_folder(clean_env, tmp_path, capsys):
    clean_env.setattr(digest, "canvas_from_env", lambda **kw: ta.make_source(ta.FakeCanvas()))
    parent = tmp_path / "My Drive"
    parent.mkdir()
    os.chmod(parent, 0o500)
    try:
        assert sync.main(["--out", str(parent / "MIT" / "Fall 2026"), "--no-notes"]) == 1
    finally:
        os.chmod(parent, 0o700)
    text = capsys.readouterr().out
    assert "cannot write to the output folder (PermissionError)" in text and "failed (PermissionError)" not in text


# --------------------------------------------------------------------------- S7

def test_s7_deadlines_written_atomically_and_stale_parts_cleaned(tmp_path, monkeypatch):
    out = tmp_path / DRIVE
    _run(out)
    good = (out / "DEADLINES.md").read_text()

    real_write = sync.Path.write_text

    def crash_halfway(self, text, *a, **kw):                        # the laptop sleeps mid-write
        if self.name.startswith("DEADLINES.md"):
            real_write(self, text[: len(text) // 2], *a, **kw)
            raise OSError("interrupted")
        return real_write(self, text, *a, **kw)

    monkeypatch.setattr(sync.Path, "write_text", crash_halfway)
    stats = _run(out, notes=False)
    monkeypatch.undo()
    assert (out / "DEADLINES.md").read_text() == good               # never half a file
    assert "deadlines (OSError)" in stats.errors and not list(out.rglob("DEADLINES.md*part"))

    two_hours_ago = time.time() - 7200
    stale = [out / C1 / "Lectures" / f"week1.pdf{sync.PART_SUFFIX}", out / C1 / "Syllabus.md.part",
             out / f"DEADLINES.md{sync.PART_SUFFIX}"]
    keep = [out / C1 / f"fresh.pdf{sync.PART_SUFFIX}",              # a run in progress (recent)
            out / C1 / "video.mp4.part",                            # a browser's download: the student's
            out / C1 / "My files" / "Syllabus.md.part"]             # the student's own folder
    for p in stale + keep:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"half")
        if p.name != f"fresh.pdf{sync.PART_SUFFIX}":
            os.utime(p, (two_hours_ago, two_hours_ago))
    _run(out, notes=False)
    assert not any(p.exists() for p in stale)
    assert all(p.read_bytes() == b"half" for p in keep)


# --------------------------------------------------------------------------- S8

class OddPointsCanvas(ta.FakeCanvas):
    """Course 1's assignments with points_possible Canvas should never send: NaN, Infinity,
    a 400-digit integer (float() overflows), a string, a bool; plus two normal ones."""

    BODY = ('[{"id": 1, "name": "Huge", "due_at": null, "points_possible": ' + "9" * 400 + '},'
            ' {"id": 2, "name": "Not a number", "due_at": null, "points_possible": NaN},'
            ' {"id": 3, "name": "Endless", "due_at": null, "points_possible": Infinity},'
            ' {"id": 4, "name": "Minus endless", "due_at": null, "points_possible": -Infinity},'
            ' {"id": 7, "name": "Words", "due_at": null, "points_possible": "ten"},'
            ' {"id": 8, "name": "Yes", "due_at": null, "points_possible": true},'
            ' {"id": 5, "name": "Problem Set 1", "due_at": "%s", "points_possible": 10},'
            ' {"id": 6, "name": "Quiz", "due_at": null, "points_possible": 2.5}]' % ta.DUE_SOON)

    def __call__(self, req):
        if req.url.path == "/api/v1/courses/1/assignments":
            self.requests.append(req)
            return httpx.Response(200, content=self.BODY.encode(), headers={"Content-Type": "application/json"})
        return super().__call__(req)


def test_s8_odd_points_never_print_nan_or_stop_the_run(tmp_path):
    out = tmp_path / DRIVE
    stats = _run(out, OddPointsCanvas())                       # a 400-digit number used to stop the whole run
    asg = (out / C1 / "Assignments.md").read_text()
    for name in ("Huge", "Not a number", "Endless", "Minus endless", "Words", "Yes"):
        block = asg.split(f"## {name}\n", 1)[1].split("\n", 1)[0]
        assert block == "Due: no date", (name, block)          # no points shown, nothing else lost
    assert "10 pts" in asg.split("## Problem Set 1\n", 1)[1].split("\n", 1)[0]
    assert asg.split("## Quiz\n", 1)[1].startswith("Due: no date · 2.5 pts")
    for bad in ("nan pts", "inf pts", "999999999"):
        assert bad not in asg.lower()
    assert stats.notes_written == 6 and stats.downloaded == 6         # the rest of the run went on
    # (DEADLINES.md for the 400-digit row depends on chief/normalize.py reading points.)
    # DEADLINES.md rows: a NaN or Infinity never shows as "nan" / "inf" in the Points column.
    class NonFinite(OddPointsCanvas):
        BODY = OddPointsCanvas.BODY.replace("9" * 400, "10").replace('"due_at": null', '"due_at": "%s"' % ta.DUE_SOON)

    stats = _run(tmp_path / "second", NonFinite(), notes=False)
    rows = [r for r in (tmp_path / "second" / "DEADLINES.md").read_text().splitlines() if r.startswith("| ")]
    points = {r.split(" | ")[2].split("](")[0].strip("["): r.split(" | ")[4] for r in rows[1:] if " | " in r}
    assert points["Not a number"] == points["Endless"] == points["Minus endless"] == "", points
    assert points["Problem Set 1"] == "10" and points["Quiz"] == "2.5"
    assert [sync._points(v) for v in (10, 2.5, 0, None, True, float("nan"), float("inf"), 10**400, "x", [1])] == \
        ["10", "2.5", "0", "", "", "", "", "", "", ""]
