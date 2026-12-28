from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from braindrain.context_mode_client import ContextModeClient, MCPProtocolError


def _client(tmp_path: Path, signature: str, body: str = "return {'got': locals()}"):
    """A context-mode stand-in whose two tools have the given signature."""
    server = tmp_path / "server.py"
    server.write_text(
        "from fastmcp import FastMCP\n"
        "mcp = FastMCP('fake')\n"
        "@mcp.tool()\n"
        f"async def ctx_index({signature}) -> dict:\n    {body}\n"
        "@mcp.tool()\n"
        f"async def ctx_search({signature}) -> dict:\n    {body}\n"
        "mcp.run(transport='stdio')\n",
        encoding="utf-8",
    )
    return ContextModeClient(f"{sys.executable} {server}")


def _got(result: dict) -> dict:
    return json.loads(result["content"][0]["text"])["got"]


def test_arguments_follow_the_declared_names(tmp_path):
    index = _client(tmp_path, "markdown: str, title: str = ''")
    result = asyncio.run(index.index_markdown(content_md="# x", source="s", intent="ignored"))
    assert _got(result) == {"markdown": "# x", "title": "s"}

    search = _client(tmp_path, "queries: list[str], top_k: int = 1")
    assert _got(asyncio.run(search.search(query="q", limit=7))) == {"queries": ["q"], "top_k": 7}


def test_unknown_schema_raises_instead_of_guessing(tmp_path):
    client = _client(tmp_path, "blob: str = ''")
    with pytest.raises(MCPProtocolError, match="ctx_index accepts none of: content"):
        asyncio.run(client.index_markdown(content_md="# x", source="s"))
    with pytest.raises(MCPProtocolError, match="ctx_search accepts none of: query"):
        asyncio.run(client.search(query="q"))


def test_tool_error_raises(tmp_path):
    client = _client(tmp_path, "content: str", "raise ValueError('disk full')")
    with pytest.raises(MCPProtocolError, match="ctx_index failed.*disk full"):
        asyncio.run(client.index_markdown(content_md="# x", source="s"))
