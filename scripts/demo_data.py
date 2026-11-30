"""Seed SYNTHETIC demo data through the real ingestion path.

All demo events use collector_id='demo-generator' so the dashboard labels them as DEMO.
Injected scenarios (so the agent has something to find):
  * FIX-001 channel 3 repeatedly fails Voltage_Test/VOLTAGE_HIGH in the last ~3h
  * one panel fails Short_Test on positions 2,5,7 (multi-up pattern)
  * a 'known_issue' fixture-history record that matches the channel-3 signature
Also writes data/demo/sample_test.log in the collector's sample format.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
import uuid
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import load_settings  # noqa: E402
from app.database.connection import get_conn, migrate  # noqa: E402
from app.services.ingestion_service import ingest_batch  # noqa: E402
from app.utils import to_iso, utc_now  # noqa: E402

ITEMS = ["Voltage_Test", "Short_Test", "Open_Test", "Resistance_Test"]


def generate(panels: int, hours: float, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    now = utc_now()
    out: list[dict] = []
    per_panel_gap = timedelta(hours=hours) / panels
    for p in range(panels):
        t0 = now - timedelta(hours=hours) + per_panel_gap * p
        panel = f"PANEL-{p + 1:04d}"
        recent = (now - t0) < timedelta(hours=3)
        multiup_panel = p == panels // 2
        for pos in range(1, 9):
            sn = f"BOARD-{p + 1:04d}-{pos}"
            for i, item in enumerate(ITEMS):
                res, code, val = "PASS", None, round(rng.uniform(4.9, 5.1), 3)
                if rng.random() < 0.004:
                    res, code = "FAIL", "RANDOM_FAIL"
                if recent and pos == 3 and item == "Voltage_Test" and rng.random() < 0.7:
                    res, code, val = "FAIL", "VOLTAGE_HIGH", round(rng.uniform(5.2, 5.4), 3)
                if multiup_panel and pos in (2, 5, 7) and item == "Short_Test":
                    res, code = "FAIL", "SHORT_DETECTED"
                out.append({
                    "event_id": str(uuid.uuid4()),
                    "event_time": to_iso(t0 + timedelta(seconds=pos * 4 + i)),
                    "serial_number": sn, "panel_id": panel, "board_position": pos, "fixture_channel": pos,
                    "test_item": item, "result": res, "error_code": code, "measured_value": val,
                    "unit": "V", "test_program": "ICT_Program_A", "test_program_version": "1.2.0",
                    "raw_log_reference": "demo-log-1",
                })
    return out


def seed(db_path: str, panels: int = 60, hours: float = 8.0) -> dict:
    migrate(db_path)
    events = generate(panels, hours)
    acc = 0
    for i in range(0, len(events), 500):
        r = ingest_batch(db_path, {"collector_id": "demo-generator", "station_id": "ICT-01",
                                   "fixture_id": "FIX-001", "events": events[i:i + 500]})
        acc += len(r["accepted"])
    now = utc_now()
    with get_conn(db_path) as conn:
        with conn:
            conn.execute("DELETE FROM fixture_history WHERE owner='demo-generator'")
            conn.execute("DELETE FROM fixture_channel_map WHERE fixture_id='FIX-001'")
            conn.execute(
                "INSERT INTO fixture_history(fixture_id,event_time,event_type,description,work_order,owner)"
                " VALUES ('FIX-001',?, 'known_issue','Probe wear on channel 3 causes VOLTAGE_HIGH on Voltage_Test','WO-DEMO-001','demo-generator')",
                (to_iso(now - timedelta(days=20)),))
            conn.execute(
                "INSERT INTO fixture_history(fixture_id,event_time,event_type,description,work_order,owner)"
                " VALUES ('FIX-001',?, 'maintenance','Replaced probes on channels 1-2','WO-DEMO-002','demo-generator')",
                (to_iso(now - timedelta(days=5)),))
            for pos in range(1, 9):  # explicit 1:1 mapping for the DEMO fixture
                conn.execute("INSERT INTO fixture_channel_map VALUES ('FIX-001',?,?)", (pos, pos))
    return {"events_generated": len(events), "accepted": acc}


def write_sample_log(path: str, lines: int = 40) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    now = utc_now().astimezone()
    with open(path, "w", encoding="utf-8") as f:
        for i in range(lines):
            ts = (now - timedelta(seconds=lines - i)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            pos = i % 8 + 1
            bad = pos == 3 and i % 3 == 0
            f.write(f"{ts} | SN=SAMPLE-{i // 8:04d}-{pos} | PANEL=SAMPLE-PANEL-{i // 8:04d} | POS={pos} | CH={pos} |"
                    f" ITEM=Voltage_Test | RESULT={'FAIL' if bad else 'PASS'} | CODE={'VOLTAGE_HIGH' if bad else ''} |"
                    f" VALUE={5.25 if bad else 5.01} | UNIT=V | PROG=ICT_Program_A | VER=1.2.0\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--panels", type=int, default=60)
    ap.add_argument("--hours", type=float, default=8.0)
    a = ap.parse_args()
    s = load_settings()
    print(seed(s.db_path, a.panels, a.hours))
    write_sample_log(os.path.join(os.path.dirname(s.db_path), "demo", "sample_test.log"))
    print("Synthetic DEMO data loaded (collector_id=demo-generator). Not real factory data.")
