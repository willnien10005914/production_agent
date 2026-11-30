"""Deterministic, versioned, configurable rules (spec section 8).

Every alert carries: rule id + version, window, observed value, threshold, evidence IDs,
severity and a recommended investigation. Risk score is computed here, never by the LLM.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import timedelta
from typing import Any

from app.services.analytics_service import FAIL_RESULTS, failure_distribution, multiup_failures
from app.utils import parse_time, to_iso

SEVERITY_WEIGHT = {"low": 5, "medium": 15, "high": 30}
MAX_EVIDENCE = 20


def load_rules(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    if "rules" not in cfg:
        raise ValueError("rules file must contain a 'rules' list")
    return cfg


def _rule(cfg: dict, rule_id: str) -> dict | None:
    for r in cfg["rules"]:
        if r["rule_id"] == rule_id and not r.get("disabled"):
            return r
    return None


def _alert(rule: dict, window: dict, observed: Any, threshold: Any, evidence_ids: list[str],
           detail: str, subject: dict) -> dict:
    return {
        "rule_id": rule["rule_id"], "rule_version": rule["version"], "title": rule["title"],
        "severity": rule["severity"], "window": window, "observed": observed, "threshold": threshold,
        "subject": subject, "detail": detail, "evidence_ids": evidence_ids[:MAX_EVIDENCE],
        "recommendation": rule["recommendation"], "hypothesis": rule.get("hypothesis", ""),
    }


def evaluate(conn: sqlite3.Connection, rows: list[sqlite3.Row], start: str, end: str, cfg: dict) -> list[dict]:
    window = {"start": start, "end": end}
    alerts: list[dict] = []

    # R-MULTIUP-001
    rule = _rule(cfg, "R-MULTIUP-001")
    if rule:
        thr = rule["params"]["min_positions"]
        for g in multiup_failures(conn, rows)["groups"]:
            if len(g["failed_positions"]) >= thr:
                alerts.append(_alert(
                    rule, window, len(g["failed_positions"]), thr,
                    ["TR:" + e for e in g["evidence_event_ids"]],
                    f"Panel {g['panel_id']}: {g['test_item']} failed on positions {g['failed_positions']}"
                    f" (channels {g['failed_channels']}; mapping_available={g['mapping_available']})",
                    {"panel_id": g["panel_id"], "test_item": g["test_item"], "fixture_id": g["fixture_id"]},
                ))

    # R-CHANNEL-001  (grouped per fixture + channel + test item to avoid summing unrelated failures)
    rule = _rule(cfg, "R-CHANNEL-001")
    if rule:
        p = rule["params"]
        per: dict[tuple[str, int, str], dict[str, Any]] = defaultdict(lambda: {"n": 0, "sn": set(), "ev": []})
        for r in rows:
            if r["result"] in FAIL_RESULTS and r["fixture_channel"] is not None:
                d = per[(r["fixture_id"], r["fixture_channel"], r["test_item"])]
                d["n"] += 1
                d["sn"].add(r["serial_number"])
                if len(d["ev"]) < MAX_EVIDENCE:
                    d["ev"].append("TR:" + r["event_id"])
        for (fid, ch, item), d in sorted(per.items()):
            if d["n"] >= p["min_failures"] and len(d["sn"]) >= p["min_distinct_serials"]:
                alerts.append(_alert(
                    rule, window, {"failures": d["n"], "distinct_serials": len(d["sn"])}, p, d["ev"],
                    f"Fixture {fid} channel {ch}: {item} failed {d['n']} times across {len(d['sn'])} serial numbers",
                    {"fixture_id": fid, "fixture_channel": ch, "test_item": item},
                ))

    # R-YIELD-001
    rule = _rule(cfg, "R-YIELD-001")
    if rule:
        p = rule["params"]
        dist = failure_distribution(rows, p.get("group_by", "test_item"), top=1000)
        for it in dist["items"]:
            if it["tests"] >= p["min_sample"] and it["fail_rate_pct"] is not None and it["fail_rate_pct"] > p["threshold_pct"]:
                ev = ["TR:" + r["event_id"] for r in rows
                      if r[p.get("group_by", "test_item")] == it["key"] and r["result"] in FAIL_RESULTS][:MAX_EVIDENCE]
                alerts.append(_alert(
                    rule, window, it["fail_rate_pct"], {"threshold_pct": p["threshold_pct"], "min_sample": p["min_sample"]},
                    ev, f"{p.get('group_by','test_item')}={it['key']}: {it['fails']}/{it['tests']} failed ({it['fail_rate_pct']}%)",
                    {p.get("group_by", "test_item"): it["key"]},
                ))

    # R-FIXTURE-001
    rule = _rule(cfg, "R-FIXTURE-001")
    if rule:
        p = rule["params"]
        lookback = to_iso(parse_time(start) - timedelta(days=p["lookback_days"]))
        sig: dict[str, set[str]] = defaultdict(set)  # fixture_id -> signature tokens
        for r in rows:
            if r["result"] in FAIL_RESULTS:
                sig[r["fixture_id"]].update(t for t in (r["error_code"], r["test_item"]) if t)
        for fid, tokens in sorted(sig.items()):
            hist = conn.execute(
                "SELECT * FROM fixture_history WHERE fixture_id = ? AND event_type = ? AND event_time >= ? AND event_time < ?",
                (fid, p["history_event_type"], lookback, end),
            ).fetchall()
            for h in hist:
                matched = sorted(t for t in tokens if t.lower() in h["description"].lower())
                if matched:
                    alerts.append(_alert(
                        rule, window, {"matched_tokens": matched}, {"history_event_type": p["history_event_type"]},
                        [f"FH:{h['id']}"], f"Fixture {fid}: failures match known issue FH:{h['id']} ({h['description']})",
                        {"fixture_id": fid, "fixture_history_id": h["id"]},
                    ))
    order = {"high": 0, "medium": 1, "low": 2}
    alerts.sort(key=lambda a: (order.get(a["severity"], 9), a["rule_id"]))
    return alerts


def risk_assessment(alerts: list[dict]) -> dict:
    """Deterministic risk score (0-100) = sum of severity weights, capped. NOT a probability."""
    score = min(100, sum(SEVERITY_WEIGHT.get(a["severity"], 0) for a in alerts))
    level = "low" if score < 15 else "medium" if score < 40 else "high"
    return {"risk_score": score, "risk_level": level, "alert_count": len(alerts),
            "method": "sum of severity weights " + json.dumps(SEVERITY_WEIGHT) + ", capped at 100; not a calibrated probability"}
