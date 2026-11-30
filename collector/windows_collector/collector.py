"""Fixture-PC collector (stdlib only; Python 3.8+ is enough).

Guarantees (spec section 6):
  * Incremental reading with persisted byte offsets (no 'tail last N lines').
  * Rotation / truncation detection (size < offset, or first-bytes fingerprint changed).
  * Durable local SQLite queue; offsets and queued events are committed in ONE transaction.
  * Deterministic event_id (uuid5 of collector/file/offset/line-hash) => re-reads never duplicate.
  * Batch upload, exponential backoff, per-event ACK: rows leave the queue only when the server
    answers accepted/duplicate. Rejected rows move to a dead-letter table with the reason.

Run:  python -m collector.windows_collector.collector --config collector_config.json [--once]
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import logging
import os
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
from typing import Callable

from collector.windows_collector.parsers import PARSERS

log = logging.getLogger("collector")
NS = uuid.UUID("6f1d5c0e-2a9b-4c55-9a53-0c1f0a7b9e11")
FINGERPRINT_BYTES = 256

SendFn = Callable[[dict], dict]


class Collector:
    def __init__(self, cfg: dict, send: SendFn | None = None):
        self.cfg = cfg
        self.collector_id = cfg["collector_id"]
        self.station_id = cfg["station_id"]
        self.fixture_id = cfg["fixture_id"]
        self.batch_size = int(cfg.get("batch_size", 200))
        self.parser = PARSERS[cfg.get("parser", "pipe_kv")]()
        self.send = send or self._http_send
        os.makedirs(os.path.dirname(cfg["state_db"]) or ".", exist_ok=True)
        self.db = sqlite3.connect(cfg["state_db"])
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS file_state(path TEXT PRIMARY KEY, offset INTEGER NOT NULL, fingerprint TEXT);
            CREATE TABLE IF NOT EXISTS queue(event_id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                created_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS dead_letter(event_id TEXT, payload TEXT, reason TEXT, at REAL);
            CREATE TABLE IF NOT EXISTS health(k TEXT PRIMARY KEY, v TEXT);
            """
        )
        self.db.commit()

    # ---------- reading ----------
    @staticmethod
    def _make_fp(path: str, consumed: int) -> str:
        """Fingerprint = hash of the first min(consumed, 256) bytes, stored with its length so it
        stays valid while the file grows."""
        n = min(consumed, FINGERPRINT_BYTES)
        with open(path, "rb") as f:
            return f"{n}:{hashlib.sha1(f.read(n)).hexdigest()}"

    @staticmethod
    def _fp_matches(path: str, fp: str) -> bool:
        n_str, h = fp.split(":", 1)
        with open(path, "rb") as f:
            return hashlib.sha1(f.read(int(n_str))).hexdigest() == h

    def scan_file(self, path: str) -> int:
        """Read new complete lines of one file into the queue. Returns number of events queued."""
        size = os.path.getsize(path)
        row = self.db.execute("SELECT offset, fingerprint FROM file_state WHERE path=?", (path,)).fetchone()
        offset = row[0] if row else 0
        if row and (size < offset or (row[1] and not self._fp_matches(path, row[1]))):
            log.warning("rotation/truncation detected for %s; restarting from 0", path)
            offset = 0
        if size == offset:
            return 0
        queued = skipped = 0
        name = os.path.basename(path)
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
        pos = offset
        events = []
        # only consume COMPLETE lines (ending in \n); a partial last line is re-read next scan
        end = data.rfind(b"\n")
        if end == -1:
            return 0
        for raw in data[: end + 1].splitlines(keepends=True):
            line_offset = pos
            pos += len(raw)
            text = raw.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            ev = self.parser.parse_line(text, name)
            if ev is None:
                skipped += 1
                continue
            ev["event_id"] = str(uuid.uuid5(NS, f"{self.collector_id}|{name}|{line_offset}|{hashlib.sha1(raw).hexdigest()}"))
            events.append(ev)
        with self.db:  # single transaction: queue rows + new offset
            for ev in events:
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO queue(event_id, payload, created_at) VALUES (?,?,?)",
                    (ev["event_id"], json.dumps(ev), time.time()),
                )
                queued += cur.rowcount
            self.db.execute(
                "INSERT INTO file_state(path, offset, fingerprint) VALUES (?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET offset=excluded.offset, fingerprint=excluded.fingerprint",
                (path, pos, self._make_fp(path, pos)),
            )
        if skipped:
            log.info("%s: %d unparseable line(s) skipped", name, skipped)
        return queued

    def scan(self) -> int:
        total = 0
        for pattern in self.cfg["log_globs"]:
            for path in sorted(glob.glob(pattern)):
                try:
                    total += self.scan_file(path)
                except OSError as exc:
                    log.error("cannot read %s: %s", path, exc)
        return total

    # ---------- uploading ----------
    def _http_send(self, payload: dict) -> dict:
        req = urllib.request.Request(
            self.cfg["endpoint"].rstrip("/") + "/api/v1/events/batch",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-API-Key": self.cfg.get("api_key", "")},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=float(self.cfg.get("http_timeout_s", 15))) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def queue_depth(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM queue").fetchone()[0]

    def upload_once(self) -> int:
        """Upload one batch. Returns number of events removed from the queue. Raises on transport failure."""
        rows = self.db.execute(
            "SELECT event_id, payload FROM queue ORDER BY created_at, rowid LIMIT ?", (self.batch_size,)
        ).fetchall()
        if not rows:
            return 0
        payload = {
            "collector_id": self.collector_id, "station_id": self.station_id, "fixture_id": self.fixture_id,
            "events": [json.loads(p) for _, p in rows],
        }
        resp = self.send(payload)  # transport errors propagate -> caller backs off, queue untouched
        ack = set(resp.get("accepted", [])) | set(resp.get("duplicates", []))
        rejected = {r.get("event_id"): r.get("reason", "") for r in resp.get("rejected", []) if r.get("event_id")}
        removed = 0
        with self.db:
            for eid, p in rows:
                if eid in ack:
                    self.db.execute("DELETE FROM queue WHERE event_id=?", (eid,))
                    removed += 1
                elif eid in rejected:
                    self.db.execute("INSERT INTO dead_letter VALUES (?,?,?,?)", (eid, p, rejected[eid], time.time()))
                    self.db.execute("DELETE FROM queue WHERE event_id=?", (eid,))
                    log.error("event %s rejected by server: %s", eid, rejected[eid])
                    removed += 1
                else:
                    self.db.execute("UPDATE queue SET attempts=attempts+1 WHERE event_id=?", (eid,))
            self.db.execute("INSERT OR REPLACE INTO health VALUES ('last_upload', ?)", (str(time.time()),))
        return removed

    def drain(self, max_backoff_s: float = 60.0, sleep: Callable[[float], None] = time.sleep,
              max_attempts: int | None = None) -> bool:
        """Upload until the queue is empty. Exponential backoff on failure. Returns True if drained."""
        delay, attempts = 1.0, 0
        while self.queue_depth() > 0:
            try:
                n = self.upload_once()
                delay, attempts = 1.0, 0
                if n == 0:  # nothing ACKed -> avoid hot loop
                    sleep(delay)
                    attempts += 1
            except (urllib.error.URLError, OSError, ValueError) as exc:
                attempts += 1
                log.warning("upload failed (%s); retry in %.0fs", exc, delay)
                sleep(delay)
                delay = min(delay * 2, max_backoff_s)
            if max_attempts is not None and attempts >= max_attempts:
                return False
        return True

    def run_forever(self) -> None:
        interval = float(self.cfg.get("scan_interval_s", 2))
        while True:
            self.scan()
            self.drain(max_attempts=5)
            time.sleep(interval)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--once", action="store_true", help="scan + drain once, then exit")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open(args.config, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    c = Collector(cfg)
    if args.once:
        c.scan()
        ok = c.drain(max_attempts=5)
        raise SystemExit(0 if ok else 1)
    c.run_forever()


if __name__ == "__main__":
    main()
