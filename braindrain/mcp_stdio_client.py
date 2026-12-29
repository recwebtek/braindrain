"""Generic stdio MCP client wrapper.

This mirrors the pattern used by `ContextModeClient`, but is tool-agnostic so
the workflow engine can call any configured downstream MCP server by command.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from anyio import BrokenResourceError, ClosedResourceError
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED

from braindrain.exec_path import resolve_command_argv

# A first `npx`/`uvx` run downloads the package, so startup needs a generous limit.
DEFAULT_STARTUP_TIMEOUT_S = 180.0
DEFAULT_CALL_TIMEOUT_S = 300.0
_CLOSE_TIMEOUT_S = 10.0
_STDERR_TAIL_CHARS = 400

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class MCPProtocolError(RuntimeError):
    pass


@dataclass(frozen=True)
class MCPToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


def expand_env(env: Mapping[str, str] | None) -> dict[str, str]:
    """Expand ``${VAR}`` / ``${VAR:-default}`` values from the current environment.

    Entries that reference an unset variable without a default are dropped, so a
    child process never receives a literal ``${VAR}`` as a credential.
    """
    expanded: dict[str, str] = {}
    for key, value in (env or {}).items():
        missing = False

        def _substitute(match: re.Match[str]) -> str:
            nonlocal missing
            resolved = os.environ.get(match.group(1)) or match.group(2)
            if resolved is None:
                missing = True
                return ""
            return resolved

        text = _ENV_REF.sub(_substitute, str(value))
        if not missing:
            expanded[key] = text
    return expanded


def build_tool_arguments(
    spec: MCPToolSpec,
    args: Mapping[str, Any] | None = None,
    context_args: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate arguments against a tool's schema.

    ``args`` are deliberate, so an undeclared one is an error. ``context_args``
    are shared by every step of a workflow, so undeclared ones are left out.
    """
    schema = spec.input_schema if isinstance(spec.input_schema, dict) else {}
    explicit = dict(args or {})
    context = dict(context_args or {})
    props = schema.get("properties")

    if isinstance(props, dict):
        unknown = sorted(k for k in explicit if k not in props)
        if unknown:
            raise MCPProtocolError(
                f"Tool '{spec.name}' does not accept argument(s): {', '.join(unknown)}. "
                f"Accepted: {', '.join(sorted(props)) or '(none)'}"
            )
        context = {k: v for k, v in context.items() if k in props}

    merged = {**context, **explicit}
    missing = [k for k in schema.get("required") or [] if merged.get(k) is None]
    if missing:
        raise MCPProtocolError(
            f"Tool '{spec.name}' is missing required argument(s): {', '.join(missing)}"
        )
    return merged


