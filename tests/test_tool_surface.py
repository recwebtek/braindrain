from __future__ import annotations

import asyncio

import pytest

from braindrain import server
from braindrain.config_schema import ConfigValidationError, validate_hub_config
from braindrain.tool_surface import MEMORY_ADMIN_TOOLS, hidden_tools


def _registered() -> set[str]:
    return {tool.name for tool in asyncio.run(server.mcp.list_tools())}


def test_full_mode_hides_nothing():
    assert hidden_tools("full", _registered(), scriptlib_enabled=False) == set()


def test_tiered_mode_hides_only_unused_tools():
    names = _registered()
    assert names >= MEMORY_ADMIN_TOOLS, "a hidden tool was renamed or removed"

    hidden = hidden_tools("tiered", names, scriptlib_enabled=False)
    scriptlib = {n for n in names if n.startswith("scriptlib_")}
    assert hidden == MEMORY_ADMIN_TOOLS | (scriptlib - {"scriptlib_enable"})
    assert not any(n.startswith(("show_", "poll_")) for n in hidden)
    assert hidden_tools("tiered", names, scriptlib_enabled=True) == MEMORY_ADMIN_TOOLS


def test_startup_applies_the_configured_mode(monkeypatch):
    disabled = {}
    monkeypatch.setattr(server.mcp, "disable", lambda **kwargs: disabled.update(kwargs))
    server._apply_native_surface_mode()
    assert not disabled, "full is the default"

    tool_gate = server.config.data.modules["tool_gate"]
    monkeypatch.setitem(tool_gate, "native_surface_mode", "tiered")
    server._apply_native_surface_mode()
    assert disabled["names"] >= MEMORY_ADMIN_TOOLS


def test_unknown_mode_is_rejected():
    raw = {"modules": {"tool_gate": {"native_surface_mode": "tierd"}}}
    with pytest.raises(ConfigValidationError, match="native_surface_mode"):
        validate_hub_config(raw)
