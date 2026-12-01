"""RAG-style retrieval over temp/ FCT JSON PASS/FAIL pairs.

Pairs logs by product prefix, reads sequence_status, and finds which
step_identifier / param failed against lower/upper (or equal) limits.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from app.config import PROJECT_ROOT

DEFAULT_TEMP = PROJECT_ROOT / "temp"


def _pair_key(name: str) -> str:
    """computehat-fct-01_FAIL_xxx.json → computehat-fct-01"""
    stem = Path(name).stem
    stem = re.sub(r"_(PASS|FAIL)_.*$", "", stem, flags=re.I)
    stem = re.sub(r"_(PASS|FAIL)$", "", stem, flags=re.I)
    return stem


def _failing_subs(doc: dict) -> list[dict]:
    out: list[dict] = []
    for sub in (doc.get("results") or {}).get("result_submissions") or []:
        if sub.get("passed") is not False:
            continue
        p = sub.get("test_param") or {}
        out.append(
            {
                "step_identifier": sub.get("step_identifier"),
                "step_index": sub.get("step_index"),
                "param_name": p.get("param_name"),
                "value": sub.get("value"),
                "lower_limit": p.get("lower_limit"),
                "upper_limit": p.get("upper_limit"),
                "target_value": p.get("target_value"),
                "comparator": p.get("comparator"),
                "units": p.get("units") or "",
                "description": p.get("description") or "",
                "reject_action": p.get("reject_action"),
            }
        )
    return out


def _why_fail(f: dict) -> str:
    cmp_ = (f.get("comparator") or "").lower()
    val, lo, hi, tgt = f.get("value"), f.get("lower_limit"), f.get("upper_limit"), f.get("target_value")
    units = f.get("units") or ""
    if cmp_ in {"within_range_inclusive", "within_range_exclusive"} and lo is not None and hi is not None:
        return f"value {val}{units} outside [{lo}, {hi}]{units}"
    if cmp_ == "equal":
        return f"value {val!r} != target {tgt!r}"
    if lo is not None or hi is not None:
        return f"value {val} vs limits lower={lo} upper={hi} {units}".strip()
    return f"value {val!r} failed comparator={cmp_ or 'n/a'}"


def _eid(kind: str, *parts: str) -> str:
    h = hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]
    return f"TEMP:{kind}:{h}"


def _status_label(name: str, doc: dict) -> str:
    upper = name.upper()
    if "_FAIL" in upper:
        return "FAIL"
    if "_PASS" in upper:
        return "PASS"
    status = str((doc.get("results") or {}).get("sequence_status") or "").upper()
    if status == "FAILED":
        return "FAIL"
    if status == "PASSED":
        return "PASS"
    passed = (doc.get("results") or {}).get("sequence_passed")
    if passed is False:
        return "FAIL"
    if passed is True:
        return "PASS"
    return "UNK"


def _doc_meta(name: str, doc: dict) -> dict[str, Any]:
    pi = doc.get("process_info") or {}
    res = doc.get("results") or {}
    return {
        "file": name,
        "barcode": pi.get("barcode"),
        "sequence_status": res.get("sequence_status"),
        "sequence_passed": res.get("sequence_passed"),
        "n_submissions": len(res.get("result_submissions") or []),
        "start": pi.get("sequence_start_time"),
        "end": pi.get("sequence_end_time"),
        "source": "upload",
    }


def _chunks_from_fails(key: str, file_name: str | None, barcode: str | None, fails: list[dict]) -> list[dict]:
    out: list[dict] = []
    for f in fails:
        eid = _eid("fail", key, str(f.get("step_identifier")), str(f.get("param_name")), file_name or "")
        text = (
            f"{key} FAIL: step_identifier={f.get('step_identifier')} "
            f"param={f.get('param_name')} {_why_fail(f)}"
        )
        out.append(
            {
                "evidence_id": eid,
                "product_key": key,
                "file": file_name,
                "barcode": barcode,
                "step_identifier": f.get("step_identifier"),
                "param_name": f.get("param_name"),
                "text": text,
                "detail": f,
            }
        )
    return out


def _inspect_attachments(
    attachments: list[dict[str, Any]],
    temp_dir: Path | None,
) -> dict[str, Any]:
    """Analyze chat-uploaded FCT JSON file(s); optionally mate with temp/ pair."""
    pairs: list[dict] = []
    chunks: list[dict] = []
    errors: list[str] = []
    by_key: dict[str, dict[str, dict]] = {}  # key -> {PASS|FAIL|UNK: meta+doc}

    for att in attachments[:5]:
        name = str(att.get("name") or "upload.json")
        content = att.get("content")
        if not isinstance(content, str) or not content.strip():
            errors.append(f"{name}: empty content")
            continue
        try:
            doc = json.loads(content)
        except json.JSONDecodeError as exc:
            errors.append(f"{name}: invalid JSON ({exc})")
            continue
        if not isinstance(doc, dict):
            errors.append(f"{name}: JSON root must be an object")
            continue
        key = _pair_key(name)
        label = _status_label(name, doc)
        meta = _doc_meta(name, doc)
        by_key.setdefault(key, {})[label] = {"meta": meta, "doc": doc}

        # Try to load the opposite side from temp/ when only one side was uploaded.
        if temp_dir and temp_dir.is_dir() and label in {"PASS", "FAIL"}:
            want = "FAIL" if label == "PASS" else "PASS"
            if want not in by_key[key]:
                for p in sorted(temp_dir.glob("*.json")):
                    if _pair_key(p.name) != key:
                        continue
                    if want == "FAIL" and "_FAIL" not in p.name.upper():
                        continue
                    if want == "PASS" and "_PASS" not in p.name.upper():
                        continue
                    try:
                        mate = json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    mate_meta = _doc_meta(p.name, mate)
                    mate_meta["source"] = "temp"
                    by_key[key][want] = {"meta": mate_meta, "doc": mate}
                    break

    for key, sides in sorted(by_key.items()):
        pair: dict[str, Any] = {
            "product_key": key,
            "pass_file": None,
            "fail_file": None,
            "failing_steps": [],
            "from_upload": True,
        }
        fail_doc = None
        if "PASS" in sides:
            pair["pass_file"] = sides["PASS"]["meta"]
        if "FAIL" in sides:
            pair["fail_file"] = sides["FAIL"]["meta"]
            fail_doc = sides["FAIL"]["doc"]
        elif "UNK" in sides:
            # Single unclassified upload — still inspect for passed=false steps.
            unk = sides["UNK"]
            pair["fail_file"] = unk["meta"]
            fail_doc = unk["doc"]

        fails = _failing_subs(fail_doc) if fail_doc else []
        # If upload was PASS-only, report no fails (successful unit).
        if fail_doc is None and "PASS" in sides:
            fails = []
        pair["failing_steps"] = fails
        barcode = (pair.get("fail_file") or pair.get("pass_file") or {}).get("barcode")
        fname = (pair.get("fail_file") or pair.get("pass_file") or {}).get("file")
        chunks.extend(_chunks_from_fails(key, fname, barcode, fails))
        pairs.append(pair)

        # PASS-only upload still gets an informational chunk.
        if "PASS" in sides and not fails and "FAIL" not in sides:
            peid = _eid("pass", key, sides["PASS"]["meta"]["file"])
            chunks.append(
                {
                    "evidence_id": peid,
                    "product_key": key,
                    "file": sides["PASS"]["meta"]["file"],
                    "barcode": sides["PASS"]["meta"].get("barcode"),
                    "step_identifier": None,
                    "param_name": None,
                    "text": (
                        f"{key} PASS: sequence_status="
                        f"{sides['PASS']['meta'].get('sequence_status')} "
                        f"({sides['PASS']['meta'].get('n_submissions')} steps) — no failing submissions."
                    ),
                    "detail": {},
                }
            )

    return {
        "temp_dir": str(temp_dir) if temp_dir else None,
        "file_count": len(attachments),
        "pair_count": len(pairs),
        "fail_chunk_count": len([c for c in chunks if c.get("detail")]),
        "query_tokens": [],
        "query_fallback_all": False,
        "from_upload": True,
        "pairs": pairs,
        "chunks": chunks,
        "notes": [
            "Analyzed chat-uploaded FCT JSON (single file or multiple).",
            "Opposite PASS/FAIL mate is loaded from temp/ when filename product key matches.",
            "Failing steps use passed=false vs lower/upper/target limits.",
            *([f"parse: {e}" for e in errors] if errors else []),
        ],
        **({"error": "; ".join(errors)} if errors and not pairs else {}),
    }


def inspect_temp_fct_logs(
    ctx: Any,
    query: str | None = None,
    temp_dir: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Inspect temp/ FCT JSON pairs and/or chat-uploaded FCT JSON files.

    Used by log_analysis as RAG retrieval over customer fixture logs.
    """
    _ = ctx  # no DB; read-only filesystem / upload retrieval
    root = Path(temp_dir) if temp_dir else DEFAULT_TEMP

    if attachments:
        return _inspect_attachments(attachments, root if root.is_dir() else None)

    if not root.is_dir():
        return {
            "temp_dir": str(root),
            "pairs": [],
            "chunks": [],
            "error": f"temp folder not found: {root}",
        }

    files = sorted(root.glob("*.json"))
    by_key: dict[str, dict[str, Path]] = {}
    for p in files:
        key = _pair_key(p.name)
        status_hint = "FAIL" if "_FAIL" in p.name.upper() else "PASS" if "_PASS" in p.name.upper() else "UNK"
        by_key.setdefault(key, {})[status_hint] = p

    raw_q = (query or "").strip()
    # Drop UI skill/agent prefixes: "[agent:log_analysis] please check temp/"
    raw_q = re.sub(r"^\[(?:agent|skill):[^\]]+\]\s*", "", raw_q, flags=re.I)
    raw_q = raw_q.lower()

    # Meaningful filter tokens only (ignore chat filler + skill ids). Empty → all pairs.
    _generic = {
        "log", "logs", "analysis", "analyze", "analyse", "please", "check", "temp",
        "folder", "fail", "failed", "pass", "passed", "summary", "inspect", "these",
        "from", "with", "that", "this", "what", "which", "when", "about", "the",
        "agent", "skill", "json", "fct", "pair", "pairs", "step", "steps",
        # task_type / skill ids must not act as product filters
        "log_analysis", "multiup_analysis", "fixture_diagnosis", "yield_analysis",
        "risk_assessment", "daily_summary", "manufacturing_sandbox",
    }
    tokens = []
    for t in re.split(r"[^a-z0-9_./-]+", raw_q):
        t = t.strip("./")
        if t and t not in _generic and len(t) >= 3:
            tokens.append(t)

    def _build(filter_tokens: list[str]) -> tuple[list[dict], list[dict]]:
        def _matches(text: str) -> bool:
            if not filter_tokens:
                return True
            low = text.lower()
            return any(t in low for t in filter_tokens)

        out_pairs: list[dict] = []
        out_chunks: list[dict] = []
        for key, sides in sorted(by_key.items()):
            pair: dict[str, Any] = {
                "product_key": key,
                "pass_file": None,
                "fail_file": None,
                "failing_steps": [],
            }
            docs: dict[str, dict] = {}
            for label, path in sides.items():
                try:
                    docs[label] = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    pair.setdefault("load_errors", []).append(f"{path.name}: {exc}")
                    continue
                pi = docs[label].get("process_info") or {}
                res = docs[label].get("results") or {}
                meta = {
                    "file": path.name,
                    "barcode": pi.get("barcode"),
                    "sequence_status": res.get("sequence_status"),
                    "sequence_passed": res.get("sequence_passed"),
                    "n_submissions": len(res.get("result_submissions") or []),
                    "start": pi.get("sequence_start_time"),
                    "end": pi.get("sequence_end_time"),
                }
                if label == "PASS":
                    pair["pass_file"] = meta
                elif label == "FAIL":
                    pair["fail_file"] = meta

            fail_doc = docs.get("FAIL")
            fails = _failing_subs(fail_doc) if fail_doc else []
            barcode = str(((fail_doc or {}).get("process_info") or {}).get("barcode") or "")
            hay = " ".join(
                [
                    key,
                    barcode,
                    " ".join(str(f.get("step_identifier") or "") for f in fails),
                    " ".join(str(f.get("param_name") or "") for f in fails),
                    str((pair.get("pass_file") or {}).get("file") or ""),
                    str((pair.get("fail_file") or {}).get("file") or ""),
                ]
            )
            if filter_tokens and not _matches(hay):
                continue

            if filter_tokens and fails:
                narrowed = [
                    f
                    for f in fails
                    if _matches(f"{f.get('step_identifier')} {f.get('param_name')} {key} {barcode}")
                ]
                if narrowed:
                    fails = narrowed

            pair["failing_steps"] = fails
            for f in fails:
                eid = _eid("fail", key, str(f.get("step_identifier")), str(f.get("param_name")))
                text = (
                    f"{key} FAIL: step_identifier={f.get('step_identifier')} "
                    f"param={f.get('param_name')} {_why_fail(f)}"
                )
                out_chunks.append(
                    {
                        "evidence_id": eid,
                        "product_key": key,
                        "file": pair["fail_file"]["file"] if pair.get("fail_file") else None,
                        "barcode": (pair.get("fail_file") or {}).get("barcode"),
                        "step_identifier": f.get("step_identifier"),
                        "param_name": f.get("param_name"),
                        "text": text,
                        "detail": f,
                    }
                )

            if pair.get("pass_file") or pair.get("fail_file"):
                out_pairs.append(pair)
        return out_pairs, out_chunks

    pairs, chunks = _build(tokens)
    used_fallback = False
    # If a chat/skill prefix left a useless filter, fall back to full temp/ retrieval.
    if tokens and not pairs and by_key:
        pairs, chunks = _build([])
        used_fallback = True

    return {
        "temp_dir": str(root),
        "file_count": len(files),
        "pair_count": len(pairs),
        "fail_chunk_count": len(chunks),
        "query_tokens": tokens,
        "query_fallback_all": used_fallback,
        "pairs": pairs,
        "chunks": chunks,
        "notes": [
            "Logs are paired by filename product key (*_PASS_* / *_FAIL_*).",
            "sequence_status PASSED/FAILED comes from results.sequence_status.",
            "Failing steps are result_submissions with passed=false, checked against lower/upper/target limits.",
            *(
                ["Query tokens matched nothing; returned all temp/ PASS/FAIL pairs."]
                if used_fallback
                else []
            ),
        ],
    }
