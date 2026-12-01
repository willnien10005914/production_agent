"""Permission policy: which tools each task type may use. Skills describe procedure; THIS grants permission."""
from __future__ import annotations

PROMPT_VERSION = "2026-12-01.1"
READ_ONLY_TOOLS = {
    "get_test_summary", "get_failure_distribution", "get_failure_trend",
    "get_multiup_failures", "get_fixture_history", "get_rule_alerts",
    "inspect_temp_fct_logs",
}

TASK_TOOLS: dict[str, set[str]] = {
    "log_analysis": {
        "inspect_temp_fct_logs",
        "get_test_summary",
        "get_failure_distribution",
        "get_rule_alerts",
    },
    "multiup_analysis": {"get_multiup_failures", "get_failure_distribution", "get_fixture_history", "get_rule_alerts"},
    "fixture_diagnosis": {"get_failure_distribution", "get_fixture_history", "get_rule_alerts", "get_multiup_failures"},
    "yield_analysis": {"get_test_summary", "get_failure_distribution", "get_failure_trend"},
    "risk_assessment": {"get_test_summary", "get_rule_alerts"},
    "daily_summary": {"get_test_summary", "get_failure_distribution", "get_failure_trend", "get_rule_alerts"},
    "manufacturing_sandbox": {
        "get_test_summary",
        "get_failure_distribution",
        "get_failure_trend",
        "get_fixture_history",
        "get_rule_alerts",
    },
}

# Fixed workflow (order + args) per task type. Python, not the LLM, decides what is queried.
WORKFLOWS: dict[str, list[tuple[str, dict]]] = {
    "log_analysis": [
        ("inspect_temp_fct_logs", {}),
        ("get_test_summary", {}),
        ("get_failure_distribution", {"by": "test_item"}),
        ("get_rule_alerts", {}),
    ],
    "multiup_analysis": [("get_multiup_failures", {}), ("get_failure_distribution", {"by": "board_position"}),
                         ("get_failure_distribution", {"by": "fixture_channel"}), ("get_fixture_history", {}),
                         ("get_rule_alerts", {})],
    "fixture_diagnosis": [("get_failure_distribution", {"by": "fixture_channel"}), ("get_fixture_history", {}),
                          ("get_multiup_failures", {}), ("get_rule_alerts", {})],
    "yield_analysis": [("get_test_summary", {}), ("get_failure_distribution", {"by": "test_item"}),
                       ("get_failure_distribution", {"by": "board_position"}), ("get_failure_trend", {})],
    "risk_assessment": [("get_test_summary", {}), ("get_rule_alerts", {})],
    "daily_summary": [("get_test_summary", {}), ("get_failure_distribution", {"by": "test_item"}),
                      ("get_failure_distribution", {"by": "board_position"}), ("get_failure_trend", {}),
                      ("get_rule_alerts", {})],
    "manufacturing_sandbox": [
        ("get_test_summary", {}),
        ("get_failure_distribution", {"by": "test_item"}),
        ("get_failure_distribution", {"by": "board_position"}),
        ("get_failure_trend", {}),
        ("get_fixture_history", {}),
        ("get_rule_alerts", {}),
    ],
}

SYSTEM_PROMPT = """You are a production-engineering assistant for a factory test line.
Rules you MUST follow:
- Use ONLY the facts and evidence IDs provided in the user message. Do not invent measurements or history.
- Do NOT calculate yield, FPY or risk scores; they are already computed.
- Do NOT infer fixture mappings that are not stated.
- Do NOT declare a root cause. Offer hypotheses (unconfirmed) with the evidence IDs that support them.
- Cite only evidence IDs from the provided list.
- If evidence is insufficient, say so.
- Never issue production-control commands (no line stop, release, quarantine).
- Match OUTPUT LANGUAGE in the user message for summary, hypothesis statements, and investigation_needed.
  If Chinese is requested, use Traditional Chinese only (繁體中文; no Simplified 简体). Keep evidence IDs and metric tags as-is.
Respond with the requested structure only."""
