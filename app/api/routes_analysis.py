from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.agent import router as task_router
from app.agent.controller import TaskError
from app.agent.llm_provider import LLMUnavailable
from app.api.deps import require_key
from app.schemas import AnalyzeRequest, ChatRequest

router = APIRouter(prefix="/api/v1/agent", tags=["agent"], dependencies=[Depends(require_key)])


@router.post("/analyze")
async def analyze(req: AnalyzeRequest, request: Request):
    params = req.model_dump(exclude={"task_type", "request_text", "requested_by"}, exclude_none=True)
    try:
        return await request.app.state.controller.run(req.task_type, req.request_text, params, req.requested_by)
    except TaskError as exc:
        raise HTTPException(exc.status, str(exc))


@router.post("/chat")
async def chat(req: ChatRequest, request: Request):
    ctrl = request.app.state.controller
    task_type = task_router.route(req.message)
    if task_type is None:  # safe general Q&A: no production tools / data
        try:
            ans = await request.app.state.llm.general_answer(req.message, timeout=ctrl.s.analysis_timeout_s)
            return {"mode": "general", "answer": ans, "note": "General answer; no production data was used."}
        except LLMUnavailable as exc:
            return {"mode": "general", "answer": None, "note": f"LLM unavailable ({exc}). Try asking for an analysis "
                    "(yield, multi-up, fixture, risk, daily summary, log analysis)."}
    params = task_router.extract_params(req.message)
    try:
        out = await ctrl.run(task_type, req.message, params, req.requested_by)
    except TaskError as exc:
        raise HTTPException(exc.status, str(exc))
    return {"mode": "analysis", "routed_task_type": task_type, "parameters": params, **out}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, request: Request):
    t = request.app.state.controller.get_task(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    return t