def _root_cause(exc: BaseException) -> BaseException:
    """Unwrap the exception groups anyio task groups raise."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return exc


class StdioMCPSession:
    """One live server process that can serve several calls.

    The connection is owned by a background task: anyio requires its contexts to be
    entered and left in the same task, and this keeps a crashing server from
    cancelling the caller.
    """

    def __init__(
        self,
        server: StdioServerParameters,
        *,
        label: str,
        startup_timeout_s: float,
        call_timeout_s: float,
    ) -> None:
        self._server = server
        self._label = label
        self._startup_timeout_s = startup_timeout_s
        self._call_timeout_s = call_timeout_s
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._session: ClientSession | None = None
        self._failure: BaseException | None = None
        self._stderr: IO[str] | None = None
        self._broken = False
        self.tools: dict[str, MCPToolSpec] = {}

    @property
    def usable(self) -> bool:
        """False once the server has exited or stopped answering."""
        return (
            not self._broken
            and self._session is not None
            and self._task is not None
            and not self._task.done()
        )

    async def _serve(self) -> None:
        try:
            async with stdio_client(self._server, errlog=self._stderr) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    self.tools = {
                        t.name: MCPToolSpec(
                            name=t.name,
                            description=t.description or "",
                            input_schema=(t.inputSchema or {}),
                        )
                        for t in listed.tools
                    }
                    self._session = session
                    self._ready.set()
                    await self._stop.wait()
        except Exception as exc:
            self._failure = _root_cause(exc)

    def _stderr_tail(self) -> str:
        if self._stderr is None:
            return ""
        try:
            self._stderr.flush()
            self._stderr.seek(0)
            tail = self._stderr.read().strip()[-_STDERR_TAIL_CHARS:]
        except (OSError, ValueError):
            return ""
        return f" | stderr: {tail}" if tail else ""

    async def open(self) -> None:
        self._stderr = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        self._task = asyncio.create_task(self._serve())
        ready = asyncio.create_task(self._ready.wait())
        try:
            done, _ = await asyncio.wait(
                {self._task, ready},
                timeout=self._startup_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            ready.cancel()
        if self._ready.is_set():
            return
        if not done:
            raise MCPProtocolError(
                f"'{self._label}' did not start within {self._startup_timeout_s:g}s"
                f"{self._stderr_tail()}"
            )
        raise MCPProtocolError(
            f"'{self._label}' failed to start: {self._failure}{self._stderr_tail()}"
        )

    async def close(self) -> None:
        self._stop.set()
        if self._task is not None and not self._task.done():
            _, pending = await asyncio.wait({self._task}, timeout=_CLOSE_TIMEOUT_S)
            if pending:
                self._task.cancel()
                await asyncio.wait({self._task}, timeout=_CLOSE_TIMEOUT_S)
        if self._stderr is not None:
            self._stderr.close()
            self._stderr = None

    async def call_tool(
        self,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
        *,
        context_args: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        spec = self.tools.get(tool_name)
        if spec is None:
            raise MCPProtocolError(f"Tool '{tool_name}' not exposed by server")
        arguments = build_tool_arguments(spec, args, context_args)
        if not self.usable:
            raise MCPProtocolError(f"'{self._label}' is not running{self._stderr_tail()}")

        call = asyncio.create_task(self._session.call_tool(tool_name, arguments))
        try:
            await asyncio.wait(
                {call, self._task},
                timeout=self._call_timeout_s,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if call.done():
                try:
                    return call.result().model_dump(by_alias=True, exclude_none=True)
                except (BrokenResourceError, ClosedResourceError):
                    pass
                except McpError as exc:
                    if exc.error.code != CONNECTION_CLOSED:
                        raise
            self._broken = True
            if call.done() or self._task.done():
                raise MCPProtocolError(
                    f"'{self._label}' exited while running '{tool_name}'{self._stderr_tail()}"
                )
            raise MCPProtocolError(
                f"Tool '{tool_name}' did not finish within {self._call_timeout_s:g}s"
            )
        finally:
            call.cancel()


class StdioMCPClient:
    def __init__(
        self,
        command: str,
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | Path | None = None,
        startup_timeout_s: float = DEFAULT_STARTUP_TIMEOUT_S,
        call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S,
    ) -> None:
        argv = resolve_command_argv(command)
        if not argv:
            raise ValueError("MCP tool command is empty")
        self._label = command
        # The SDK merges `env` over its own safe defaults (PATH, HOME, ...).
        self._server = StdioServerParameters(
            command=argv[0],
            args=argv[1:],
            env=expand_env(env) or None,
            cwd=str(cwd) if cwd is not None else None,
        )
        self._startup_timeout_s = startup_timeout_s
        self._call_timeout_s = call_timeout_s

    def new_session(self) -> StdioMCPSession:
        """Build an unopened session; the caller must `open()` and `close()` it."""
        return StdioMCPSession(
            self._server,
            label=self._label,
            startup_timeout_s=self._startup_timeout_s,
            call_timeout_s=self._call_timeout_s,
        )

    @asynccontextmanager
    async def session(self) -> AsyncIterator[StdioMCPSession]:
        session = self.new_session()
        try:
            await session.open()
            yield session
        finally:
            await session.close()

    async def list_tools(self) -> dict[str, MCPToolSpec]:
        async with self.session() as session:
            return session.tools

    async def call_tool(
        self,
        tool_name: str,
        args: Mapping[str, Any] | None = None,
        *,
        context_args: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        async with self.session() as session:
            return await session.call_tool(tool_name, args, context_args=context_args)
