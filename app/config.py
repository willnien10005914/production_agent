"""Configuration loaded from environment variables (never hard-coded; spec section 16)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _bool(v: str | None, default: bool) -> bool:
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    api_key: str
    db_path: str
    log_dir: str
    log_level: str
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_enabled: bool
    llm_output_mode: str
    max_tool_calls: int
    tool_timeout_s: float
    analysis_timeout_s: float
    max_rows: int
    rules_path: str


def _abs(p: str) -> str:
    path = Path(p)
    return str(path if path.is_absolute() else PROJECT_ROOT / path)


def load_settings() -> Settings:
    e = os.environ.get
    return Settings(
        host=e("AGENT_HOST", "127.0.0.1"),
        port=int(e("AGENT_PORT", "8000")),
        api_key=e("AGENT_API_KEY", ""),
        db_path=_abs(e("AGENT_DB_PATH", "data/production.db")),
        log_dir=_abs(e("AGENT_LOG_DIR", "data/logs")),
        log_level=e("AGENT_LOG_LEVEL", "INFO"),
        llm_base_url=e("LLM_BASE_URL", "http://127.0.0.1:8080/v1"),
        llm_model=e("LLM_MODEL", "qwen2.5-1.5b-instruct"),
        llm_api_key=e("LLM_API_KEY", "local"),
        llm_enabled=_bool(e("LLM_ENABLED"), True),
        llm_output_mode=e("LLM_OUTPUT_MODE", "prompted"),

        max_tool_calls=int(e("AGENT_MAX_TOOL_CALLS", "6")),
        tool_timeout_s=float(e("AGENT_TOOL_TIMEOUT_S", "10")),
        analysis_timeout_s=float(e("AGENT_ANALYSIS_TIMEOUT_S", "60")),
        max_rows=int(e("AGENT_MAX_ROWS", "50000")),
        rules_path=_abs(e("AGENT_RULES_PATH", "config/rules.json")),
    )
