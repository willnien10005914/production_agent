"""Read-only, narrowly scoped, typed tools. NO generic SQL tool exists (spec section 9).

Every tool: parameterized SQL only, bounded rows, DB deadline, returns plain JSON-able dict.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from app.database.connection import get_conn
from app.services import analytics_service as an
from app.services import rule_engine as re_
from app.utils import parse_time, to_iso
from datetime import timedelta


@dataclass
class ToolContext:
    db_path: str
    rules_cfg: dict
    max_rows: int = 50000
    tool_timeout_s: float = 10.0


def _with_deadline(conn, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    # progress handler returning non-zero aborts the running SQL statement
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)


def _check(start: str, end: str) -> None:
    """Reject naive / malformed timestamps before touching the DB."""
    parse_time(start)
    parse_time(end)


def get_test_summary(ctx: ToolContext, start: str, end: str, station_id: str | None = None) -> dict:
    _check(start, end)
    with get_conn(ctx.db_path) as conn:
        _with_deadline(conn, ctx.tool_timeout_s)
        rows, trunc = an.fetch_results(conn, start, end, station_id, limit=ctx.max_rows)
    return an.summary(rows, start, end, station_id, trunc)


def get_failure_distribution(ctx: ToolContext, start: str, end: str, by: str = "test_item",
                             station_id: str | None = None, test_item: str | None = None) -> dict:
    _check(start, end)
    with get_conn(ctx.db_path) as conn:
        _with_deadline(conn, ctx.tool_timeout_s)
        rows, _ = an.fetch_results(conn, start, end, station_id, limit=ctx.max_rows)
    return an.failure_distribution(rows, by, test_item)


def get_failure_trend(ctx: ToolContext, start: str, end: str, station_id: str | None = None) -> dict:
    _check(start, end)
    with get_conn(ctx.db_path) as conn:
        _with_deadline(conn, ctx.tool_timeout_s)
        rows, _ = an.fetch_results(conn, start, end, station_id, limit=ctx.max_rows)
    return {"hourly": an.failure_trend(rows)}


def get_multiup_failures(ctx: ToolContext, start: str, end: str, station_id: str | None = None,
                         panel_id: str | None = None) -> dict:
    _check(start, end)
    with get_conn(ctx.db_path) as conn:
        _with_deadline(conn, ctx.tool_timeout_s)
        rows, _ = an.fetch_results(conn, start, end, station_id, panel_id, limit=ctx.max_rows)
        return an.multiup_failures(conn, rows)


def get_fixture_history(ctx: ToolContext, start: str, end: str, fixture_id: str | None = None,
                        lookback_days: int = 90, limit: int = 50) -> dict:
    _check(start, end)
    lb = to_iso(parse_time(start) - timedelta(days=lookback_days))
    with get_conn(ctx.db_path) as conn:
        _with_deadline(conn, ctx.tool_timeout_s)
        if fixture_id:
            rows = conn.execute(
                "SELECT * FROM fixture_history WHERE fixture_id = ? AND event_time >= ? AND event_time < ?"
                " ORDER BY event_time DESC LIMIT ?", (fixture_id, lb, end, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM fixture_history WHERE fixture_id IN ("
                " SELECT DISTINCT fixture_id FROM test_results WHERE event_time >= ? AND event_time < ?)"
                " AND event_time >= ? AND event_time < ? ORDER BY event_time DESC LIMIT ?",
                (start, end, lb, end, limit)).fetchall()
    return {"records": [{"evidence_id": f"FH:{r['id']}", **{k: r[k] for k in
            ("fixture_id", "event_time", "event_type", "description", "work_order", "owner")}} for r in rows]}


def get_rule_alerts(ctx: ToolContext, start: str, end: str, station_id: str | None = None) -> dict:
    _check(start, end)
    with get_conn(ctx.db_path) as conn:
        _with_deadline(conn, ctx.tool_timeout_s)
        rows, _ = an.fetch_results(conn, start, end, station_id, limit=ctx.max_rows)
        alerts = re_.evaluate(conn, rows, start, end, ctx.rules_cfg)
    return {"alerts": alerts, "risk": re_.risk_assessment(alerts), "rules_version": ctx.rules_cfg.get("version")}


def inspect_temp_fct_logs(
    ctx: ToolContext,
    query: str | None = None,
    temp_dir: str | None = None,
    attachments: list | None = None,
) -> dict:
    """RAG retrieval over temp/ and/or chat-uploaded FCT JSON (step_identifier vs limits)."""
    from app.tools.temp_fct_rag import inspect_temp_fct_logs as _inspect

    return _inspect(ctx, query=query, temp_dir=temp_dir, attachments=attachments)


# Allowlist registry. The controller only ever calls tools from here, and only those
# permitted for the task type (see app/agent/policies.py).
TOOLS: dict[str, Callable[..., dict]] = {
    "get_test_summary": get_test_summary,
    "get_failure_distribution": get_failure_distribution,
    "get_failure_trend": get_failure_trend,
    "get_multiup_failures": get_multiup_failures,
    "get_fixture_history": get_fixture_history,
    "get_rule_alerts": get_rule_alerts,
    "inspect_temp_fct_logs": inspect_temp_fct_logs,
}
