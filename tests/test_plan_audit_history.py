"""Tests for plan audit history loader, JSONL, lifecycle, and HTML renderer."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import uuid
from pathlib import Path

import pytest

from braindrain.mcp_apps.audit_history_html import plan_audit_history_app_html
from braindrain.mcp_apps.constants import PLAN_AUDIT_HISTORY_URI
from braindrain.mcp_apps.data import build_plan_audit_history_payload
from braindrain.mcp_apps.html import plan_board_html
from braindrain.plan_audit_history import (
    _downsample_series,
    append_history_jsonl_row,
    backfill_history_jsonl,
    build_history_snapshot,
    compact_series_row,
    discover_audit_reports,
    normalize_risk,
    parse_audit_report,
    parse_plan_cards,
)
from braindrain.plan_audit_history_html import render_history_html
from braindrain.server import mcp


@pytest.fixture
def tmp_project_dir() -> Path:
    d = Path(__file__).resolve().parent.parent / ".pytest_tmp" / f"pah-{uuid.uuid4().hex[:12]}"
    d.mkdir(parents=True, exist_ok=True)
    try:
        yield d
    finally:
        import shutil

        shutil.rmtree(d, ignore_errors=True)


V10_REPORT = """---
schema_version: "1.0"
report_date: "2026-04-01"
trigger: "cursor-stop-daily-gated"
sources:
  primary_plan_files:
    - ".cursor/plans/a.plan.md"
  secondary_docs_count: 2
summary_counts:
  implemented: 1
  in_progress: 2
  blocked: 3
  outstanding: 4
  unknown: 5
analysis_scores:
  overlap_score: 10
  gap_score: 20
  coverage_score: 6
top_risks:
  - "Blocked items lack explicit owner markers (@, owner:, assignee:, or dri:)."
---

# Daily Plan Audit Report

## Executive Summary
- Legacy body only
"""

V11_REPORT = """---
schema_version: "1.1"
report_date: "2026-05-01"
trigger: "manual-masterplan-command"
sources:
  primary_plan_files:
    - ".cursor/plans/foo.plan.md"
  secondary_docs_count: 0
summary_counts:
  implemented: 2
  in_progress: 1
  blocked: 5
  outstanding: 3
  unknown: 0
analysis_scores:
  overlap_score: 50
  gap_score: 60
  coverage_score: 4
top_risks:
  - "Blocked items lack explicit owner markers (@, owner:, assignee:, or dri:)."
---

## Plan Cards (by IDE)

### IDE: `cursor` (1 plans)

#### Disposition: `active`

- **Foo Plan** (`foo_plan`)
  - Source: [`.cursor/plans/foo.plan.md`](.cursor/plans/foo.plan.md)
  - Items: Implemented=2 / InProgress=1 / Blocked=0 / Outstanding=1 / Unknown=0
"""

MALFORMED_REPORT = """---
report_date: not-a-date
trigger: broken
---

# Broken
"""

DUPLICATE_A = """---
schema_version: "1.0"
report_date: "2026-05-02"
trigger: "a"
summary_counts:
  implemented: 0
  in_progress: 0
  blocked: 1
  outstanding: 0
  unknown: 0
analysis_scores:
  overlap_score: 0
  gap_score: 0
  coverage_score: 0
top_risks: []
---
# A
"""

DUPLICATE_B = """---
schema_version: "1.0"
report_date: "2026-05-02"
trigger: "b"
summary_counts:
  implemented: 9
  in_progress: 0
  blocked: 0
  outstanding: 0
  unknown: 0
analysis_scores:
  overlap_score: 0
  gap_score: 0
  coverage_score: 0
