"""Register MCP App resources and tools on the braindrain FastMCP server."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import FastMCP
from fastmcp.apps import UI_MIME_TYPE, AppConfig, app_config_to_meta_dict
from fastmcp.resources.types import TextResource
from fastmcp.tools.base import ToolResult

from braindrain.mcp_apps.audit_history_html import plan_audit_history_app_html
from braindrain.mcp_apps.constants import (
    PLAN_AUDIT_HISTORY_URI,
    PLAN_BOARD_URI,
    POLL_PLAN_AUDIT_HISTORY_TOOL,
    POLL_PLAN_BOARD_TOOL,
    POLL_SIGINT_MAP_TOOL,
    POLL_TOKEN_DASHBOARD_TOOL,
    SIGINT_MAP_URI,
    TOKEN_DASHBOARD_URI,
)
from braindrain.mcp_apps.data import (
    build_plan_audit_history_payload,
    build_plan_board_payload,
    build_token_dashboard_payload,
)
from braindrain.mcp_apps.html import plan_board_html, sigint_map_html, token_dashboard_html
from braindrain.mcp_apps.plan_actions import dispatch_plan_board_action
from braindrain.mcp_apps.sigint_data import build_sigint_map_payload
from braindrain.telemetry import TelemetrySession

_TOKEN_APP = AppConfig(
    resource_uri=TOKEN_DASHBOARD_URI,
    prefers_border=True,
    visibility=["model", "app"],
)
_PLAN_APP = AppConfig(
    resource_uri=PLAN_BOARD_URI,
    prefers_border=True,
    visibility=["model", "app"],
)
_SIGINT_APP = AppConfig(
    resource_uri=SIGINT_MAP_URI,
    prefers_border=True,
    visibility=["model", "app"],
)
_HISTORY_APP = AppConfig(
    resource_uri=PLAN_AUDIT_HISTORY_URI,
    prefers_border=True,
    visibility=["model", "app"],
)
_POLL_HISTORY_APP = AppConfig(resource_uri=PLAN_AUDIT_HISTORY_URI, visibility=["app"])
_POLL_APP = AppConfig(resource_uri=TOKEN_DASHBOARD_URI, visibility=["app"])
_POLL_PLAN_APP = AppConfig(resource_uri=PLAN_BOARD_URI, visibility=["app"])
_POLL_SIGINT_APP = AppConfig(resource_uri=SIGINT_MAP_URI, visibility=["app"])
_RESOURCE_UI = AppConfig(prefers_border=True, domain="ui://braindrain")


def register_mcp_app_resources(mcp: FastMCP) -> None:
    """Register static `ui://` HTML resources (idempotent)."""
    ui_meta = {"ui": app_config_to_meta_dict(_RESOURCE_UI)}
    mcp.add_resource(
        TextResource(
            uri=TOKEN_DASHBOARD_URI,  # type: ignore[arg-type]
            name="Braindrain Token Dashboard",
            description="Inline token savings dashboard for MCP Apps hosts (Cursor, Claude, …).",
            text=token_dashboard_html(),
            mime_type=UI_MIME_TYPE,
            meta=ui_meta,
        )
    )
    mcp.add_resource(
        TextResource(
            uri=PLAN_BOARD_URI,  # type: ignore[arg-type]
            name="Braindrain Plan Board",
            description="Inline plan task board from .braindrain/plan-reports/.",
            text=plan_board_html(),
            mime_type=UI_MIME_TYPE,
            meta=ui_meta,
        )
    )
    mcp.add_resource(
        TextResource(
            uri=SIGINT_MAP_URI,  # type: ignore[arg-type]
            name="Braindrain SIGINT Map",
            description="Operational topology graph for active agent/MCP session intelligence.",
            text=sigint_map_html(),
            mime_type=UI_MIME_TYPE,
            meta=ui_meta,
        )
    )
    mcp.add_resource(
        TextResource(
            uri=PLAN_AUDIT_HISTORY_URI,  # type: ignore[arg-type]
            name="Braindrain Plan Audit History",
            description="Trends from past plan audits in .braindrain/plan-reports/.",
            text=plan_audit_history_app_html(),
            mime_type=UI_MIME_TYPE,
            meta=ui_meta,
        )
    )


def register_mcp_app_tools(
    mcp: FastMCP,
    *,
    telemetry: TelemetrySession,
    tool_decorator: Any,
    default_project_root: Path | None = None,
) -> None:
    """Register MCP App tools that return structured dashboard payloads."""
    default_path = str(default_project_root or Path.cwd())

    @tool_decorator(
        app=_TOKEN_APP,
        tags={"mcp-apps", "tokens", "dashboard"},
    )
    async def show_token_dashboard(path: str = "") -> ToolResult:
        """
        Open an interactive token-savings dashboard inline in the chat (MCP App).

        Shows session totals, per-tool savings, and recent `.braindrain/token-metrics.jsonl`
        checkpoints. Use when the user wants a visual token dashboard, not just JSON.

        Args:
            path: Project root for checkpoint file resolution. Default: current directory.
        """
        payload = build_token_dashboard_payload(telemetry, path=path or default_path)
        return ToolResult(
            content="Token dashboard ready.",
            structured_content=payload,
        )

    @tool_decorator(
        name=POLL_TOKEN_DASHBOARD_TOOL,
        app=_POLL_APP,
        tags={"mcp-apps", "tokens", "dashboard"},
    )
    async def poll_token_dashboard(path: str = "") -> ToolResult:
        """
        App-only refresh for the token dashboard iframe (not for the model).

        Args:
            path: Project root for checkpoint file resolution. Default: current directory.
        """
        payload = build_token_dashboard_payload(telemetry, path=path or default_path)
        return ToolResult(structured_content=payload)

    @tool_decorator(
        app=_PLAN_APP,
        tags={"mcp-apps", "planning", "dashboard"},
    )
    async def show_plan_board(path: str = "") -> ToolResult:
        """
        Open an interactive plan task board inline in the chat (MCP App).

        Reads `.braindrain/plan-reports/plan-task-board.md` when present (from `/masterplan`
        or `daily_plan_audit.py`). Use for visual plan status, not raw markdown dumps.

        Args:
            path: Project root containing `.braindrain/plan-reports/`. Default: cwd.
        """
        payload = build_plan_board_payload(path=path or default_path)
        return ToolResult(
            content="Plan board ready.",
            structured_content=payload,
        )

    @tool_decorator(
        name=POLL_PLAN_BOARD_TOOL,
        app=_POLL_PLAN_APP,
        tags={"mcp-apps", "planning", "dashboard"},
    )
    async def poll_plan_board(
        path: str = "",
        action: str = "",
        source: str = "",
        confirm: bool = False,
        force: bool = False,
        cancel_note: str = "",
        dry_run: bool = True,
        proposals: list[dict[str, object]] | None = None,
        branch: str = "",
        disposition: str = "",
    ) -> ToolResult:
        """
        App-only refresh for the plan board iframe (not for the model).

        When ``action`` is set, dispatches plan-board mutations (audit, sync, archive,
        continue) and returns refreshed board payload plus ``action_result``.

        Args:
            path: Project root containing `.braindrain/plan-reports/`. Default: cwd.
            action: Optional action key (audit, apply_sync, merge_ready, archive,
                cancel_plan, continue, research, set_disposition).
            source: Repo-relative plan path for action dispatch.
            confirm: Required true for write actions.
            force: Force cancel/archive (sets disposition scratched + overview note).
            cancel_note: Overview note when force cancelling a plan.
            dry_run: Audit read-only flag (default true).
            proposals: Todo sync proposals for apply_sync.
            branch: Optional branch hint for handoff actions.
            disposition: Target disposition for set_disposition.
        """
        payload = dispatch_plan_board_action(
            path=path or default_path,
            action=action,
            source=source,
            confirm=confirm,
            force=force,
            cancel_note=cancel_note,
            dry_run=dry_run,
            proposals=proposals,
            branch=branch,
            disposition=disposition,
        )
        return ToolResult(structured_content=payload)

    @tool_decorator(
        app=_HISTORY_APP,
        tags={"mcp-apps", "planning", "dashboard"},
    )
    async def show_plan_audit_history(path: str = "", window_days: int = 0) -> ToolResult:
        """
        Open the plan audit history inline in the chat (MCP App).

        Charts how plan status, health scores and risks changed across past audits, and
        flags stalled plans. Use `show_plan_board` for the current state instead.

        Args:
            path: Project root containing `.braindrain/plan-reports/`. Default: server project root.
            window_days: Only include audits from the last N days. Default: 0, all of them.
        """
        payload = build_plan_audit_history_payload(
            path=path or default_path, window_days=window_days
        )
        return ToolResult(
            content=f"Plan audit history ready: {payload['summary']['report_count']} audits.",
            structured_content=payload,
        )

    @tool_decorator(
        name=POLL_PLAN_AUDIT_HISTORY_TOOL,
        app=_POLL_HISTORY_APP,
        tags={"mcp-apps", "planning", "dashboard"},
    )
    async def poll_plan_audit_history(path: str = "", window_days: int = 0) -> ToolResult:
        """
        App-only refresh for the plan audit history iframe (not for the model).

        Args:
            path: Project root containing `.braindrain/plan-reports/`. Default: server project root.
            window_days: Only include audits from the last N days. Default: 0, all of them.
        """
        payload = build_plan_audit_history_payload(
            path=path or default_path, window_days=window_days
        )
        return ToolResult(structured_content=payload)

    @tool_decorator(
        app=_SIGINT_APP,
        tags={"mcp-apps", "observer", "dashboard"},
    )
    async def show_sigint_map(
        path: str = "",
        session_id: str = "",
        limit: int = 500,
    ) -> ToolResult:
        """
        Open an operational topology graph inline in the chat (MCP App).

        Renders session → braindrain tools, hooks, plans, and configured external MCP
        peers from native observer events and project config. Read-only v1.

        Args:
            path: Project root for plan/MCP config resolution. Default: server project root.
            session_id: Observer session id (default: env or latest events).
            limit: Max observer events to load (default 500).
        """
        payload = build_sigint_map_payload(
            path or default_path,
            session_id=session_id or None,
            limit=limit,
        )
        return ToolResult(
            content="SIGINT map ready.",
            structured_content=payload,
        )

    @tool_decorator(
        name=POLL_SIGINT_MAP_TOOL,
        app=_POLL_SIGINT_APP,
        tags={"mcp-apps", "observer", "dashboard"},
    )
    async def poll_sigint_map(
        path: str = "",
        session_id: str = "",
        limit: int = 500,
    ) -> ToolResult:
        """
        App-only refresh for the SIGINT map iframe (not for the model).

        Args:
            path: Project root. Default: server project root.
            session_id: Observer session id override.
            limit: Max observer events to load.
        """
        payload = build_sigint_map_payload(
            path or default_path,
            session_id=session_id or None,
            limit=limit,
        )
        return ToolResult(structured_content=payload)
