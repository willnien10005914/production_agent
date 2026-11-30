"""List installed skills (SKILL.md) and fixed production tools; invoke tools for UI testing."""
from __future__ import annotations

import inspect
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import require_key
from app.tools.production_tools import TOOLS
from app.utils import parse_time, to_iso, utc_now

router = APIRouter(prefix="/api/v1", tags=["skills"], dependencies=[Depends(require_key)])

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"


@router.get("/skills")
def list_skills() -> dict:
    skills = []
    if SKILLS_DIR.is_dir():
        for path in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            title_m = re.search(r"^#\s+(.+)$", text, flags=re.M)
            skills.append(
                {
                    "id": path.parent.name,
                    "title": title_m.group(1).strip() if title_m else path.parent.name,
                    "path": str(path.relative_to(SKILLS_DIR.parent)),
                    "preview": text.strip()[:1200],
                }
            )
    tools = []
    for name, fn in sorted(TOOLS.items()):
        sig = inspect.signature(fn)
        params = []
        for pname, param in sig.parameters.items():
            if pname == "ctx":
                continue
            params.append(
                {
                    "name": pname,
                    "required": param.default is inspect.Parameter.empty,
                    "default": None if param.default is inspect.Parameter.empty else param.default,
                }
            )
        tools.append({"name": name, "doc": (fn.__doc__ or "").strip(), "params": params})
    return {"skills": skills, "tools": tools}


class ToolInvokeBody(BaseModel):
    tool: str
    hours: float = Field(24, gt=0, le=744)
    start: str | None = None
    end: str | None = None
    station_id: str | None = None
    by: str | None = None
    test_item: str | None = None
    panel_id: str | None = None
    fixture_id: str | None = None
    lookback_days: int | None = None
    limit: int | None = None


@router.post("/tools/invoke")
def invoke_tool(request: Request, body: ToolInvokeBody) -> dict[str, Any]:
    """Direct FastAPI tool test used by the New agent → Tools panel."""
    fn = TOOLS.get(body.tool)
    if fn is None:
        raise HTTPException(404, f"Unknown tool: {body.tool}")

    try:
        if body.start and body.end:
            start, end = to_iso(parse_time(body.start)), to_iso(parse_time(body.end))
        else:
            e = utc_now() + timedelta(seconds=1)
            s = e - timedelta(hours=body.hours)
            start, end = to_iso(s), to_iso(e)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    ctx = request.app.state.controller.ctx
    kwargs: dict[str, Any] = {"start": start, "end": end}
    if body.station_id is not None:
        kwargs["station_id"] = body.station_id
    if body.by is not None:
        kwargs["by"] = body.by
    if body.test_item is not None:
        kwargs["test_item"] = body.test_item
    if body.panel_id is not None:
        kwargs["panel_id"] = body.panel_id
    if body.fixture_id is not None:
        kwargs["fixture_id"] = body.fixture_id
    if body.lookback_days is not None:
        kwargs["lookback_days"] = body.lookback_days
    if body.limit is not None:
        kwargs["limit"] = body.limit

    # Drop kwargs the tool does not accept.
    accepted = set(inspect.signature(fn).parameters) - {"ctx"}
    kwargs = {k: v for k, v in kwargs.items() if k in accepted}

    try:
        result = fn(ctx, **kwargs)
    except Exception as exc:  # noqa: BLE001 — surface tool errors to the UI tester
        raise HTTPException(400, f"{type(exc).__name__}: {exc}") from exc

    return {"tool": body.tool, "window": {"start": start, "end": end}, "result": result}
