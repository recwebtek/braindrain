"""A tiny stdio MCP tool server for tests.

Exposes the tools our workflows call, with the same names and required arguments as
the real servers, so a wrong binding fails here too. Small and deterministic, so tests
don't depend on external tools.

``fail_tool``, ``sleep_tool`` and ``exit_server`` exist to exercise failure handling.
"""

from __future__ import annotations

import asyncio
import os

from fastmcp import FastMCP

mcp = FastMCP("fake-mcp-tool-server")

# Like repomix, packed output lives only as long as this process.
_packed: dict[str, str] = {}


@mcp.tool()
async def distill_directory(directory_path: str, exclude_patterns: str = "") -> dict:
    return {"directory_path": directory_path, "exclude_patterns": exclude_patterns}


@mcp.tool()
async def pack_codebase(directory: str, compress: bool = False) -> dict:
    _packed["pack-1"] = f"packed {directory} compress={compress}"
    return {"outputId": "pack-1"}


@mcp.tool()
async def read_repomix_output(outputId: str) -> str:  # noqa: N803 - real argument name
    # Large payload to exercise routing
    return _packed[outputId] + "\n" + "x" * 16_000


@mcp.tool()
async def index_folder(path: str, use_ai_summaries: bool = True) -> dict:
    return {
        "repo": "fake/repo",
        "path": path,
        "use_ai_summaries": use_ai_summaries,
        "cwd": os.getcwd(),
        "surface": os.environ.get("JCODEMUNCH_TOOL_SURFACE"),
    }


@mcp.tool()
async def get_blast_radius(repo: str, symbol: str) -> dict:
    if symbol == "Missing":
        raise ValueError(f"Symbol not found: {symbol}")
    return {"repo": repo, "symbol": symbol, "confirmed": [{"file": "a.py"}]}


@mcp.tool()
async def find_symbol(name_path_pattern: str) -> list[dict]:
    return [] if name_path_pattern == "Missing" else [{"name_path": name_path_pattern}]


@mcp.tool()
async def find_referencing_symbols(name_path: str, relative_path: str) -> dict:
    return {"name_path": name_path, "relative_path": relative_path}


@mcp.tool()
async def fail_tool() -> dict:
    raise ValueError("deliberate failure")


@mcp.tool()
async def sleep_tool() -> dict:
    await asyncio.sleep(30)
    return {}


@mcp.tool()
async def exit_server() -> dict:
    os._exit(3)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
