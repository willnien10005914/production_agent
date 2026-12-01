"""Deterministic report assembly: observed facts, evidence list, limitations, fallback hypotheses.
Everything numeric in a report comes from here / the tools, never from the LLM."""
from __future__ import annotations

MAX_EVIDENCE = 60


def _fmt_dist(d: dict, n: int = 5) -> str:
    items = d.get("items", [])[:n]
    if not items:
        return "no failures"
    return "; ".join(f"{i['key']}: {i['fails']}/{i['tests']} ({i['fail_rate_pct']}%)" for i in items)


def build(task_type: str, results: list[tuple[str, dict, dict]]) -> dict:
    """results: list of (tool_name, args, output). Returns facts/evidence/alerts/limitations/hypotheses/risk."""
    facts: list[str] = []
    evidence: dict[str, dict] = {}
    alerts: list[dict] = []
    limitations: list[str] = []
    risk = None
    rules_version = None

    def add_ev(eid: str, stype: str, desc: str) -> None:
        if eid not in evidence and len(evidence) < MAX_EVIDENCE:
            evidence[eid] = {"evidence_id": eid, "source_type": stype, "description": desc}

    for tool, args, out in results:
        if tool == "get_test_summary":
            eid = "METRIC:summary"
            add_ev(eid, "test_result", f"Computed summary for window {out['window']['start']} .. {out['window']['end']}")
            facts.append(
                f"[{eid}] Window {out['window']['start']} to {out['window']['end']}"
                f"{' station ' + out['station_id'] if out.get('station_id') else ''}: units={out['total_units']}, "
                f"records={out['total_records']} (pass={out['pass_records']}, fail={out['fail_records']}), "
                f"yield={out['yield_pct']}%, FPY={out['fpy_pct']}%."
            )
            if out.get("truncated"):
                limitations.append("Result set was truncated at the row limit; metrics cover only the oldest rows.")
            if out["total_units"] == 0:
                limitations.append("No test data in the requested window.")
        elif tool == "get_failure_distribution":
            eid = f"METRIC:dist_{out['by']}"
            add_ev(eid, "test_result", f"Failure distribution by {out['by']}")
            facts.append(f"[{eid}] Failures by {out['by']} (top): {_fmt_dist(out)}.")
        elif tool == "get_failure_trend":
            eid = "METRIC:trend"
            add_ev(eid, "test_result", "Hourly failure trend (UTC)")
            h = out["hourly"]
            if h:
                worst = max(h, key=lambda x: (x["fail_rate_pct"] or 0))
                facts.append(f"[{eid}] {len(h)} hourly buckets; highest failure rate {worst['fail_rate_pct']}% at {worst['hour_utc']} UTC "
                             f"({worst['fails']}/{worst['tests']}).")
        elif tool == "get_multiup_failures":
            eid = "METRIC:multiup"
            add_ev(eid, "test_result", "Multi-up failure groups by panel and test item")
            multi = [g for g in out["groups"] if g["multi_position"]]
            facts.append(f"[{eid}] {out['total_groups']} (panel,test_item) failure group(s); {len(multi)} with failures on >=2 positions.")
            for g in multi[:5]:
                facts.append(f"[{eid}] Panel {g['panel_id']} {g['test_item']}: positions {g['failed_positions']}, "
                             f"channels {g['failed_channels']}, error codes {g['error_codes']}, "
                             f"channel mapping {'defined' if g['mapping_available'] else 'NOT defined'}.")
                if not g["mapping_available"]:
                    limitations.append(f"No explicit position->channel mapping for fixture {g['fixture_id']}; position and channel were not equated.")
        elif tool == "get_fixture_history":
            recs = out["records"]
            facts.append(f"[METRIC:fixture_history] {len(recs)} fixture history record(s) in lookback range.")
            for r in recs[:10]:
                add_ev(r["evidence_id"], "fixture_history", f"{r['fixture_id']} {r['event_type']} {r['event_time']}: {r['description']}")
                facts.append(f"[{r['evidence_id']}] {r['fixture_id']} {r['event_type']} on {r['event_time'][:10]}: {r['description']}")
            if not recs:
                limitations.append("No fixture history found; fixture-related hypotheses cannot be supported by maintenance records.")
        elif tool == "get_rule_alerts":
            alerts = out["alerts"]
            risk = out["risk"]
            rules_version = out.get("rules_version")
            facts.append(f"[METRIC:risk] Deterministic risk score {risk['risk_score']} ({risk['risk_level']}) from {risk['alert_count']} rule alert(s), rules v{rules_version}.")
            add_ev("METRIC:risk", "rule", "Deterministic risk score from rule engine")
            for i, a in enumerate(alerts):
                a["alert_ref"] = f"RULE:{a['rule_id']}:{i + 1}"
                add_ev(a["alert_ref"], "rule", f"{a['rule_id']} v{a['rule_version']} [{a['severity']}] observed={a['observed']} threshold={a['threshold']}")
                facts.append(f"[{a['alert_ref']}] {a['rule_id']} v{a['rule_version']} ({a['severity']}): {a['detail']} "
                             f"[observed={a['observed']}, threshold={a['threshold']}].")
                for ev_id in a["evidence_ids"][:5]:
                    if ev_id.startswith("TR:"):
                        add_ev(ev_id, "test_result", "Failing test result referenced by rule")
                    elif ev_id.startswith("FH:"):
                        add_ev(ev_id, "fixture_history", "Fixture history record referenced by rule")
        elif tool == "inspect_temp_fct_logs":
            eid = "TEMP:index"
            # Evidence.source_type is a closed literal set — use "document" for FCT files.
            src_label = "chat upload(s)" if out.get("from_upload") else f"temp/ ({out.get('temp_dir')})"
            add_ev(eid, "document", f"RAG index over {src_label} ({out.get('file_count', 0)} files)")
            if out.get("error"):
                limitations.append(f"FCT inspection: {out['error']}")
                facts.append(f"[{eid}] FCT inspection error: {out['error']}")
            else:
                facts.append(
                    f"[{eid}] Inspected {src_label}: {out.get('file_count', 0)} file(s), "
                    f"{out.get('pair_count', 0)} PASS/FAIL pair(s), "
                    f"{out.get('fail_chunk_count', 0)} failing step chunk(s)."
                )
            for pair in (out.get("pairs") or [])[:8]:
                pk = pair.get("product_key")
                pf = pair.get("pass_file") or {}
                ff = pair.get("fail_file") or {}
                facts.append(
                    f"[TEMP:pair:{pk}] PASS={pf.get('sequence_status')} ({pf.get('file')}) / "
                    f"FAIL={ff.get('sequence_status')} ({ff.get('file')}); "
                    f"failing_steps={len(pair.get('failing_steps') or [])}."
                )
            for ch in (out.get("chunks") or [])[:20]:
                ceid = ch.get("evidence_id") or "TEMP:chunk"
                detail = ch.get("detail") or {}
                add_ev(
                    ceid,
                    "document",
                    f"{ch.get('product_key')} {ch.get('step_identifier')}.{ch.get('param_name')}",
                )
                lim = ""
                if detail.get("lower_limit") is not None or detail.get("upper_limit") is not None:
                    lim = f" limits=[{detail.get('lower_limit')},{detail.get('upper_limit')}]"
                elif detail.get("target_value") is not None:
                    lim = f" target={detail.get('target_value')!r}"
                facts.append(
                    f"[{ceid}] {ch.get('text')}{lim}"
                    + (f" | action: {detail.get('reject_action')}" if detail.get("reject_action") else "")
                )
    if task_type != "daily_summary" and not alerts and risk is not None:
        facts.append("[METRIC:risk] No rule alerts fired in this window.")

    hyps = []
    for a in alerts[:4]:
        support = [a["alert_ref"]] + [e for e in a["evidence_ids"][:3] if e in evidence]
        hyps.append({
            "statement": a["hypothesis"] or f"Pattern flagged by {a['rule_id']} (unconfirmed).",
            "supporting_evidence": support, "contradicting_evidence": [],
            "investigation_needed": [a["recommendation"]],
        })
    # Hypotheses from temp FCT RAG chunks (step/limit failures only)
    for tool, _args, out in results:
        if tool != "inspect_temp_fct_logs":
            continue
        src = "uploaded FCT log" if out.get("from_upload") else "temp/ FCT log"
        for ch in (out.get("chunks") or [])[:4]:
            ceid = ch.get("evidence_id")
            if not ceid or ceid not in evidence:
                continue
            detail = ch.get("detail") or {}
            if not ch.get("step_identifier") and not detail.get("param_name"):
                continue  # PASS-only informational chunk
            action = detail.get("reject_action") or "Review DUT power/IMU/boost wiring per TRD/FCT step."
            hyps.append({
                "statement": (
                    f"Unconfirmed: {ch.get('product_key')} failed at step_identifier="
                    f"{ch.get('step_identifier')} ({ch.get('param_name')}) per {src}."
                ),
                "supporting_evidence": [ceid],
                "contradicting_evidence": [],
                "investigation_needed": [action],
            })
    limitations.append("Hypotheses are NOT confirmed root causes; engineer review is required.")
    return {"facts": facts, "evidence": list(evidence.values()), "alerts": alerts, "risk": risk,
            "limitations": list(dict.fromkeys(limitations)), "hypotheses": hyps, "rules_version": rules_version}


def fallback_summary(task_type: str, built: dict, reply_language: str = "en") -> str:
    risk = built.get("risk")
    if reply_language == "zh-TW":
        parts = [f"{task_type}（規則摘要；未使用 LLM）。"]
        if risk:
            parts.append(
                f"規則風險：{risk['risk_level']}（分數 {risk['risk_score']}，{risk['alert_count']} 則警示）。"
            )
        parts.append(f"下方列出 {len(built['facts'])} 項觀測事實。")
        return "".join(parts)
    parts = [f"{task_type.replace('_', ' ').title()} (deterministic summary; LLM not used)."]
    if risk:
        parts.append(f"Rule-based risk: {risk['risk_level']} (score {risk['risk_score']}, {risk['alert_count']} alert(s)).")
    parts.append(f"{len(built['facts'])} observed fact(s) are listed below.")
    return " ".join(parts)
