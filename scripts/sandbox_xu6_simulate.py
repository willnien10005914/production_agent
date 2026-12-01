#!/usr/bin/env python3
"""Build the XU6 six-board manufacturing sandbox from temp/ FCT logs + TRD order.

Does NOT commit anything. Writes artifacts under data/sandbox/ and loads SQLite.

Usage:
  ./run.sh sandbox
  ./run.sh sandbox --plan-only
  .venv/bin/python scripts/sandbox_xu6_simulate.py --units 36
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import load_settings  # noqa: E402
from app.sandbox.simulate import (  # noqa: E402
    build_sandbox_events,
    format_trd_station_plan,
    load_order,
    seed_sandbox,
    write_sandbox_artifacts,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="XU6 manufacturing sandbox simulator")
    ap.add_argument("--units", type=int, default=36, help="Units simulated per board (default 36)")
    ap.add_argument("--seed", type=int, default=20261207)
    ap.add_argument("--temp", type=Path, default=ROOT / "temp", help="Folder with FCT JSON + TRD xlsx")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "sandbox", help="Artifact output dir")
    ap.add_argument("--no-ingest", action="store_true", help="Only write artifacts; skip DB ingest")
    ap.add_argument("--keep-previous", action="store_true", help="Do not delete prior sandbox-xu6 rows")
    ap.add_argument(
        "--plan-only",
        action="store_true",
        help="Print TRD station simulation plan only (no DB write)",
    )
    ap.add_argument(
        "--quiet-json",
        action="store_true",
        help="Omit the large boards JSON dump (used by ./run.sh start)",
    )
    args = ap.parse_args()

    print(format_trd_station_plan(load_order()))
    print()

    if args.plan_only:
        return 0

    if not args.temp.is_dir():
        print(f"ERROR: temp dir missing: {args.temp}", file=sys.stderr)
        print("Place FCT JSON logs and the TRD xlsx under temp/ first.", file=sys.stderr)
        return 2

    jsons = list(args.temp.glob("*.json"))
    if len(jsons) < 2:
        print(f"WARN: expected PASS/FAIL FCT JSON under {args.temp}, found {len(jsons)}")

    events, summary = build_sandbox_events(
        temp_dir=args.temp, units_per_board=args.units, seed=args.seed
    )
    write_sandbox_artifacts(args.out, events, summary)
    if args.quiet_json:
        print(
            f"Artifacts → {args.out}  |  events={summary['events']}  "
            f"units/board={summary['units_per_board']}  seed={summary['seed']}"
        )
    else:
        print(
            json.dumps(
                {
                    "wrote": str(args.out),
                    **{k: summary[k] for k in ("events", "units_per_board", "seed", "boards")},
                },
                indent=2,
                ensure_ascii=False,
            )
        )

    if args.no_ingest:
        print("Skipped DB ingest (--no-ingest).")
        return 0

    settings = load_settings()
    result = seed_sandbox(
        settings.db_path,
        temp_dir=args.temp,
        units_per_board=args.units,
        seed=args.seed,
        replace=not args.keep_previous,
    )
    print(
        f"Ingested sandbox-xu6: accepted={result['accepted']} rejected={result['rejected']} "
        f"boards={len(result['boards'])} db={result['db_path']}"
    )
    print("UI: New agent → skill manufacturing_sandbox (hours≈720) to analyze this sandbox.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
