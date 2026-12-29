"""Self-contained HTML dashboard for plan audit history snapshots."""

from __future__ import annotations

import html
import json
from typing import Any

from braindrain.mcp_apps.audit_history_html import AUDIT_HISTORY_CSS, AUDIT_HISTORY_RENDER_JS
from braindrain.mcp_apps.html import _BASE_CSS

_BOOTSTRAP_JS = r"""
(function bootstrap() {
  const el = document.getElementById("snapshot-data");
  if (!el) return;
  try {
    const data = JSON.parse(el.textContent || "{}");
    renderDashboard(data);
    const st = document.getElementById("status");
    if (st) st.textContent = "Generated " + (data.generated_at || "");
  } catch (e) {
    const st = document.getElementById("status");
    if (st) st.textContent = "Failed to parse snapshot: " + e;
  }
})();
"""


def _safe_json_embed(snapshot: dict[str, Any]) -> str:
    """JSON that is safe inside a <script> element and still parses."""
    return json.dumps(snapshot, ensure_ascii=False).replace("<", "\\u003c")


def render_history_html(snapshot: dict[str, Any], *, title: str = "Plan Audit History") -> str:
    """Build self-contained HTML with embedded snapshot JSON."""
    payload = _safe_json_embed(snapshot)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>{_BASE_CSS}{AUDIT_HISTORY_CSS}</style>
</head>
<body>
  <div class="wrap">
    <h1>{html.escape(title)}</h1>
    <div id="status">Loading…</div>
    <div id="root"></div>
  </div>
  <script type="application/json" id="snapshot-data">{payload}</script>
  <script>{AUDIT_HISTORY_RENDER_JS}{_BOOTSTRAP_JS}</script>
</body>
</html>
"""