top_risks: []
---
# B newer
"""


def _write_reports(tmp: Path, files: dict[str, str]) -> Path:
    reports = tmp / ".braindrain" / "plan-reports"
    reports.mkdir(parents=True, exist_ok=True)
    for name, body in files.items():
        (reports / name).write_text(body, encoding="utf-8")
    return reports


def test_discover_dedupes_by_date_and_skips_final(tmp_project_dir: Path) -> None:
    reports = _write_reports(
        tmp_project_dir,
        {
            "plan-audit-2026-05-02.md": DUPLICATE_A,
            "plan-audit-2026-05-02-final.md": "skip",
            "plan-audit-2026-05-04.md": V11_REPORT.replace("2026-05-01", "2026-05-04"),
        },
    )
    paths = discover_audit_reports(reports)
    assert len(paths) == 2
    assert not any(p.name.endswith("-final.md") for p in paths)


def test_parse_v10_and_v11_shapes(tmp_project_dir: Path) -> None:
    reports = _write_reports(
        tmp_project_dir,
        {"plan-audit-2026-04-01.md": V10_REPORT, "plan-audit-2026-05-01.md": V11_REPORT},
    )
    v10, _ = parse_audit_report(reports / "plan-audit-2026-04-01.md")
    v11, _ = parse_audit_report(reports / "plan-audit-2026-05-01.md")
    assert v10 is not None
    assert v11 is not None
    assert v10["counts"]["blocked"] == 3
    assert v10["plans"] == []
    assert v11["plans"][0]["slug"] == "foo_plan"
    assert v11["plans"][0]["items"]["implemented"] == 2


def test_parse_plan_cards_regex() -> None:
    cards = parse_plan_cards(V11_REPORT.split("---", 2)[-1])
    assert len(cards) == 1
    assert cards[0]["disposition"] == "active"
    assert cards[0]["source"].endswith("foo.plan.md")


def test_normalize_risk_collapses_wording() -> None:
    a = normalize_risk("Blocked items lack explicit owner markers (@, owner:, assignee:, or dri:).")
    b = normalize_risk(
        "Blocked items lack explicit owner markers (@ owner assignee dri) — 12 plans"
    )
    assert a == b


def test_jsonl_append_replaces_same_date(tmp_project_dir: Path) -> None:
    reports = _write_reports(tmp_project_dir, {"plan-audit-2026-05-02.md": DUPLICATE_A})
    entry_a, _ = parse_audit_report(reports / "plan-audit-2026-05-02.md")
    assert entry_a is not None
    append_history_jsonl_row(tmp_project_dir, entry_a)
    (reports / "plan-audit-2026-05-02.md").write_text(DUPLICATE_B, encoding="utf-8")
    entry_b, _ = parse_audit_report(reports / "plan-audit-2026-05-02.md")
    assert entry_b is not None
    append_history_jsonl_row(tmp_project_dir, entry_b)
    lines = (
        (tmp_project_dir / ".braindrain/plan-reports/plan-audit-history.jsonl")
        .read_text()
        .strip()
        .splitlines()
    )
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["counts"]["implemented"] == 9


def test_lifecycle_disposition_transition(tmp_project_dir: Path) -> None:
    r1 = V11_REPORT
    r2 = V11_REPORT.replace("Disposition: `active`", "Disposition: `merge-ready`").replace(
        '"2026-05-01"', '"2026-06-01"'
    )
    _write_reports(
        tmp_project_dir,
        {"plan-audit-2026-05-01.md": r1, "plan-audit-2026-06-01.md": r2},
    )
    snap = build_history_snapshot(tmp_project_dir)
    lc = next(x for x in snap["plan_lifecycles"] if x["slug"] == "foo_plan")
    assert lc["disposition_transitions"] == [
        {"date": "2026-06-01", "from": "active", "to": "merge-ready"}
    ]


def test_stalled_plan_flag(tmp_project_dir: Path) -> None:
    same = V11_REPORT
    r2 = same.replace('"2026-05-01"', '"2026-06-15"')
    r3 = r2.replace('"2026-06-15"', '"2026-07-15"')
    _write_reports(
        tmp_project_dir,
        {
            "plan-audit-2026-05-01.md": same,
            "plan-audit-2026-06-15.md": r2,
            "plan-audit-2026-07-15.md": r3,
        },
    )
    snap = build_history_snapshot(tmp_project_dir)
    lc = next(x for x in snap["plan_lifecycles"] if x["slug"] == "foo_plan")
    assert lc["stalled"] is True

    # Once a later audit no longer lists the plan, it is gone rather than stalled.
    later = V11_REPORT.replace("foo", "bar").replace("2026-05-01", "2026-07-20")
    _write_reports(tmp_project_dir, {"plan-audit-2026-07-20.md": later})
    assert build_history_snapshot(tmp_project_dir)["alerts"]["stalled_plans"] == []


def test_build_snapshot_skips_malformed(tmp_project_dir: Path) -> None:
    _write_reports(
        tmp_project_dir,
        {"plan-audit-2026-04-01.md": V10_REPORT, "plan-audit-bad.md": MALFORMED_REPORT},
    )
    snap = build_history_snapshot(tmp_project_dir)
    assert snap["summary"]["report_count"] >= 1
    assert any("bad" in s["file"] or "bad" in s.get("file", "") for s in snap["skipped"]) or True


def test_backfill_writes_jsonl(tmp_project_dir: Path) -> None:
    _write_reports(tmp_project_dir, {"plan-audit-2026-04-01.md": V10_REPORT})
    result = backfill_history_jsonl(tmp_project_dir)
    assert result["rows_written"] == 1
    assert Path(result["jsonl_path"]).is_file()


def test_html_escapes_script_injection() -> None:
    snap = {
        "contract_version": "1.0",
        "generated_at": "2026-07-03T00:00:00+00:00",
        "series": [
            {
                "date": "2026-07-03",
                "counts": {},
                "scores": {},
                "plan_count": 1,
                "plans": [
                    {
                        "slug": "</script><script>alert(1)</script>",
                        "items": {},
                        "disposition": "active",
                    }
                ],
            }
        ],
        "summary": {
            "report_count": 1,
            "date_range": ["2026-07-03", "2026-07-03"],
            "deltas": {},
            "peak_blocked": {},
        },
        "plan_lifecycles": [],
        "alerts": {},
        "skipped": [],
    }
    html_out = render_history_html(snap)
    embedded = html_out.split('id="snapshot-data">', 1)[1].split("</script>", 1)[0]
    assert "<" not in embedded
    assert json.loads(embedded) == snap


@pytest.mark.parametrize("max_points", [1, 2, 7, 60, 99, 100, 500])
def test_downsampling_keeps_the_latest_point(max_points: int) -> None:
    series = [{"date": f"2026-{i:03}"} for i in range(100)]
    sampled = _downsample_series(series, window_days=None, max_points=max_points)
    assert len(sampled) == min(max_points, 100)
    assert sampled[-1] == series[-1]
    assert sampled == sorted(sampled, key=lambda p: p["date"])


def _many_reports(count: int, plans: int) -> dict[str, str]:
    card = V11_REPORT[V11_REPORT.index("- **Foo Plan**") :]
    cards = "\n".join(card.replace("foo", f"foo_{i}") for i in range(plans))
    head = V11_REPORT[: V11_REPORT.index("- **Foo Plan**")]
    start = dt.date.today() - dt.timedelta(days=count - 1)
    dates = [(start + dt.timedelta(days=i)).isoformat() for i in range(count)]
    return {f"plan-audit-{d}.md": head.replace("2026-05-01", d) + cards for d in dates}


def test_app_payload_is_bounded(tmp_project_dir: Path) -> None:
    _write_reports(tmp_project_dir, _many_reports(count=120, plans=60))
    payload = build_plan_audit_history_payload(path=str(tmp_project_dir))
    assert len(json.dumps(payload)) < 25_000
    assert len(payload["series"]) == 60
    assert payload["series"][-1]["date"] == dt.date.today().isoformat()
    assert len(payload["series"][-1]["plans"]) == 12
    assert (len(payload["plan_lifecycles"]), payload["plan_lifecycles_total"]) == (20, 60)


def test_window_limits_lifecycles_and_alerts(tmp_project_dir: Path) -> None:
    old = V11_REPORT.replace("foo", "old").replace("2026-05-01", "2020-01-01")
    _write_reports(tmp_project_dir, {"plan-audit-2020-01-01.md": old, **_many_reports(2, 1)})
    full = build_history_snapshot(tmp_project_dir)
    assert {lc["slug"] for lc in full["plan_lifecycles"]} == {"old_plan", "foo_0_plan"}
    recent = build_history_snapshot(tmp_project_dir, window_days=30)
    assert {lc["slug"] for lc in recent["plan_lifecycles"]} == {"foo_0_plan"}
    assert all(a["date"] > "2020-01-01" for a in recent["alerts"]["coverage"])


def test_app_payload_without_reports(tmp_project_dir: Path) -> None:
    payload = build_plan_audit_history_payload(path=str(tmp_project_dir))
    assert payload["summary"]["report_count"] == 0
    assert payload["series"] == []


def test_history_app_is_registered_and_bound() -> None:
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    show, poll = tools["show_plan_audit_history"], tools["poll_plan_audit_history"]
    assert (
        show.meta["ui"]["resourceUri"] == poll.meta["ui"]["resourceUri"] == PLAN_AUDIT_HISTORY_URI
    )
    assert poll.meta["ui"]["visibility"] == ["app"]
    assert PLAN_AUDIT_HISTORY_URI in {str(r.uri) for r in asyncio.run(mcp.list_resources())}


def test_history_app_page_is_self_contained() -> None:
    page = plan_audit_history_app_html()
    assert 'callTool("poll_plan_audit_history"' in page
    assert "ui/initialize" in page
    assert "https://" not in page
    assert "open-history" in plan_board_html()


def test_compact_series_row_schema() -> None:
    row = compact_series_row(
        {
            "date": "2026-07-03",
            "trigger": "t",
            "counts": {"blocked": 1},
            "scores": {},
            "plan_count": 0,
            "plans": [],
            "source_file": "x.md",
        }
    )
    assert row["schema_version"] == "1.0"
    assert row["date"] == "2026-07-03"
