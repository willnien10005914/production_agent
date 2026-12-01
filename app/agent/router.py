"""Task router: map free text to an ALLOWED task type, or None (safe general Q&A, no data tools)."""
from __future__ import annotations

import re

_ROUTES: list[tuple[str, re.Pattern]] = [
    ("manufacturing_sandbox", re.compile(
        r"sandbox|xu6|manufactur|production\s*order|六板|模擬產線|製造模擬|body_controller|glove_hub|compute.?hat",
        re.I,
    )),
    ("daily_summary", re.compile(r"daily|shift|summary|日報|每日|班別|摘要|總結", re.I)),
    ("risk_assessment", re.compile(r"risk|風險", re.I)),
    ("yield_analysis", re.compile(r"yield|fpy|良率|直通率", re.I)),
    ("multiup_analysis", re.compile(r"multi-?up|panel|拼板|連板|板位|位置", re.I)),
    ("fixture_diagnosis", re.compile(r"fixture|channel|治具|通道|探針", re.I)),
    ("log_analysis", re.compile(r"log|fail|error|日誌|失敗|錯誤|異常", re.I)),
]


def route(text: str) -> str | None:
    for task_type, pat in _ROUTES:
        if pat.search(text or ""):
            return task_type
    return None


def extract_params(text: str) -> dict:
    p: dict = {}
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:h\b|hr|hrs|hours?|小時)", text or "", re.I)
    if m:
        p["hours"] = min(float(m.group(1)), 24 * 31)
    m = re.search(r"\bPANEL-[\w-]+", text or "", re.I)
    if m:
        p["panel_id"] = m.group(0).upper()
    m = re.search(r"\bFIX-[\w-]+", text or "", re.I)
    if m:
        p["fixture_id"] = m.group(0).upper()
    m = re.search(r"\b(?:ICT|FCT|AOI|FT)-\d+\b", text or "", re.I)
    if m:
        p["station_id"] = m.group(0).upper()
    return p
