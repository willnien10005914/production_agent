"""Simulate XU6 six-board manufacturing sandbox from TRD stations + temp/ FCT logs.

Flow per board (production order):
  SMT1 date → synthetic SMT gate events
  SMT2 date → second SMT / line-move window (optional)
  BFT      → replay/mutate real customer-fixture FCT JSON into test_results events

All sandbox rows use collector_id='sandbox-xu6' so the dashboard can distinguish them.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.database.connection import get_conn, migrate
from app.services.ingestion_service import ingest_batch
from app.utils import to_iso

ROOT = Path(__file__).resolve().parents[2]
ORDER_PATH = Path(__file__).with_name("xu6_production_order.json")
DEFAULT_TEMP = ROOT / "temp"
COLLECTOR_ID = "sandbox-xu6"


def _parse_md(md: str | None, year: int) -> datetime | None:
    if not md:
        return None
    month, day = md.split("/")
    return datetime(year, int(month), int(day), 8, 0, 0, tzinfo=timezone.utc)


def _eid(*parts: str) -> str:
    raw = "|".join(parts)
    return "sbx-" + hashlib.sha1(raw.encode()).hexdigest()[:24]


def load_order(path: Path | None = None) -> dict:
    return json.loads((path or ORDER_PATH).read_text(encoding="utf-8"))


def format_trd_station_plan(order: dict | None = None) -> str:
    """Human-readable TRD → simulated test-station flow for the six boards."""
    order = order or load_order()
    stations = order.get("stations_from_trd") or {}
    lines: list[str] = []
    lines.append(f"XU6 manufacturing sandbox  (TRD: {order.get('trd_reference', 'n/a')})")
    lines.append("Test stations from TRD:")
    for name, info in stations.items():
        items = ", ".join(info.get("test_items") or [])
        lines.append(f"  • {name}: {info.get('function')}  [{items}]")
        if info.get("criteria"):
            lines.append(f"      criteria: {info['criteria']}")
    lines.append("Production order → simulated path per board:")
    lines.append(
        f"  {'Item':<28} {'Line':<6} {'SMT1':<7} {'SMT2':<7}  flow"
    )
    for b in order.get("boards") or []:
        line = b.get("line") or "-"
        smt1 = b.get("smt1") or "-"
        smt2 = b.get("smt2") or "-"
        flow = f"{b.get('station_id_smt')} → {b.get('station_id_bft')}"
        note = ""
        if b.get("line_after_smt2"):
            note = f"  (換線 {line}→{b['line_after_smt2']} on SMT2)"
        tmpl = (b.get("fct_templates") or {})
        src = tmpl.get("pass") or tmpl.get("fail") or tmpl.get("synthetic_program") or "synthetic"
        lines.append(
            f"  {b['item']:<28} {line:<6} {smt1:<7} {smt2:<7}  {flow}{note}"
        )
        lines.append(f"  {'':28} {'':6} {'':7} {'':7}  BFT template: {src}")
    lines.append("Collector label: sandbox-xu6 (dashboard marks as sandbox, not live MES).")
    return "\n".join(lines)


def _load_fct(temp_dir: Path, name: str | None) -> dict | None:
    if not name:
        return None
    p = temp_dir / name
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def fct_steps(doc: dict) -> list[dict]:
    """Flatten FCT result_submissions into measurement rows."""
    rows: list[dict] = []
    for sub in (doc.get("results") or {}).get("result_submissions") or []:
        param = sub.get("test_param") or {}
        name = param.get("param_name") or sub.get("step_identifier") or "step"
        step = sub.get("step_identifier") or "step"
        rows.append(
            {
                "test_item": f"{step}.{name}",
                "step": step,
                "param": name,
                "passed": bool(sub.get("passed")),
                "value": sub.get("value"),
                "unit": param.get("units") or "",
                "lower": param.get("lower_limit"),
                "upper": param.get("upper_limit"),
                "reject_action": param.get("reject_action"),
            }
        )
    return rows


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)) and v == v and v not in (float("inf"), float("-inf")):
        return float(v)
    return None


def _smt_events(
    board: dict,
    when: datetime,
    serial: str,
    panel: str,
    pos: int,
    stage: str,
    rng: random.Random,
    fail_rate: float,
) -> list[dict]:
    station = board["station_id_smt"]
    fixture = board["fixture_id"]
    line = board.get("line_after_smt2") if stage == "SMT2" and board.get("line_after_smt2") else board.get("line") or "NOLINE"
    events: list[dict] = []
    for i, item in enumerate(["SPI_Paste", "AOI_Placement", "AOI_Solder"]):
        bad = rng.random() < fail_rate
        t = when + timedelta(minutes=i * 3 + rng.randint(0, 2))
        code = None
        val = round(rng.uniform(0.95, 1.05), 3)
        if bad:
            code = f"{item}_NG"
            val = round(rng.uniform(0.2, 0.6), 3)
        events.append(
            {
                "event_id": _eid(board["item"], serial, stage, item, to_iso(t)),
                "event_time": to_iso(t),
                "station_id": station,
                "fixture_id": fixture,
                "serial_number": serial,
                "panel_id": panel,
                "board_position": pos,
                "fixture_channel": pos,
                "test_item": item,
                "result": "FAIL" if bad else "PASS",
                "error_code": code,
                "measured_value": val,
                "unit": "score",
                "test_program": f"SMT_{board['item']}",
                "test_program_version": "sandbox-1.0",
                "raw_log_reference": f"sandbox://{board['item']}/{stage}/{line}",
            }
        )
    return events


def _bft_from_template(
    board: dict,
    when: datetime,
    serial: str,
    panel: str,
    pos: int,
    template: dict,
    want_fail: bool,
    rng: random.Random,
) -> list[dict]:
    steps = fct_steps(template)
    if not steps:
        return _bft_synthetic(board, when, serial, panel, pos, want_fail, rng)

    # Prefer real failing params when simulating a FAIL unit.
    fail_idxs = [i for i, s in enumerate(steps) if not s["passed"]]
    if want_fail and not fail_idxs:
        fail_idxs = [rng.randrange(len(steps))]
    if not want_fail:
        fail_idxs = []

    events: list[dict] = []
    base = when + timedelta(minutes=rng.randint(0, 40))
    for i, step in enumerate(steps):
        forced_fail = i in fail_idxs
        passed = False if forced_fail else True
        # On PASS units, force all steps pass even if template had a fail sample mixed in.
        if not want_fail:
            passed = True
        elif forced_fail:
            passed = False
        else:
            passed = True

        val = _num(step["value"])
        if want_fail and forced_fail and val is not None and step["upper"] is not None:
            # Keep out-of-range flavor from the fail template when possible.
            try:
                upper = float(step["upper"])
                if val <= upper:
                    val = upper + abs(upper) * 0.15 + 0.01
            except (TypeError, ValueError):
                pass
        if not want_fail and val is not None and step["lower"] is not None and step["upper"] is not None:
            try:
                lo, hi = float(step["lower"]), float(step["upper"])
                val = round((lo + hi) / 2.0, 6)
            except (TypeError, ValueError):
                pass

        t = base + timedelta(seconds=i)
        events.append(
            {
                "event_id": _eid(board["item"], serial, "BFT", step["test_item"], to_iso(t)),
                "event_time": to_iso(t),
                "station_id": board["station_id_bft"],
                "fixture_id": board["fixture_id"],
                "serial_number": serial,
                "panel_id": panel,
                "board_position": pos,
                "fixture_channel": pos,
                "test_item": step["test_item"],
                "result": "PASS" if passed else "FAIL",
                "error_code": None if passed else step["param"].upper() + "_FAIL",
                "measured_value": val,
                "unit": step["unit"] or None,
                "test_program": Path(
                    (board.get("fct_templates") or {}).get("pass")
                    or (board.get("fct_templates") or {}).get("fail")
                    or board.get("item")
                ).stem,
                "test_program_version": "fct-sandbox-1",
                "raw_log_reference": f"sandbox://fct/{board['item']}/{serial}",
            }
        )
    return events


def _bft_synthetic(
    board: dict,
    when: datetime,
    serial: str,
    panel: str,
    pos: int,
    want_fail: bool,
    rng: random.Random,
) -> list[dict]:
    """BODY_CONTROLLER (and any board without FCT samples): TRD-style BFT steps."""
    items = [
        ("step_power_on.input_current_a", "A", 0.02, 0.25, 0.08),
        ("step_comm.uart_ok", "", 1.0, 1.0, 1.0),
        ("step_fw.version_match", "", 1.0, 1.0, 1.0),
        ("step_io.gpio_loopback", "", 1.0, 1.0, 1.0),
        ("step_sensor.imu_rate_hz", "Hz", 900.0, 1020.0, 960.0),
    ]
    fail_at = rng.randrange(len(items)) if want_fail else -1
    events: list[dict] = []
    base = when + timedelta(minutes=rng.randint(0, 30))
    for i, (name, unit, lo, hi, nom) in enumerate(items):
        bad = i == fail_at
        val = nom if not bad else (0.0 if unit != "A" else 0.0)
        t = base + timedelta(seconds=i * 2)
        events.append(
            {
                "event_id": _eid(board["item"], serial, "BFT", name, to_iso(t)),
                "event_time": to_iso(t),
                "station_id": board["station_id_bft"],
                "fixture_id": board["fixture_id"],
                "serial_number": serial,
                "panel_id": panel,
                "board_position": pos,
                "fixture_channel": pos,
                "test_item": name,
                "result": "FAIL" if bad else "PASS",
                "error_code": None if not bad else name.split(".")[-1].upper() + "_FAIL",
                "measured_value": float(val),
                "unit": unit or None,
                "test_program": board.get("fct_templates", {}).get("synthetic_program") or f"{board['item']}_fct",
                "test_program_version": "synthetic-1",
                "raw_log_reference": f"sandbox://synthetic/{board['item']}/{serial}",
            }
        )
    return events


def build_sandbox_events(
    temp_dir: Path | None = None,
    order_path: Path | None = None,
    units_per_board: int = 36,
    seed: int = 20261207,
    smt_fail_rate: float = 0.03,
    bft_fail_rate: float = 0.18,
) -> tuple[list[dict], dict]:
    """Return (events, summary_meta)."""
    order = load_order(order_path)
    year = int(order.get("year") or 2026)
    temp = Path(temp_dir or DEFAULT_TEMP)
    rng = random.Random(seed)
    events: list[dict] = []
    meta_boards: list[dict] = []

    for board in order["boards"]:
        smt1 = _parse_md(board.get("smt1"), year)
        smt2 = _parse_md(board.get("smt2"), year)
        if smt1 is None and smt2 is not None:
            # GLOVE_HUB: only SMT2 date → treat as SMT start, BFT same week.
            smt1 = smt2
        if smt1 is None:
            continue
        bft_start = (smt2 or smt1) + timedelta(days=1)
        pass_doc = _load_fct(temp, (board.get("fct_templates") or {}).get("pass"))
        fail_doc = _load_fct(temp, (board.get("fct_templates") or {}).get("fail"))

        board_meta = {
            "item": board["item"],
            "line": board.get("line"),
            "line_after_smt2": board.get("line_after_smt2"),
            "smt1": board.get("smt1"),
            "smt2": board.get("smt2"),
            "units": units_per_board,
            "has_fct_templates": bool(pass_doc or fail_doc),
            "station_smt": board["station_id_smt"],
            "station_bft": board["station_id_bft"],
        }
        meta_boards.append(board_meta)

        for u in range(units_per_board):
            serial = f"{board['part_prefix']}:SBX{seed % 10000:04d}{u:04d}"
            panel = f"PNL-{board['item']}-{u // 4:04d}"
            pos = (u % 4) + 1

            # Spread SMT1 across the day + following shifts.
            t_smt1 = smt1 + timedelta(hours=(u % 10), minutes=rng.randint(0, 40))
            events.extend(_smt_events(board, t_smt1, serial, panel, pos, "SMT1", rng, smt_fail_rate))

            if smt2 is not None:
                t_smt2 = smt2 + timedelta(hours=(u % 8), minutes=rng.randint(0, 30))
                events.extend(_smt_events(board, t_smt2, serial, panel, pos, "SMT2", rng, smt_fail_rate * 0.7))

            want_fail = rng.random() < bft_fail_rate
            t_bft = bft_start + timedelta(hours=(u % 12), minutes=rng.randint(0, 50))
            template = fail_doc if want_fail and fail_doc else pass_doc or fail_doc
            if template:
                events.extend(
                    _bft_from_template(board, t_bft, serial, panel, pos, template, want_fail, rng)
                )
            else:
                events.extend(_bft_synthetic(board, t_bft, serial, panel, pos, want_fail, rng))

    events.sort(key=lambda e: e["event_time"])
    summary = {
        "collector_id": COLLECTOR_ID,
        "program": order.get("program"),
        "boards": meta_boards,
        "events": len(events),
        "temp_dir": str(temp),
        "units_per_board": units_per_board,
        "seed": seed,
    }
    return events, summary


def seed_sandbox(
    db_path: str,
    temp_dir: Path | None = None,
    order_path: Path | None = None,
    units_per_board: int = 36,
    seed: int = 20261207,
    replace: bool = True,
) -> dict:
    migrate(db_path)
    events, summary = build_sandbox_events(
        temp_dir=temp_dir,
        order_path=order_path,
        units_per_board=units_per_board,
        seed=seed,
    )

    if replace:
        with get_conn(db_path) as conn:
            with conn:
                # Remove previous sandbox rows only (keep demo / real data).
                ids = [
                    r[0]
                    for r in conn.execute(
                        "SELECT event_id FROM ingestion_events WHERE collector_id=?",
                        (COLLECTOR_ID,),
                    ).fetchall()
                ]
                if ids:
                    qmarks = ",".join("?" * len(ids))
                    conn.execute(f"DELETE FROM test_results WHERE event_id IN ({qmarks})", ids)
                    conn.execute(f"DELETE FROM ingestion_events WHERE event_id IN ({qmarks})", ids)
                conn.execute("DELETE FROM fixture_history WHERE owner=?", (COLLECTOR_ID,))
                conn.execute("DELETE FROM collector_status WHERE collector_id=?", (COLLECTOR_ID,))

    accepted = 0
    rejected = 0
    # Ingest per-station batches so collector_status reflects active fixtures.
    by_key: dict[tuple[str, str], list[dict]] = {}
    for ev in events:
        key = (ev["station_id"], ev["fixture_id"])
        by_key.setdefault(key, []).append(ev)

    for (station_id, fixture_id), batch in by_key.items():
        for i in range(0, len(batch), 500):
            chunk = batch[i : i + 500]
            r = ingest_batch(
                db_path,
                {
                    "collector_id": COLLECTOR_ID,
                    "station_id": station_id,
                    "fixture_id": fixture_id,
                    "events": chunk,
                },
            )
            accepted += len(r["accepted"])
            rejected += len(r["rejected"])

    now = datetime.now(timezone.utc)
    with get_conn(db_path) as conn:
        with conn:
            for board in summary["boards"]:
                fid = next(
                    b["fixture_id"]
                    for b in load_order(order_path)["boards"]
                    if b["item"] == board["item"]
                )
                note = f"Sandbox fixture for {board['item']} line={board.get('line')}"
                if board.get("line_after_smt2"):
                    note += f" (line change → {board['line_after_smt2']})"
                conn.execute(
                    "INSERT INTO fixture_history(fixture_id,event_time,event_type,description,work_order,owner)"
                    " VALUES (?,?,?,?,?,?)",
                    (
                        fid,
                        to_iso(now - timedelta(days=2)),
                        "sandbox_setup",
                        note,
                        "WO-XU6-SANDBOX",
                        COLLECTOR_ID,
                    ),
                )

    summary.update({"accepted": accepted, "rejected": rejected, "db_path": db_path})
    return summary


def write_sandbox_artifacts(out_dir: Path, events: list[dict], summary: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    # Compact event dump for offline inspection (not committed).
    (out_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
        encoding="utf-8",
    )
