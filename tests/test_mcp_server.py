"""The MCP server ("connect your own Claude"): it imports with the pinned mcp 2.x SDK, lists
its tools, answers on demo data, and keeps syllabus deadlines across its 30-minute refresh.
No network: demo data only."""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

import mcp_server
from chief.sources.base import DemoSource

TOOL_NAMES = {"list_courses", "get_assignments", "get_syllabus", "add_syllabus_deadline",
              "get_announcements", "get_calendar", "rank_priorities", "get_item_details"}


@pytest.fixture(autouse=True)
def fresh_server(tmp_path, monkeypatch):
    monkeypatch.setenv("CHIEF_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("CANVAS_URL", raising=False)
    monkeypatch.delenv("CANVAS_TOKEN", raising=False)
    monkeypatch.setattr(mcp_server, "_WS", None)
    monkeypatch.setattr(mcp_server, "_LOADED_AT", None)
    monkeypatch.setattr(mcp_server, "_SOURCE", None)


def test_lists_all_tools_with_read_only_hints():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    by_name = {t.name: t for t in tools}
    assert set(by_name) == TOOL_NAMES
    for name, t in by_name.items():
        assert t.annotations is not None
        assert t.annotations.read_only_hint is (name != "add_syllabus_deadline")


def test_list_courses_over_the_protocol_uses_demo_data():
    result = asyncio.run(mcp_server.mcp.call_tool("list_courses", {}))
    text = json.dumps(result, default=lambda o: getattr(o, "__dict__", str(o)))
    assert "Jordan" in text and "course_count" in text


# A midterm 5 days from today (Dec 10: a fixed Thu Dec 10, 2026, 7 PM date failed once that evening came).
_MID = (datetime.now(ZoneInfo("America/New_York")) + timedelta(days=5)).date()
MIDTERM = f"Midterm exam: {_MID:%A, %B} {_MID.day}, {_MID.year} at 7:00 PM"
SNAP = {
    "profile": {"id": 1, "name": "Test Student", "primary_email": "t@example.edu", "time_zone": "America/New_York"},
    "courses": [{"id": 101, "name": "Course 101", "course_code": "C101",
                 "syllabus_body": f"<p>{MIDTERM} in room 1.</p>"}],
    "assignments": {"101": []}, "announcements": [], "calendar_events": [],
}


def test_refresh_keeps_syllabus_deadlines_and_moves_now(monkeypatch):
    monkeypatch.setattr(mcp_server, "_SOURCE", DemoSource(SNAP))
    assert "Midterm" in mcp_server.get_syllabus(101)
    out = mcp_server.add_syllabus_deadline(101, "Midterm exam", "exam", MIDTERM)
    assert not out.startswith("Error"), out
    first = mcp_server.ws()
    syllabus_ids = [k for k, v in first.items.items() if v.source == "syllabus"]
    assert syllabus_ids
    # 31 minutes later the Canvas data is re-read; the syllabus deadline stays.
    monkeypatch.setattr(mcp_server, "_LOADED_AT", mcp_server._LOADED_AT - timedelta(minutes=31))
    ranked = mcp_server.rank_priorities()
    second = mcp_server.ws()
    assert second is not first
    assert all(k in second.items for k in syllabus_ids)
    assert 101 in second.syllabus_text
    assert any(k in ranked for k in syllabus_ids) or "Midterm exam" in ranked
    assert abs((second.now - mcp_server._LOADED_AT).total_seconds()) < 60
