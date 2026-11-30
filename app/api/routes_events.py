from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import require_key
from app.services.ingestion_service import ValidationError, ingest_batch

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/events", tags=["ingestion"], dependencies=[Depends(require_key)])


@router.post("/batch")
async def events_batch(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(400, "body must be valid JSON")
    try:
        return ingest_batch(request.app.state.settings.db_path, payload)
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    except sqlite3.Error as exc:
        # Nothing was committed -> nothing is acknowledged -> collector keeps the events and retries.
        log.error("persistence failure, NOT acknowledging batch: %s", exc)
        raise HTTPException(503, "database unavailable; events not acknowledged")
