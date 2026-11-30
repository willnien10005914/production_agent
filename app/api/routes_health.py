from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request

from app.database.connection import current_version, get_conn
from app.services import system_info
from app.utils import to_iso, utc_now

router = APIRouter(prefix="/api/v1/health", tags=["health"])


@router.get("")
def health(request: Request):
    s = request.app.state.settings
    with get_conn(s.db_path) as c:
        v = current_version(c)
    return {"status": "ok", "schema_version": v, "time": to_iso(utc_now()), "system": system_info.snapshot()}


@router.get("/llm")
async def health_llm(request: Request):
    return await asyncio.to_thread(request.app.state.llm.health)
