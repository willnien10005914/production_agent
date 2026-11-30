"""Idempotent, validated batch ingestion (spec sections 6, 7, 12).

Contract:
  * An event is ACKed ("accepted" or "duplicates") only after the transaction
    containing it has been COMMITted to disk.
  * Invalid events are rejected with an explicit reason and never stored.
  * Repeated event_id never creates a second test_results row.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from app.database.connection import get_conn
from app.utils import parse_time, to_iso, utc_now

log = logging.getLogger(__name__)

VALID_RESULTS = {"PASS", "FAIL", "ERROR", "SKIP"}
MAX_BATCH = 1000


class ValidationError(ValueError):
    pass


def _opt_int(raw: dict, key: str, minimum: int = 0) -> int | None:
    v = raw.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int):
        raise ValidationError(f"{key} must be an integer or null")
    if v < minimum:
        raise ValidationError(f"{key} must be >= {minimum}")
    return v


def _opt_float(raw: dict, key: str) -> float | None:
    v = raw.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValidationError(f"{key} must be a number or null")
    if v != v or v in (float("inf"), float("-inf")):
        raise ValidationError(f"{key} must be finite")
    return float(v)


def _opt_str(raw: dict, key: str) -> str | None:
    v = raw.get(key)
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValidationError(f"{key} must be a string or null")
    return v


def _req_str(raw: dict, key: str) -> str:
    v = raw.get(key)
    if not isinstance(v, str) or not v.strip():
        raise ValidationError(f"{key} is required and must be a non-empty string")
    return v.strip()


def normalize_event(raw: Any, envelope: dict) -> dict:
    """Validate one event and return the normalized row. Raises ValidationError."""
    if not isinstance(raw, dict):
        raise ValidationError("event must be an object")
    merged = dict(raw)
    for k in ("station_id", "fixture_id"):
        if not merged.get(k):
            merged[k] = envelope.get(k)
    result = _req_str(merged, "result").upper()
    if result not in VALID_RESULTS:
        raise ValidationError(f"result must be one of {sorted(VALID_RESULTS)}")
    try:
        event_time = to_iso(parse_time(merged.get("event_time")))
    except ValueError as exc:
        raise ValidationError(f"event_time: {exc}") from exc
    return {
        "event_id": _req_str(merged, "event_id"),
        "event_time": event_time,
        "station_id": _req_str(merged, "station_id"),
        "fixture_id": _req_str(merged, "fixture_id"),
        "serial_number": _req_str(merged, "serial_number"),
        "panel_id": _opt_str(merged, "panel_id"),
        "board_position": _opt_int(merged, "board_position", 1),
        "fixture_channel": _opt_int(merged, "fixture_channel", 0),
        "test_item": _req_str(merged, "test_item"),
        "result": result,
        "error_code": _opt_str(merged, "error_code"),
        "measured_value": _opt_float(merged, "measured_value"),
        "unit": _opt_str(merged, "unit"),
        "test_program": _opt_str(merged, "test_program"),
        "test_program_version": _opt_str(merged, "test_program_version"),
        "raw_log_reference": _opt_str(merged, "raw_log_reference"),
    }


def ingest_batch(db_path: str, payload: Any) -> dict:
    """Ingest a batch. Returns per-event acknowledgements.

    Raises ValidationError for an invalid envelope, sqlite3.Error if persistence
    fails (caller must then NOT acknowledge anything -> HTTP 5xx).
    """
    if not isinstance(payload, dict):
        raise ValidationError("payload must be an object")
    collector_id = _req_str(payload, "collector_id")
    events = payload.get("events")
    if not isinstance(events, list):
        raise ValidationError("events must be a list")
    if len(events) > MAX_BATCH:
        raise ValidationError(f"batch too large (max {MAX_BATCH})")

    envelope = {"station_id": payload.get("station_id"), "fixture_id": payload.get("fixture_id")}
    now = to_iso(utc_now())
    accepted: list[str] = []
    duplicates: list[str] = []
    rejected: list[dict] = []

    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for idx, raw in enumerate(events):
                try:
                    row = normalize_event(raw, envelope)
                except ValidationError as exc:
                    eid = raw.get("event_id") if isinstance(raw, dict) else None
                    rejected.append({"event_id": eid, "index": idx, "reason": str(exc)})
                    log.warning("rejected event idx=%s reason=%s", idx, exc)
                    continue
                try:
                    conn.execute(
                        "INSERT INTO ingestion_events(event_id, collector_id, received_at, event_time,"
                        " payload_json, processing_status) VALUES (?,?,?,?,?,'processed')",
                        (row["event_id"], collector_id, now, row["event_time"], json.dumps(raw, default=str)),
                    )
                except sqlite3.IntegrityError:
                    duplicates.append(row["event_id"])
                    continue
                cols = list(row.keys())
                conn.execute(
                    f"INSERT INTO test_results({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [row[c] for c in cols],
                )
                accepted.append(row["event_id"])
            conn.execute(
                "INSERT INTO collector_status(collector_id, station_id, fixture_id, last_seen, last_upload,"
                " events_accepted_total) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(collector_id) DO UPDATE SET station_id=excluded.station_id,"
                " fixture_id=excluded.fixture_id, last_seen=excluded.last_seen,"
                " last_upload=CASE WHEN ? > 0 THEN excluded.last_upload ELSE collector_status.last_upload END,"
                " events_accepted_total=collector_status.events_accepted_total + ?",
                (collector_id, envelope["station_id"], envelope["fixture_id"], now,
                 now if accepted else None, len(accepted), len(accepted), len(accepted)),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected, "server_time": now}
