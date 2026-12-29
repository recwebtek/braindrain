"""Plan audit history UI: the MCP App page, and the parts the static HTML export shares."""

from __future__ import annotations

from braindrain.mcp_apps.constants import POLL_PLAN_AUDIT_HISTORY_TOOL
from braindrain.mcp_apps.html import _html_page

AUDIT_HISTORY_CSS = """
.panel { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; }
.panel h2 { font-size: 12px; margin: 0 0 8px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); font-weight: 600; }
.kpi { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 8px; margin-bottom: 12px; }
.kpi .card .delta { font-size: 11px; color: var(--muted); margin-top: 2px; }
.kpi .card .delta.up { color: var(--warn); }
.kpi .card .delta.down { color: var(--good); }
.chart { width: 100%; overflow-x: auto; }
.chart svg { display: block; width: 100%; height: auto; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 11px; color: var(--muted); }
.legend i { display: inline-block; width: 10px; height: 3px; margin-right: 5px; vertical-align: middle; }
.legend strong { color: var(--text); }
.legend .range { margin-left: auto; }
.alert { border-left: 3px solid var(--warn); padding: 8px 10px; margin-bottom: 8px; background: color-mix(in srgb, var(--warn) 8%, var(--panel)); border-radius: 6px; font-size: 12px; }
.alert.coverage { border-left-color: var(--accent); background: color-mix(in srgb, var(--accent) 8%, var(--panel)); }
.heatmap { display: flex; flex-wrap: wrap; gap: 3px; }
.heat-cell { width: 12px; height: 12px; border-radius: 2px; background: var(--border); }
.heat-cell.has { background: var(--accent); opacity: 0.35; }
.heat-cell.has[data-trigger="manual"] { background: var(--good); opacity: 0.55; }
.footer { color: var(--muted); font-size: 10px; margin-top: 16px; }
.spark-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }
.spark { font-size: 10px; color: var(--muted); }
.spark strong { color: var(--text); display: block; margin-bottom: 4px; font-size: 11px; }
"""

