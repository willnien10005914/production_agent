"""SQLite access: WAL, foreign keys, versioned migrations (spec section 7)."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from typing import Iterator

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
CREATE TABLE ingestion_events (
    event_id TEXT PRIMARY KEY,
    collector_id TEXT NOT NULL,
    received_at TEXT NOT NULL,
    event_time TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    processing_status TEXT NOT NULL,
    error_message TEXT
);
CREATE TABLE test_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE REFERENCES ingestion_events(event_id),
    event_time TEXT NOT NULL,
    station_id TEXT NOT NULL,
    fixture_id TEXT NOT NULL,
    serial_number TEXT NOT NULL,
    panel_id TEXT,
    board_position INTEGER,
    fixture_channel INTEGER,
    test_item TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('PASS','FAIL','ERROR','SKIP')),
    error_code TEXT,
    measured_value REAL,
    unit TEXT,
    test_program TEXT,
    test_program_version TEXT,
    raw_log_reference TEXT
);
CREATE INDEX idx_tr_time ON test_results(event_time);
CREATE INDEX idx_tr_station_time ON test_results(station_id, event_time);
CREATE INDEX idx_tr_panel ON test_results(panel_id);
CREATE INDEX idx_tr_serial ON test_results(serial_number);
CREATE TABLE fixture_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fixture_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    event_type TEXT NOT NULL,
    description TEXT NOT NULL,
    work_order TEXT,
    owner TEXT
);
CREATE INDEX idx_fh_fixture ON fixture_history(fixture_id, event_time);
CREATE TABLE fixture_channel_map (
    fixture_id TEXT NOT NULL,
    board_position INTEGER NOT NULL,
    fixture_channel INTEGER NOT NULL,
    PRIMARY KEY (fixture_id, board_position)
);
CREATE TABLE collector_status (
    collector_id TEXT PRIMARY KEY,
    station_id TEXT,
    fixture_id TEXT,
    last_seen TEXT NOT NULL,
    last_upload TEXT,
    events_accepted_total INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE agent_tasks (
    task_id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    requested_by TEXT,
    request_text TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    error_message TEXT
);
CREATE TABLE analysis_records (
    analysis_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(task_id),
    summary TEXT,
    structured_result_json TEXT NOT NULL,
    model_name TEXT,
    model_version TEXT,
    prompt_version TEXT,
    created_at TEXT NOT NULL,
    engineer_review_status TEXT NOT NULL DEFAULT 'pending',
    confirmed_root_cause TEXT
);
CREATE TABLE tool_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    input_json TEXT,
    output_reference TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL
);
CREATE INDEX idx_audit_task ON tool_audit(task_id);
""",
    ),
]


def connect(db_path: str, busy_timeout_s: float = 10.0) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=busy_timeout_s)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # FULL: an event is ACKed to the collector only after it is durably on disk (spec 12).
    conn.execute("PRAGMA synchronous=FULL")
    return conn


@contextmanager
def get_conn(db_path: str) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()


def current_version(conn: sqlite3.Connection) -> int:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT)")
    row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return int(row["v"] or 0)


def migrate(db_path: str) -> int:
    """Apply pending migrations in order. Returns the resulting schema version."""
    from app.utils import to_iso, utc_now

    with get_conn(db_path) as conn:
        cur = current_version(conn)
        for version, sql in MIGRATIONS:
            if version <= cur:
                continue
            conn.executescript("BEGIN;\n" + sql + "\nCOMMIT;")
            conn.execute(
                "INSERT INTO schema_version(version, applied_at) VALUES (?,?)",
                (version, to_iso(utc_now())),
            )
            conn.commit()
            cur = version
        return cur
