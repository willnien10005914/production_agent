from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.deps import require_key
from app.database.connection import get_conn
from app.services import analytics_service as an
from app.services import rule_engine as re_
from app.services import system_info
from app.utils import parse_time, to_iso, utc_now

router = APIRouter(prefix="/api/v1", tags=["production"], dependencies=[Depends(require_key)])


def _window(hours: float, start: str | None, end: str | None) -> tuple[str, str]:
    try:
        if start and end:
            s, e = parse_time(start), parse_time(end)
        else:
            e = utc_now() + timedelta(seconds=1)
            s = e - timedelta(hours=hours)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if s >= e:
        raise HTTPException(400, "start must be before end")
    return to_iso(s), to_iso(e)


def _dashboard(request: Request, s: str, e: str, station_id: str | None) -> dict:
    st = request.app.state.settings
    cfg = request.app.state.controller.rules_cfg
    with get_conn(st.db_path) as c:
        rows, trunc = an.fetch_results(c, s, e, station_id, limit=st.max_rows)
        alerts = re_.evaluate(c, rows, s, e, cfg)
        collectors = [dict(r) for r in c.execute("SELECT * FROM collector_status ORDER BY collector_id")]
        demo = c.execute("SELECT COUNT(*) FROM ingestion_events WHERE collector_id LIKE 'demo-%'").fetchone()[0] > 0
        real = c.execute("SELECT COUNT(*) FROM ingestion_events WHERE collector_id NOT LIKE 'demo-%'").fetchone()[0] > 0
    now = utc_now()
    for col in collectors:
        age = (now - parse_time(col["last_seen"])).total_seconds()
        col["seconds_since_seen"] = int(age)
        col["status"] = "online" if age < 300 else "offline"
    return {
        "window": {"start": s, "end": e}, "station_id": station_id,
        "summary": an.summary(rows, s, e, station_id, trunc),
        "by_test_item": an.failure_distribution(rows, "test_item"),
        "by_board_position": an.failure_distribution(rows, "board_position"),
        "by_fixture_channel": an.failure_distribution(rows, "fixture_channel"),
        "trend": an.failure_trend(rows),
        "alerts": alerts, "risk": re_.risk_assessment(alerts), "rules_version": cfg.get("version"),
        "collectors": collectors, "contains_demo_data": demo, "contains_real_data": real,
        "system": system_info.snapshot(),
    }


@router.get("/production/summary")
def production_summary(request: Request, hours: float = Query(24, gt=0, le=744), start: str | None = None,
                       end: str | None = None, station_id: str | None = None):
    s, e = _window(hours, start, end)
    st = request.app.state.settings
    with get_conn(st.db_path) as c:
        rows, trunc = an.fetch_results(c, s, e, station_id, limit=st.max_rows)
    return an.summary(rows, s, e, station_id, trunc)


@router.get("/dashboard")
async def dashboard(request: Request, hours: float = Query(24, gt=0, le=744), station_id: str | None = None):
    s, e = _window(hours, None, None)
    return await asyncio.to_thread(_dashboard, request, s, e, station_id)


@router.get("/alerts")
def alerts(request: Request, hours: float = Query(24, gt=0, le=744), station_id: str | None = None):
    s, e = _window(hours, None, None)
    st = request.app.state.settings
    with get_conn(st.db_path) as c:
        rows, _ = an.fetch_results(c, s, e, station_id, limit=st.max_rows)
        al = re_.evaluate(c, rows, s, e, request.app.state.controller.rules_cfg)
    return {"window": {"start": s, "end": e}, "alerts": al, "risk": re_.risk_assessment(al)}
