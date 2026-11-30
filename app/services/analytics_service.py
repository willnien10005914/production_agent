"""Deterministic production analytics. The LLM never computes any of these numbers.

Definitions (documented per spec section 8):
  * A "record" is one row in test_results. FAIL and ERROR count as failures; SKIP is ignored
    for pass/fail counts.
  * A "unit" is a distinct serial_number seen in the window.
  * Yield % = (units with no FAIL/ERROR record in window) / units * 100.
  * FPY % = units whose FIRST recorded result (earliest event_time) for EVERY test_item
    in the window is PASS, / units * 100. Any later retest is ignored for FPY.
  * Failure rate % (group) = failing records in group / non-SKIP records in group * 100.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any

FAIL_RESULTS = ("FAIL", "ERROR")
DEFINITIONS = {
    "unit": "distinct serial_number in the window",
    "yield": "units with no FAIL/ERROR record / units",
    "fpy": "units whose first result for every test_item is PASS / units (retests ignored)",
    "failure_rate": "FAIL+ERROR records / non-SKIP records in group",
}


def _pct(num: int, den: int) -> float | None:
    return round(100.0 * num / den, 2) if den else None


def fetch_results(conn: sqlite3.Connection, start: str, end: str, station_id: str | None = None,
                  panel_id: str | None = None, fixture_id: str | None = None,
                  limit: int = 50000) -> tuple[list[sqlite3.Row], bool]:
    """Parameterized read. Returns (rows, truncated)."""
    sql = "SELECT * FROM test_results WHERE event_time >= ? AND event_time < ?"
    args: list[Any] = [start, end]
    for col, val in (("station_id", station_id), ("panel_id", panel_id), ("fixture_id", fixture_id)):
        if val:
            sql += f" AND {col} = ?"
            args.append(val)
    sql += " ORDER BY event_time ASC LIMIT ?"
    args.append(limit + 1)
    rows = conn.execute(sql, args).fetchall()
    truncated = len(rows) > limit
    return rows[:limit], truncated


def summary(rows: list[sqlite3.Row], start: str, end: str, station_id: str | None, truncated: bool = False) -> dict:
    units: set[str] = set()
    failed_units: set[str] = set()
    first_by_unit_item: dict[tuple[str, str], str] = {}
    passes = fails = skips = 0
    for r in rows:
        units.add(r["serial_number"])
        res = r["result"]
        if res == "SKIP":
            skips += 1
            continue
        key = (r["serial_number"], r["test_item"])
        if key not in first_by_unit_item:  # rows are ordered by event_time
            first_by_unit_item[key] = res
        if res in FAIL_RESULTS:
            fails += 1
            failed_units.add(r["serial_number"])
        else:
            passes += 1
    fpy_fail_units = {sn for (sn, _), res in first_by_unit_item.items() if res in FAIL_RESULTS}
    n = len(units)
    return {
        "window": {"start": start, "end": end},
        "station_id": station_id,
        "total_records": len(rows),
        "total_units": n,
        "pass_records": passes,
        "fail_records": fails,
        "skip_records": skips,
        "failed_units": len(failed_units),
        "yield_pct": _pct(n - len(failed_units), n),
        "fpy_pct": _pct(n - len(fpy_fail_units), n),
        "truncated": truncated,
        "definitions": DEFINITIONS,
    }


def failure_distribution(rows: list[sqlite3.Row], by: str, test_item: str | None = None, top: int = 20) -> dict:
    if by not in ("test_item", "board_position", "fixture_channel", "station_id", "fixture_id", "test_program_version"):
        raise ValueError(f"unsupported distribution key: {by}")
    tests: dict[Any, int] = defaultdict(int)
    fails: dict[Any, int] = defaultdict(int)
    for r in rows:
        if r["result"] == "SKIP" or (test_item and r["test_item"] != test_item):
            continue
        k = r[by]
        tests[k] += 1
        if r["result"] in FAIL_RESULTS:
            fails[k] += 1
    items = [
        {"key": k, "tests": tests[k], "fails": fails[k], "fail_rate_pct": _pct(fails[k], tests[k])}
        for k in tests if fails[k] > 0
    ]
    items.sort(key=lambda x: (-x["fails"], str(x["key"])))
    return {"by": by, "test_item_filter": test_item, "items": items[:top], "total_failures": sum(fails.values())}


def failure_trend(rows: list[sqlite3.Row]) -> list[dict]:
    """Hourly (UTC) test and failure counts."""
    tests: dict[str, int] = defaultdict(int)
    fails: dict[str, int] = defaultdict(int)
    for r in rows:
        if r["result"] == "SKIP":
            continue
        h = r["event_time"][:13]
        tests[h] += 1
        if r["result"] in FAIL_RESULTS:
            fails[h] += 1
    return [{"hour_utc": h, "tests": tests[h], "fails": fails[h], "fail_rate_pct": _pct(fails[h], tests[h])}
            for h in sorted(tests)]


def channel_mapping(conn: sqlite3.Connection, fixture_ids: set[str]) -> dict[str, dict[int, int]]:
    out: dict[str, dict[int, int]] = {}
    for fid in fixture_ids:
        m = conn.execute(
            "SELECT board_position, fixture_channel FROM fixture_channel_map WHERE fixture_id = ?", (fid,)
        ).fetchall()
        if m:
            out[fid] = {int(x["board_position"]): int(x["fixture_channel"]) for x in m}
    return out


def multiup_failures(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> dict:
    """Group failures by (panel, test_item) and compare positions vs fixture channels.

    Position and channel are kept distinct. A position->channel correspondence is only
    asserted when an explicit mapping row exists in fixture_channel_map.
    """
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    fixtures: set[str] = set()
    for r in rows:
        fixtures.add(r["fixture_id"])
        if r["result"] not in FAIL_RESULTS or not r["panel_id"]:
            continue
        g = groups.setdefault((r["panel_id"], r["test_item"]), {
            "panel_id": r["panel_id"], "test_item": r["test_item"], "positions": set(), "channels": set(),
            "pairs": set(), "serials": set(), "fail_records": 0, "error_codes": set(), "event_ids": [],
            "fixture_id": r["fixture_id"],
        })
        g["fail_records"] += 1
        if r["board_position"] is not None:
            g["positions"].add(r["board_position"])
        if r["fixture_channel"] is not None:
            g["channels"].add(r["fixture_channel"])
        if r["board_position"] is not None or r["fixture_channel"] is not None:
            g["pairs"].add((r["board_position"], r["fixture_channel"]))
        g["serials"].add(r["serial_number"])
        if r["error_code"]:
            g["error_codes"].add(r["error_code"])
        if len(g["event_ids"]) < 20:
            g["event_ids"].append(r["event_id"])
    mapping = channel_mapping(conn, fixtures)
    out = []
    for g in groups.values():
        fid = g["fixture_id"]
        out.append({
            "panel_id": g["panel_id"], "test_item": g["test_item"], "fixture_id": fid,
            "failed_positions": sorted(g["positions"]), "failed_channels": sorted(g["channels"]),
            "position_channel_pairs": sorted(g["pairs"], key=lambda p: (p[0] or 0, p[1] or 0)),
            "distinct_serials": len(g["serials"]), "fail_records": g["fail_records"],
            "error_codes": sorted(g["error_codes"]), "mapping_available": fid in mapping,
            "multi_position": len(g["positions"]) >= 2, "evidence_event_ids": g["event_ids"],
        })
    out.sort(key=lambda x: (-len(x["failed_positions"]), -x["fail_records"], x["panel_id"]))
    return {"groups": out[:50], "total_groups": len(out)}
