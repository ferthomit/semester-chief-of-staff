"""Shared test setup.

The public deploy is lean by default (PUBLIC_LEAN unset = on). Most app tests exercise the
full app (the hidden surfaces are kept, not deleted), so they run with PUBLIC_LEAN=0;
tests/test_lean.py switches it back on. The AI plan cache is per process: cleared per test.
The stored recording of the default student is off here (so a click on AI plan is a live run,
as these tests expect); tests/test_lean.py turns it back on.
"""
from __future__ import annotations

import pytest

from chief import replay


@pytest.fixture(autouse=True)
def full_app_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_LEAN", "0")
    monkeypatch.setenv("CHIEF_RECORDING", str(tmp_path / "no-recording.json"))
    replay.CACHE.clear()
    yield
    replay.CACHE.clear()
