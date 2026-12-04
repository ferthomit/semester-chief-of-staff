"""Shared test setup.

The public deploy is lean by default (PUBLIC_LEAN unset = on). Most app tests exercise the
full app (the hidden surfaces are kept, not deleted), so they run with PUBLIC_LEAN=0;
tests/test_lean.py switches it back on. The AI plan cache is per process: cleared per test.
The stored recording of the default student is off here (so a click on AI plan is a live run,
as these tests expect); tests/test_lean.py turns it back on. Local Streamlit secrets are never
read (see below).
"""
from __future__ import annotations

import os

import pytest
from streamlit import config

from chief import replay

# Tests never read a developer's own Streamlit secrets (.streamlit/secrets.toml, made by
# ./run_local.sh, or ~/.streamlit/secrets.toml): a local REMEMBER_SECRET changed the key the
# remember tests seal with, and a local API key could turn a "no key" test into a paid call.
# Each test sets the secrets it needs itself, in the environment.
NO_SECRETS_FILE = os.path.join(os.path.dirname(__file__), "no-secrets-in-tests.toml")   # never created
config.set_option("secrets.files", [NO_SECRETS_FILE])


@pytest.fixture(autouse=True)
def full_app_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_LEAN", "0")
    # The calendar-link box is hidden on the public app since Dec 3 (PUBLIC_CALENDAR_LINK off by
    # default); the tests of that feature keep it on. test_lean checks the default hides it.
    monkeypatch.setenv("PUBLIC_CALENDAR_LINK", "1")
    monkeypatch.setenv("CHIEF_RECORDING", str(tmp_path / "no-recording.json"))
    # Since Dec 3 the public app runs the AI on the student's own Parley key only; the older tests
    # drive the AI with SHARED_LLM_API_KEY, so they allow it. tests/test_parley.py turns it off.
    monkeypatch.setenv("ALLOW_SHARED_AI", "1")
    replay.CACHE.clear()
    yield
    replay.CACHE.clear()
