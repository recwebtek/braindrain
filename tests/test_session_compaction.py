"""Session compaction package tests (P1.3)."""

from __future__ import annotations

import json
from pathlib import Path

from braindrain.session import SessionStore, SessionSummary
from braindrain.session_compaction import COMPACT_MAX_BYTES, build_compact_package


def test_build_compact_package_respects_2kb_cap() -> None:
    summary = SessionSummary(
        session_id="sess-1",
        start_time=1.0,
        key_decisions=[f"decision-{i} " + ("x" * 200) for i in range(40)],
        files_modified=[f"/path/file-{i}.py" for i in range(80)],
        errors=[f"error-{i}" for i in range(20)],
        open_todos=[f"todo-{i}" for i in range(30)],
    )
    package = build_compact_package(summary, max_bytes=COMPACT_MAX_BYTES)
    size = len(json.dumps(package, ensure_ascii=False).encode("utf-8"))
    assert size <= COMPACT_MAX_BYTES + 64
    assert package["session_id"] == "sess-1"
    assert "decisions" in package
    assert "open_todos" in package


def test_end_session_persists_compact_package(tmp_path: Path) -> None:
    store = SessionStore(db_path=tmp_path / "sessions.db")
    store.touch_session(
        "sess-end",
        tool_name="route_output",
        files_modified=["braindrain/session.py"],
        key_decision="Add compaction",
        open_todos=["ship P1.3"],
    )
    package = build_compact_package(store.get_session_summary("sess-end"))
    ended = store.end_session(
        "sess-end",
        compact_package=package,
        context_index_handle="abc123",
    )
    assert ended is not None
    assert ended.end_time is not None
    assert ended.context_index_handle == "abc123"
    assert ended.compact_package_json
    loaded = json.loads(ended.compact_package_json)
    assert loaded["session_id"] == "sess-end"


def test_oversized_tool_names_still_fit() -> None:
    summary = SessionSummary(session_id="s", start_time=0.0)
    summary.tools_used = {"t" * 3000 + str(i): i for i in range(5)}
    package = build_compact_package(summary)
    assert package["bytes"] <= COMPACT_MAX_BYTES


def test_unshrinkable_package_returns() -> None:
    # The session id is never shortened, so this can't fit. It used to loop forever.
    package = build_compact_package(SessionSummary(session_id="s" * 3000, start_time=0.0))
    assert package["truncated"] is True
