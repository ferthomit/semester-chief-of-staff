"""Dec 1 review of the own-Claude setup docs, the deploy pins and the server config.

A simulated fresh student's Claude followed docs/YOUR_CLAUDE.md; each test pins one fix
(finding ids D1-D13), so the guide cannot drift back to the step that failed.
"""
from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "docs" / "YOUR_CLAUDE.md").read_text(encoding="utf-8")
TEMPLATE = (ROOT / "docs" / "STUDENT_CLAUDE_TEMPLATE.md").read_text(encoding="utf-8")

# The sync's error wording (chief/sync.py) the guide tells Claude to look for.
ERROR_PHRASES = ["rejected the token", "no Canvas token saved", "Canvas URL not accepted",
                 "cannot write to the output folder", "could not reach Canvas"]


def test_d1_guide_stops_when_claude_is_not_on_the_students_computer():
    step1 = GUIDE.split("## 1.", 1)[1].split("## 2.", 1)[0]
    assert "Claude Code on the web" in step1 and "mobile app" in step1
    assert "stop" in step1 and "Claude desktop app" in step1


def test_d2_fresh_mac_developer_tools_and_old_python_go_to_uv():
    assert "xcode-select --install" in GUIDE and "**Install**" in GUIDE and "several minutes" in GUIDE
    assert "is 3.9: too old" in GUIDE and "go straight to uv" in GUIDE


def test_d3_uv_is_called_by_full_path_with_clear_and_updates_have_a_uv_form():
    assert "~/.local/bin/uv venv --clear --python 3.12 .venv" in GUIDE
    assert "~/.local/bin/uv pip install --python .venv -r requirements-local.txt" in GUIDE
    assert r"$env:USERPROFILE\.local\bin\uv.exe" in GUIDE
    assert "`uv venv --python" not in GUIDE                       # the old form failed on a leftover .venv
    assert "uv pip install --python .venv -r requirements-local.txt" in TEMPLATE   # updating, no pip


def test_d4_first_sync_survives_the_two_minute_tool_timeout():
    step5 = GUIDE.split("## 5.", 1)[1].split("## 6.", 1)[0]
    assert "10-minute timeout" in step5 and "background" in step5
    assert "run it again" in step5 and "before step 6" in step5


def test_d5_out_is_absolute_and_an_existing_folder_is_shown_first():
    step3 = GUIDE.split("## 3.", 1)[1].split("## 4.", 1)[0]
    assert "absolute path (no `~`" in step3
    assert "not empty, show the student" in step3 and "<name> (Semester chief of staff).md" in step3
    assert "<name> (Semester chief of staff).md" in TEMPLATE


def test_d6_guide_keys_on_the_syncs_current_error_wording():
    trouble = GUIDE.split("## When something is off", 1)[1]
    for phrase in ERROR_PHRASES:
        assert f"`{phrase}`" in trouble, phrase
    for old in ("Canvas refused", "`401`", "must both be set", "(PermissionError)"):
        assert old not in GUIDE, old


def test_d6_error_wording_matches_the_sync_code_once_it_has_landed():
    code = "\n".join(p.read_text(encoding="utf-8")
                     for p in [*sorted((ROOT / "chief").rglob("*.py")), *sorted((ROOT / "scripts").glob("*.py"))])
    if "no Canvas token saved" not in code:
        pytest.skip("the sync's new error wording is not in chief/ yet (separate change)")
    assert [p for p in ERROR_PHRASES if p not in code] == []


def test_d7_placeholders_left_as_written_are_exactly_the_file_name_patterns():
    assert "except the file-name patterns `<Course>`, `<name>` and `<ext>`" in GUIDE
    for kept in ("<Course>", "<name>", "<ext>"):
        assert kept in TEMPLATE, kept
    setup = TEMPLATE.split("## Setup facts", 1)[1]
    assert "git pull" in setup and '"<PY>" -m pip install -r requirements-local.txt' in setup


def test_d8_launchd_first_run_is_not_killed_and_existing_repo_and_powershell_are_safe():
    assert "kickstart -k gui/" not in GUIDE                       # -k kills the RunAtLoad run
    assert "launchctl kickstart gui/$(id -u)/com.semester-chief-of-staff.sync" in GUIDE
    assert "git -C REPO remote get-url origin" in GUIDE
    parts = GUIDE.split("```")                                    # PowerShell 5.1 has no &&
    windows = [p for p in parts[1::2] if p.startswith("powershell")]
    windows += [s for p in parts[0::2] for s in re.findall(r"`([^`\n]+)`", p) if "$env:" in s or "Set-Location" in s]
    assert len(windows) >= 5 and not [s for s in windows if "&&" in s]


def test_d9_term_change_is_explained():
    assert "When the term changes" in GUIDE
    assert "New term:" in TEMPLATE


def test_d10_team_manual_tells_a_setup_session_to_ignore_it():
    first = (ROOT / "CLAUDE.md").read_text(encoding="utf-8").splitlines()[0]
    assert first == ("Setting up Semester chief of staff for a student (docs/YOUR_CLAUDE.md)? "
                     "Ignore this file: it is the project team's manual.")
    assert "project team's manual" in GUIDE.split("## Rules", 1)[0]


def test_d11_mcp_server_docs_never_put_the_token_in_a_config_file():
    from chief.sync import KEYRING_SERVICE
    doc = ast.get_docstring(ast.parse((ROOT / "mcp_server.py").read_text(encoding="utf-8")))
    adds = [ln for ln in doc.splitlines() if "claude mcp add" in ln]
    assert adds and not any("-e CANVAS_TOKEN" in ln for ln in adds)   # -e lands in ~/.claude.json
    assert "--save-token" in doc and f"keyring get {KEYRING_SERVICE} canvas.mit.edu" in doc


def test_d12_deploy_requirements_are_pinned_and_laptop_ones_are_ranges():
    lines = [ln.strip() for ln in (ROOT / "requirements.txt").read_text().splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    assert lines and all(re.fullmatch(r"[A-Za-z0-9._-]+==\d[\w.]*", ln) for ln in lines), lines
    assert "==" not in (ROOT / "requirements-local.txt").read_text()   # Python 3.11-3.14 laptops


def test_d13_websocket_messages_are_capped_well_above_what_the_app_sends():
    cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text())
    assert cfg["server"]["maxMessageSize"] == 10                  # MB; Streamlit's default is 200
    biggest = int(re.search(r"^MAX_SNAPSHOT_BYTES = ([\d_]+)", (ROOT / "app.py").read_text(), re.M)[1])
    assert 4 * biggest < 10 * 1_000_000                           # the demo JSON box accepts up to 4x
