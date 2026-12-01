"""Python Agent Controller (spec section 4). Bounded, auditable, read-only.

Flow: validate task type -> create task -> run FIXED workflow of allow-listed read-only tools
(limits + timeouts + audit) -> build facts/evidence deterministically -> ask the LLM only to
explain -> validate output (drop unknown evidence IDs) -> persist -> return.
If the LLM is down/slow/invalid, a deterministic report is returned instead."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
from datetime import datetime, timedelta

from app.agent import policies
from app.agent.language import detect_reply_language, language_instruction, normalize_explanation
from app.agent.llm_provider import LLMProvider, LLMUnavailable
from app.agent.output_schemas import AnalysisReport, Evidence, Hypothesis
from app.config import Settings
from app.database.connection import get_conn
from app.services import report_service
from app.services.rule_engine import load_rules
from app.tools.production_tools import TOOLS, ToolContext
from app.utils import new_id, parse_time, to_iso, utc_now

log = logging.getLogger(__name__)
SKILLS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "skills")


class TaskError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def load_skill(task_type: str) -> str:
    path = os.path.join(SKILLS_DIR, task_type, "SKILL.md")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


class Controller:
    def __init__(self, settings: Settings, llm: LLMProvider):
        self.s = settings
        self.llm = llm
        self.rules_cfg = load_rules(settings.rules_path)
        self.ctx = ToolContext(settings.db_path, self.rules_cfg, settings.max_rows, settings.tool_timeout_s)
        self._sem = asyncio.Semaphore(1)  # one LLM analysis at a time (spec: concurrent analyses = 1)

    # ---------- helpers ----------
    def _window(self, params: dict) -> tuple[str, str]:
        try:
            if params.get("start") and params.get("end"):
                s, e = parse_time(params["start"]), parse_time(params["end"])
            else:
                e = utc_now()
                s = e - timedelta(hours=float(params.get("hours") or 24))
        except (ValueError, TypeError) as exc:
            raise TaskError(f"invalid time window: {exc}") from exc
        if s >= e:
            raise TaskError("window start must be before end")
        if e - s > timedelta(days=31):
            raise TaskError("window too large (max 31 days)")
        return to_iso(s), to_iso(e)

    def _audit(self, task_id: str, tool: str, args: dict, status: str, started: str, out_ref: str | None) -> None:
        with get_conn(self.s.db_path) as c, c:
            c.execute(
                "INSERT INTO tool_audit(task_id,tool_name,input_json,output_reference,started_at,completed_at,status)"
                " VALUES (?,?,?,?,?,?,?)",
                (task_id, tool, json.dumps(args, default=str), out_ref, started, to_iso(utc_now()), status))

    def _set_task(self, task_id: str, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with get_conn(self.s.db_path) as c, c:
            c.execute(f"UPDATE agent_tasks SET {cols} WHERE task_id=?", [*fields.values(), task_id])

    # ---------- public API ----------
    async def run(self, task_type: str, request_text: str = "", params: dict | None = None,
                  requested_by: str = "api") -> dict:
        if task_type not in policies.TASK_TOOLS:
            raise TaskError(f"unknown task_type '{task_type}'. Allowed: {sorted(policies.TASK_TOOLS)}")
        params = params or {}
        start, end = self._window(params)
        task_id = new_id("task-")
        with get_conn(self.s.db_path) as c, c:
            c.execute("INSERT INTO agent_tasks(task_id,task_type,requested_by,request_text,status,created_at)"
                      " VALUES (?,?,?,?,?,?)", (task_id, task_type, requested_by, request_text[:2000], "queued", to_iso(utc_now())))
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=5)
        except asyncio.TimeoutError:
            self._set_task(task_id, status="rejected_busy", error_message="another analysis is running")
            raise TaskError("agent busy: another analysis is running, retry shortly", 429)
        try:
            self._set_task(task_id, status="running", started_at=to_iso(utc_now()))
            report = await asyncio.wait_for(
                self._execute(task_id, task_type, request_text, params, start, end), timeout=self.s.analysis_timeout_s)
            return {"task_id": task_id, "status": "completed", "report": report}
        except asyncio.TimeoutError:
            self._set_task(task_id, status="timed_out", completed_at=to_iso(utc_now()),
                           error_message=f"overall timeout {self.s.analysis_timeout_s}s; partial audit preserved")
            raise TaskError(f"analysis timed out after {self.s.analysis_timeout_s:.0f}s (task {task_id})", 504)
        except TaskError:
            raise
        except Exception as exc:
            log.exception("task %s failed", task_id)
            self._set_task(task_id, status="failed", completed_at=to_iso(utc_now()), error_message=f"{type(exc).__name__}: {exc}")
            raise TaskError(f"analysis failed (task {task_id}): {type(exc).__name__}: {exc}", 500)
        finally:
            self._sem.release()

    def get_task(self, task_id: str) -> dict | None:
        with get_conn(self.s.db_path) as c:
            t = c.execute("SELECT * FROM agent_tasks WHERE task_id=?", (task_id,)).fetchone()
            if not t:
                return None
            a = c.execute("SELECT * FROM analysis_records WHERE task_id=? ORDER BY created_at DESC LIMIT 1", (task_id,)).fetchone()
            audit = c.execute("SELECT tool_name,input_json,status,started_at,completed_at FROM tool_audit WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
        return {"task": dict(t), "report": json.loads(a["structured_result_json"]) if a else None,
                "analysis_id": a["analysis_id"] if a else None, "tool_calls": [dict(x) for x in audit]}

    # ---------- execution ----------
    async def _execute(self, task_id: str, task_type: str, request_text: str, params: dict, start: str, end: str) -> dict:
        allowed = policies.TASK_TOOLS[task_type]
        workflow = policies.WORKFLOWS[task_type]
        if len(workflow) > self.s.max_tool_calls:
            raise TaskError("workflow exceeds the configured tool-call limit", 500)
        base = {"start": start, "end": end, "station_id": params.get("station_id"),
                "panel_id": params.get("panel_id"), "fixture_id": params.get("fixture_id")}
        results: list[tuple[str, dict, dict]] = []
        for tool_name, extra in workflow:
            if tool_name not in allowed or tool_name not in TOOLS:  # policy enforcement
                raise TaskError(f"tool '{tool_name}' not permitted for {task_type}", 500)
            fn = TOOLS[tool_name]
            accepted = set(inspect.signature(fn).parameters) - {"ctx"}
            merged = {**base, **extra}
            # RAG over temp/ + optional chat uploads.
            if tool_name == "inspect_temp_fct_logs":
                import re as _re

                if not merged.get("query") and request_text:
                    q = _re.sub(r"^\[(?:agent|skill):[^\]]+\]\s*", "", request_text.strip(), flags=_re.I)
                    merged["query"] = q[:200]
                atts = params.get("attachments")
                if atts:
                    # Pydantic models or dicts from AnalyzeRequest
                    cleaned = []
                    for a in atts:
                        if hasattr(a, "model_dump"):
                            a = a.model_dump()
                        if isinstance(a, dict) and a.get("name") and a.get("content"):
                            cleaned.append({"name": str(a["name"]), "content": str(a["content"])})
                    if cleaned:
                        merged["attachments"] = cleaned
            args = {k: v for k, v in merged.items() if k in accepted and v is not None}
            started = to_iso(utc_now())
            try:
                out = await asyncio.wait_for(asyncio.to_thread(fn, self.ctx, **args), timeout=self.s.tool_timeout_s + 2)
            except Exception as exc:
                self._audit(task_id, tool_name, args, f"error: {type(exc).__name__}: {exc}", started, None)
                raise
            self._audit(task_id, tool_name, args, "ok", started, f"{tool_name}#{len(results) + 1}")
            results.append((tool_name, args, out))

        built = report_service.build(task_type, results)
        reply_language = detect_reply_language(request_text)
        summary, hyps, generated_by, llm_note = None, built["hypotheses"], "deterministic_fallback", None
        if self.llm.enabled:
            try:
                expl = await self.llm.explain(
                    self._prompt(task_type, request_text, built, reply_language),
                    timeout=max(5.0, self.s.analysis_timeout_s - 15),
                )
                summary = expl.summary.strip() or None
                valid_ids = {e["evidence_id"] for e in built["evidence"]}
                llm_h = []
                for h in expl.hypotheses:
                    sup = [i for i in h.supporting_evidence if i in valid_ids]
                    if h.supporting_evidence and len(sup) != len(h.supporting_evidence):
                        built["limitations"].append("Some LLM-cited evidence IDs did not exist and were removed.")
                    if not sup:  # a hypothesis with no valid evidence is not traceable -> discard
                        continue
                    llm_h.append(Hypothesis(statement=h.statement, supporting_evidence=sup,
                                            contradicting_evidence=[i for i in h.contradicting_evidence if i in valid_ids],
                                            investigation_needed=h.investigation_needed).model_dump())
                if summary:
                    generated_by = "llm"
                    hyps = llm_h or built["hypotheses"]
                    summary, hyps = normalize_explanation(summary, hyps, reply_language)
            except LLMUnavailable as exc:
                llm_note = f"LLM not used: {exc}"
                log.warning("task %s LLM fallback: %s", task_id, exc)
        if llm_note:
            built["limitations"].append(llm_note)
        if summary is None:
            summary = report_service.fallback_summary(task_type, built, reply_language)

        report = AnalysisReport(
            task_id=task_id, task_type=task_type, summary=summary, observed_facts=built["facts"],
            hypotheses=[Hypothesis(**h) for h in hyps], evidence=[Evidence(**e) for e in built["evidence"]],
            limitations=built["limitations"], risk=built["risk"], requires_engineer_review=True,
            generated_by=generated_by, model_name=self.llm.model if generated_by == "llm" else None,
            prompt_version=policies.PROMPT_VERSION, rules_version=built["rules_version"],
            reply_language=reply_language,
        ).model_dump()
        with get_conn(self.s.db_path) as c, c:
            c.execute(
                "INSERT INTO analysis_records(analysis_id,task_id,summary,structured_result_json,model_name,model_version,"
                "prompt_version,created_at) VALUES (?,?,?,?,?,?,?,?)",
                (new_id("an-"), task_id, summary, json.dumps(report), report["model_name"], None,
                 policies.PROMPT_VERSION, to_iso(utc_now())))
        self._set_task(task_id, status="completed", completed_at=to_iso(utc_now()), error_message=llm_note)
        return report

    @staticmethod
    def _prompt(task_type: str, request_text: str, built: dict, reply_language: str = "en") -> str:
        alerts = [{"ref": a["alert_ref"], "rule": a["rule_id"], "severity": a["severity"], "detail": a["detail"],
                   "template_hypothesis": a["hypothesis"], "recommendation": a["recommendation"]} for a in built["alerts"][:6]]
        return (
            f"SKILL PROCEDURE:\n{load_skill(task_type)[:2500]}\n\n"
            f"TASK TYPE: {task_type}\nENGINEER REQUEST: {request_text[:500] or '(none)'}\n\n"
            f"{language_instruction(reply_language)}\n\n"
            "OBSERVED FACTS (authoritative, computed by software):\n- " + "\n- ".join(built["facts"][:25]) + "\n\n"
            f"RULE ALERTS:\n{json.dumps(alerts, ensure_ascii=False)}\n\n"
            "ALLOWED EVIDENCE IDS: " + ", ".join(e["evidence_id"] for e in built["evidence"]) + "\n\n"
            "Return: summary (2-4 sentences restating the facts, no new numbers) and up to 3 hypotheses. "
            "Each hypothesis: statement (state it is unconfirmed), supporting_evidence (IDs from the allowed list only), "
            "investigation_needed (what an engineer should check)."
        )
