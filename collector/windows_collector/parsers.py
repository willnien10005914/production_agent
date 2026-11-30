"""Log parser interface + one sample parser. Stdlib only (runs on Windows Fixture PCs).

Add a parser per log format by subclassing LogParser and registering it in PARSERS.

Sample format (one line per test result):
2026-11-30 09:30:15.123 | SN=BOARD-0001 | PANEL=PANEL-0001 | POS=3 | CH=3 | ITEM=Voltage_Test | RESULT=FAIL | CODE=VOLTAGE_HIGH | VALUE=5.25 | UNIT=V | PROG=ICT_Program_A | VER=1.2.0
Lines that do not match are skipped (returned as None) and counted by the collector.
"""
from __future__ import annotations

from datetime import datetime
from typing import Protocol


class LogParser(Protocol):
    def parse_line(self, line: str, source_name: str) -> dict | None: ...


def _num(v: str):
    try:
        return float(v)
    except ValueError:
        return None


class PipeKeyValueParser:
    """Parses the sample 'ts | K=V | K=V ...' format. Naive timestamps are interpreted in the
    Fixture PC's local timezone and sent with an explicit offset."""

    def parse_line(self, line: str, source_name: str) -> dict | None:
        parts = [p.strip() for p in line.strip().split("|")]
        if len(parts) < 4:
            return None
        try:
            ts = datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            try:
                ts = datetime.strptime(parts[0], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return None
        kv = {}
        for p in parts[1:]:
            if "=" in p:
                k, v = p.split("=", 1)
                kv[k.strip().upper()] = v.strip()
        if not all(k in kv for k in ("SN", "ITEM", "RESULT")):
            return None

        def i(key):
            try:
                return int(kv[key]) if key in kv and kv[key] != "" else None
            except ValueError:
                return None

        return {
            "event_time": ts.astimezone().isoformat(timespec="milliseconds"),  # local tz offset attached
            "serial_number": kv["SN"],
            "panel_id": kv.get("PANEL") or None,
            "board_position": i("POS"),
            "fixture_channel": i("CH"),
            "test_item": kv["ITEM"],
            "result": kv["RESULT"].upper(),
            "error_code": kv.get("CODE") or None,
            "measured_value": _num(kv["VALUE"]) if "VALUE" in kv else None,
            "unit": kv.get("UNIT") or None,
            "test_program": kv.get("PROG") or None,
            "test_program_version": kv.get("VER") or None,
            "raw_log_reference": source_name,
        }


PARSERS = {"pipe_kv": PipeKeyValueParser}
