"""Structured outputs (spec section 9). Facts/evidence/limitations are produced by Python;
the LLM only contributes the narrative summary and hypotheses."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Evidence(BaseModel):
    evidence_id: str
    source_type: Literal["test_result", "fixture_history", "rule", "document"]
    description: str


class Hypothesis(BaseModel):
    statement: str
    supporting_evidence: list[str] = Field(default_factory=list)
    contradicting_evidence: list[str] = Field(default_factory=list)
    investigation_needed: list[str] = Field(default_factory=list)


class LLMExplanation(BaseModel):
    """What the LLM is asked to produce."""
    summary: str = Field(description="Short engineering summary that only restates the provided facts.")
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=4)


class AnalysisReport(BaseModel):
    task_id: str = ""
    task_type: str
    summary: str
    observed_facts: list[str]
    hypotheses: list[Hypothesis]
    evidence: list[Evidence]
    limitations: list[str]
    risk: dict | None = None
    requires_engineer_review: bool = True
    generated_by: Literal["llm", "deterministic_fallback"] = "deterministic_fallback"
    model_name: str | None = None
    prompt_version: str = ""
    rules_version: str | None = None
    reply_language: Literal["en", "zh-TW"] = "en"
