"""A push reaches the live server as new files under a running process: app.py must re-import
chief/ when its files change (otherwise new app.py + old chief/ = ImportError, as on Nov 28)."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def test_changed_chief_files_are_reimported(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    shutil.copytree(ROOT, app_dir, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "tests"))
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.syspath_prepend(str(app_dir))
    saved = {m: sys.modules[m] for m in list(sys.modules) if m == "chief" or m.startswith("chief.")}
    state = sys.modules.get("_semester_chief_state")
    saved_stamp = getattr(state, "stamp", None)
    for m in saved:
        sys.modules.pop(m)
    try:
        at = AppTest.from_file(str(app_dir / "app.py"), default_timeout=60)
        at.run()
        assert not at.exception, [e.value for e in at.exception]
        # "A push": a new name in chief/synth.py and an app.py that imports it.
        synth = app_dir / "chief" / "synth.py"
        synth.write_text(synth.read_text() + "\nNEW_AFTER_PUSH = 42\n")
        st_ = os.stat(synth)
        os.utime(synth, ns=(st_.st_atime_ns, st_.st_mtime_ns + 10_000_000))
        app = app_dir / "app.py"
        src = app.read_text()
        anchor = "from chief.synth import DEFAULT_ANCHOR, DEFAULT_SEED, demo_now  # noqa: E402\n"
        assert anchor in src
        app.write_text(src.replace(anchor, anchor + "from chief.synth import NEW_AFTER_PUSH  # noqa: E402\n", 1))
        at2 = AppTest.from_file(str(app), default_timeout=60)
        at2.run()
        assert not at2.exception, [e.value for e in at2.exception]
    finally:
        for m in [m for m in list(sys.modules) if m == "chief" or m.startswith("chief.")]:
            sys.modules.pop(m)
        sys.modules.update(saved)
        state = sys.modules.get("_semester_chief_state")
        if state is not None:                 # the real app's fingerprint, or later tests would re-import chief/
            state.stamp = saved_stamp
