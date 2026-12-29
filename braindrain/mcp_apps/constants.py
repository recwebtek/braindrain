"""MCP Apps (`ui://`) resource URIs for braindrain inline dashboards."""

TOKEN_DASHBOARD_URI = "ui://braindrain/token-dashboard.html"
PLAN_BOARD_URI = "ui://braindrain/plan-board.html"
SIGINT_MAP_URI = "ui://braindrain/sigint-map.html"
PLAN_AUDIT_HISTORY_URI = "ui://braindrain/plan-audit-history.html"

# App-only refresh tools (hidden from model catalog; iframe may call via host proxy).
POLL_TOKEN_DASHBOARD_TOOL = "poll_token_dashboard"
POLL_PLAN_BOARD_TOOL = "poll_plan_board"
POLL_SIGINT_MAP_TOOL = "poll_sigint_map"
POLL_PLAN_AUDIT_HISTORY_TOOL = "poll_plan_audit_history"
