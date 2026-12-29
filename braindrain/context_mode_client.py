"""Context-mode stdio client wrapper.

Calls context-mode tools like `ctx_index` and `ctx_search` so BRAINDRAIN can keep
large outputs out of the model context.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from braindrain.mcp_stdio_client import (
    DEFAULT_CALL_TIMEOUT_S,
    DEFAULT_STARTUP_TIMEOUT_S,
    MCPProtocolError,
    MCPToolSpec,
    StdioMCPClient,
)

__all__ = ["ContextModeClient", "MCPProtocolError", "MCPToolSpec"]


def _declared_name(spec: MCPToolSpec, candidates: tuple[str, ...]) -> str | None:
    """First of ``candidates`` the tool's schema declares."""
    props = spec.input_schema.get("properties") if isinstance(spec.input_schema, dict) else None
    return next((name for name in candidates if name in (props or {})), None)


def _required_name(spec: MCPToolSpec, candidates: tuple[str, ...]) -> str:
    name = _declared_name(spec, candidates)
    if name is None:
        raise MCPProtocolError(
            f"context-mode's {spec.name} accepts none of: {', '.join(candidates)}. "
            "The installed context-mode version is probably not supported."
        )
    return name


class ContextModeClient:
    def __init__(
        self,
        command: str,
        *,
        env: Mapping[str, str] | None = None,
        startup_timeout_s: float = DEFAULT_STARTUP_TIMEOUT_S,
        call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S,
    ) -> None:
        self._client = StdioMCPClient(
            command,
            env=env,
            startup_timeout_s=startup_timeout_s,
            call_timeout_s=call_timeout_s,
        )

    async def _call(self, tool_name: str, build_args) -> dict[str, Any]:
        async with self._client.session() as session:
            spec = session.tools.get(tool_name)
            if spec is None:
                raise MCPProtocolError(f"context-mode does not expose {tool_name}")
            result = await session.call_tool(tool_name, build_args(spec))
        if result.get("isError"):
            texts = [str(item.get("text", "")) for item in result.get("content") or []]
            raise MCPProtocolError(f"{tool_name} failed: {' '.join(texts).strip()[:500]}")
        return result

    async def index_markdown(
        self, *, content_md: str, source: str, intent: str | None = None
    ) -> dict[str, Any]:
        def build_args(spec: MCPToolSpec) -> dict[str, Any]:
            args = {_required_name(spec, ("content", "markdown", "text")): content_md}
            if source_name := _declared_name(spec, ("source", "title")):
                args[source_name] = source
            if intent and _declared_name(spec, ("intent",)):
                args["intent"] = intent
            return args

        return await self._call("ctx_index", build_args)

    async def search(self, *, query: str, limit: int = 5) -> dict[str, Any]:
        def build_args(spec: MCPToolSpec) -> dict[str, Any]:
            query_name = _required_name(spec, ("query", "queries"))
            args: dict[str, Any] = {query_name: [query] if query_name == "queries" else query}
            if limit_name := _declared_name(spec, ("limit", "top_k", "max_results")):
                args[limit_name] = limit
            return args

        return await self._call("ctx_search", build_args)
