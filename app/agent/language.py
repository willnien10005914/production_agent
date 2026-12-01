"""Reply-language helpers for skill/analysis narratives."""
from __future__ import annotations

import logging
import re
from functools import lru_cache

# CJK Unified Ideographs + extension A + compatibility ideographs
_CJK = re.compile(r"[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF]")
# Explicit ask for Traditional Chinese (English or Chinese wording)
_ZH_TW_ASK = re.compile(
    r"(?:"
    r"traditional\s*chinese|"
    r"trad(?:itional)?\.?\s*chin(?:ese)?|"
    r"zh[\s_-]?tw|"
    r"zh[\s_-]?hant|"
    r"繁體(?:中文)?|"
    r"繁体(?:中文)?|"
    r"正體(?:中文)?|"
    r"用繁體|"
    r"請用繁"
    r")",
    re.I,
)

ReplyLanguage = str  # "en" | "zh-TW"
log = logging.getLogger(__name__)


def detect_reply_language(text: str | None) -> ReplyLanguage:
    """zh-TW if the request is in Chinese or explicitly asks for Traditional Chinese."""
    if not text:
        return "en"
    if _ZH_TW_ASK.search(text) or _CJK.search(text):
        return "zh-TW"
    return "en"


def language_instruction(lang: ReplyLanguage) -> str:
    if lang == "zh-TW":
        return (
            "OUTPUT LANGUAGE: Write summary, hypothesis statements, and investigation_needed "
            "in Traditional Chinese only (繁體中文 / Taiwan orthography). "
            "Do NOT use Simplified Chinese (禁止简体字). "
            "Examples: 根據/測試/參數/失敗/未確認 — not 根据/测试/参数/失败/未确认. "
            "Keep evidence IDs, bracket tags like [TEMP:...], and numeric values unchanged when restating facts."
        )
    return "OUTPUT LANGUAGE: English."


@lru_cache(maxsize=1)
def _s2tw():
    try:
        from opencc import OpenCC
        return OpenCC("s2tw")
    except Exception as exc:  # pragma: no cover - optional at runtime
        log.warning("OpenCC unavailable; zh-TW normalization skipped: %s", exc)
        return None


def to_traditional(text: str | None) -> str:
    """Best-effort Simplified → Traditional (Taiwan) for narrative fields."""
    if not text:
        return ""
    conv = _s2tw()
    if conv is None:
        return text
    return conv.convert(text)


def normalize_explanation(summary: str, hypotheses: list[dict], lang: ReplyLanguage) -> tuple[str, list[dict]]:
    """When mirroring zh-TW, normalize LLM narrative fields to Traditional Chinese."""
    if lang != "zh-TW":
        return summary, hypotheses
    out_hyps: list[dict] = []
    for h in hypotheses:
        item = dict(h)
        item["statement"] = to_traditional(str(item.get("statement") or ""))
        item["investigation_needed"] = [
            to_traditional(str(x)) for x in (item.get("investigation_needed") or [])
        ]
        out_hyps.append(item)
    return to_traditional(summary), out_hyps
