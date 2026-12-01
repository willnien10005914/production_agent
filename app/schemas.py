"""API request models (Pydantic). The /events/batch endpoint intentionally takes a raw JSON object
so that ONE bad event is rejected individually instead of failing the whole batch with a 422."""
from __future__ import annotations

from pydantic import BaseModel, Field


class AnalyzeAttachment(BaseModel):
    """Chat-uploaded FCT / log file for single-file (or multi-file) analysis."""

    name: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=2_000_000)


class AnalyzeRequest(BaseModel):
    task_type: str
    request_text: str = ""
    hours: float | None = Field(default=None, gt=0, le=744)
    start: str | None = None
    end: str | None = None
    station_id: str | None = None
    panel_id: str | None = None
    fixture_id: str | None = None
    requested_by: str = "engineer"
    attachments: list[AnalyzeAttachment] | None = Field(default=None, max_length=5)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    requested_by: str = "engineer"