AUDIT_HISTORY_RENDER_JS = r"""
function esc(s) {
  const d = document.createElement("div");
  d.textContent = s == null ? "" : String(s);
  return d.innerHTML;
}

function lastPoint(series) {
  return series && series.length ? series[series.length - 1] : null;
}

function lineChart(svg, series, keys, colors, w, h, pad) {
  pad = pad || 28;
  if (!series.length) return;
  svg.setAttribute("viewBox", "0 0 " + w + " " + h);
  const valueOf = (p, k) => (p.counts || {})[k] != null ? p.counts[k] : (p.scores || {})[k] || 0;
  const maxY = Math.max(1, ...series.flatMap(p => keys.map(k => valueOf(p, k))));
  const xScale = i => pad + (i / Math.max(1, series.length - 1)) * (w - pad * 2);
  const yScale = v => h - pad - (v / maxY) * (h - pad * 2);
  keys.forEach((key, ki) => {
    const pts = series.map((p, i) => {
      return xScale(i) + "," + yScale(valueOf(p, key));
    }).join(" ");
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", colors[ki % colors.length]);
    line.setAttribute("stroke-width", "2");
    line.setAttribute("points", pts);
    svg.appendChild(line);
  });
  const axis = document.createElementNS("http://www.w3.org/2000/svg", "line");
  axis.setAttribute("x1", pad); axis.setAttribute("x2", w - pad);
  axis.setAttribute("y1", h - pad); axis.setAttribute("y2", h - pad);
  axis.setAttribute("stroke", "var(--border)");
  svg.appendChild(axis);
  const first = series[0], last = lastPoint(series);
  const legend = document.createElement("div");
  legend.className = "legend";
  legend.innerHTML = keys.map((key, i) =>
    '<span><i style="background:' + colors[i % colors.length] + '"></i>' +
    esc(key.replace(/_/g, " ")) + ' <strong>' + esc(valueOf(last, key)) + '</strong></span>'
  ).join("") + '<span class="range">' + esc(first.date) + ' → ' + esc(last.date) + '</span>';
  svg.parentNode.appendChild(legend);
}

function renderDashboard(data) {
  const root = document.getElementById("root");
  if (!root || !data) return;
  if (!data.summary) {
    root.innerHTML = '<p class="meta">No audit history in this result.</p>';
    return;
  }
  const series = data.series || [];
  const summary = data.summary || {};
  const latest = lastPoint(series) || {};
  const counts = latest.counts || {};
  const deltas = summary.deltas || {};
  let html = "";

  html += '<div class="kpi">';
  ["blocked", "implemented", "in_progress", "outstanding"].forEach(k => {
    const label = k.replace(/_/g, " ");
    const val = counts[k] || 0;
    const d = deltas[k] || 0;
    const cls = d > 0 && k === "blocked" ? "up" : d < 0 && k === "blocked" ? "down" : "";
  html += '<div class="card"><div class="label">' + esc(label) + '</div><div class="value">' + val +
    '</div><div class="delta ' + cls + '">' + (d > 0 ? "+" : "") + d + ' vs start</div></div>';
  });
  html += '</div>';

  if (((data.alerts && data.alerts.regressions) || []).length) {
    html += '<div class="panel"><h2>Regression flags</h2>';
    data.alerts.regressions.forEach(a => {
      html += '<div class="alert">' + esc(a.date) + ': ' + esc(a.message) + '</div>';
    });
    html += '</div>';
  }
  if (((data.alerts && data.alerts.coverage) || []).length) {
    html += '<div class="panel"><h2>Coverage alerts</h2>';
    data.alerts.coverage.forEach(a => {
      html += '<div class="alert coverage">' + esc(a.message) + '</div>';
    });
    html += '</div>';
  }
  if (((data.alerts && data.alerts.stalled_plans) || []).length) {
    html += '<div class="panel"><h2>Stalled plans</h2>';
    data.alerts.stalled_plans.slice(0, 8).forEach(p => {
      html += '<div class="alert">' + esc(p.slug) + ' — active since ' + esc(p.first_seen) + '</div>';
    });
    html += '</div>';
  }

  html += '<div class="panel"><h2>Status over time</h2><div class="chart"><svg id="status-chart" width="900" height="220"></svg></div></div>';
  html += '<div class="panel"><h2>Health scores</h2><div class="chart"><svg id="score-chart" width="900" height="180"></svg></div></div>';
  html += '<div class="panel"><h2>Plan inventory</h2><div class="chart"><svg id="plan-chart" width="900" height="160"></svg></div></div>';

  html += '<div class="panel"><h2>Audit cadence</h2><div class="heatmap" id="heatmap"></div></div>';

  html += '<div class="panel"><h2>Recurring risks</h2><table><thead><tr><th>Risk</th><th>Runs</th><th>First</th><th>Last</th></tr></thead><tbody>';
  (summary.recurring_risks || []).slice(0, 12).forEach(r => {
    html += '<tr><td>' + esc(r.text) + '</td><td>' + r.occurrences + '</td><td>' + esc(r.first_seen) +
      '</td><td>' + esc(r.last_seen) + '</td></tr>';
  });
  html += '</tbody></table></div>';

  html += '<div class="panel"><h2>Top active plans (latest)</h2><div class="spark-grid">';
  (latest.plans || []).slice(0, 12).forEach(p => {
    const items = p.items || {};
    html += '<div class="spark"><strong>' + esc(p.slug) + '</strong> ' + esc(p.disposition) +
      ' — impl ' + (items.implemented || 0) + ', blocked ' + (items.blocked || 0) + '</div>';
  });
  html += '</div></div>';

  if ((data.plan_lifecycles || []).length) {
    const total = data.plan_lifecycles_total || data.plan_lifecycles.length;
    html += '<div class="panel"><h2>Plan lifecycles (' + data.plan_lifecycles.length + ' of ' + total +
      ')</h2><table><thead><tr><th>Plan</th><th>Disposition</th><th>First</th><th>Last</th><th>Implemented, 30d</th></tr></thead><tbody>';
    data.plan_lifecycles.forEach(p => {
      const d = p.implemented_delta_30d || 0;
      html += '<tr><td>' + esc(p.slug) + (p.stalled ? ' <span class="pill blocked">stalled</span>' : '') +
        '</td><td>' + esc(p.last_disposition) + '</td><td>' + esc(p.first_seen) + '</td><td>' +
        esc(p.last_seen) + '</td><td>' + (d > 0 ? '+' : '') + d + '</td></tr>';
    });
    html += '</tbody></table></div>';
  }

  html += '<div class="footer">Reports: ' + (summary.report_count || 0) + ' · Range: ' +
    esc((summary.date_range || []).join(" → ")) + ' · Peak blocked: ' +
    ((summary.peak_blocked && summary.peak_blocked.value) || 0) + ' on ' +
    esc((summary.peak_blocked && summary.peak_blocked.date) || "") +
    (summary.pre_card_era_end ? ' · Per-plan cards from ' + esc(summary.pre_card_era_end) + ' onward' : '') +
    '</div>';

  if ((data.skipped || []).length) {
    html += '<div class="footer">Skipped: ' + data.skipped.map(s => esc(s.file) + " (" + esc(s.reason) + ")").join("; ") + '</div>';
  }

  root.innerHTML = html;

  lineChart(document.getElementById("status-chart"), series,
    ["implemented", "in_progress", "blocked", "outstanding", "unknown"],
    ["var(--good)", "var(--accent)", "var(--warn)", "var(--text)", "var(--muted)"], 900, 220);
  lineChart(document.getElementById("score-chart"), series,
    ["coverage_score", "overlap_score", "gap_score"],
    ["var(--warn)", "var(--accent)", "var(--good)"], 900, 180);
  const planSeries = series.map(p => ({ date: p.date, counts: { plan_count: p.plan_count || 0 } }));
  lineChart(document.getElementById("plan-chart"), planSeries, ["plan_count"], ["var(--accent)"], 900, 160);

  const hm = document.getElementById("heatmap");
  if (hm) {
    series.forEach(p => {
      const c = document.createElement("div");
      c.className = "heat-cell has";
      c.title = (p.date || "") + " · " + (p.trigger || "");
      c.setAttribute("data-trigger", (p.trigger || "").indexOf("manual") >= 0 ? "manual" : "auto");
      hm.appendChild(c);
    });
  }
}
"""

_APP_JS = """
const renderHistory = renderDashboard;
let historyArgs = {};
renderDashboard = function(data) {
  renderHistory(data);
  if (!data || !data.summary) return;
  historyArgs = data.request || {};
  const status = document.getElementById("status");
  if (status) status.textContent = "Updated " + (data.generated_at || "");
  const bar = document.createElement("div");
  bar.className = "toolbar";
  bar.innerHTML = '<button id="refresh-history" type="button">Refresh</button>';
  document.getElementById("root").prepend(bar);
  document.getElementById("refresh-history").addEventListener("click", async function() {
    this.disabled = true;
    try {
      renderDashboard(await callTool("__POLL_TOOL__", historyArgs));
    } catch (err) {
      if (status) status.textContent = "Refresh failed: " + (err.message || String(err));
      this.disabled = false;
    }
  });
};
""".replace("__POLL_TOOL__", POLL_PLAN_AUDIT_HISTORY_TOOL)


def plan_audit_history_app_html() -> str:
    return _html_page(
        "Braindrain Plan Audit History",
        AUDIT_HISTORY_RENDER_JS + _APP_JS,
        extra_css=AUDIT_HISTORY_CSS,
    )
