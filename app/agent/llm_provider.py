"""LLM adapter. Everything runtime-specific lives here (spec section 3):
swap Ollama / llama.cpp / vLLM by changing LLM_BASE_URL + LLM_MODEL only.

PydanticAI is imported lazily so ingestion/analytics keep working even if it is missing or broken."""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request

from app.agent.output_schemas import LLMExplanation
from app.agent.policies import SYSTEM_PROMPT

log = logging.getLogger(__name__)


class LLMUnavailable(RuntimeError):
    pass


class LLMProvider:
    def __init__(self, base_url: str, model: str, api_key: str = "local", enabled: bool = True,
                 output_mode: str = "prompted"):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.enabled = enabled
        self.output_mode = output_mode

    # ---- health (does not need PydanticAI) ----
    def health(self, timeout: float = 3.0) -> dict:
        if not self.enabled:
            return {"enabled": False, "reachable": False, "model": self.model, "detail": "LLM disabled by config"}
        try:
            req = urllib.request.Request(self.base_url + "/models", headers={"Authorization": f"Bearer {self.api_key}"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            names = [m.get("id") for m in data.get("data", []) if m.get("id")]
            # llama-server often reports the GGUF filesystem path as the model id.
            # Accept exact match, basename/suffix match, or a single loaded model.
            available = None
            if names:
                wanted = self.model
                available = (
                    wanted in names
                    or any(n.endswith(wanted) or n.rstrip("/").endswith("/" + wanted) for n in names)
                    or any(n.rstrip("/").split("/")[-1].startswith(wanted) for n in names)
                    or len(names) == 1
                )
            return {"enabled": True, "reachable": True, "model": self.model,
                    "model_available": available, "available_models": names[:20]}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            return {"enabled": True, "reachable": False, "model": self.model, "detail": str(exc)}

    # ---- PydanticAI plumbing ----
    def _model(self):
        from pydantic_ai.providers.openai import OpenAIProvider
        try:
            from pydantic_ai.models.openai import OpenAIChatModel as ChatModel
        except ImportError:  # older pydantic-ai
            from pydantic_ai.models.openai import OpenAIModel as ChatModel
        return ChatModel(self.model, provider=OpenAIProvider(base_url=self.base_url, api_key=self.api_key))

    def _output_type(self):
        if self.output_mode == "prompted":
            try:
                from pydantic_ai import PromptedOutput
                return PromptedOutput(LLMExplanation)
            except ImportError:
                log.warning("PromptedOutput unavailable in this pydantic-ai; using tool-call output")
        return LLMExplanation

    async def explain(self, user_prompt: str, timeout: float) -> LLMExplanation:
        if not self.enabled:
            raise LLMUnavailable("LLM disabled by config")
        try:
            from pydantic_ai import Agent
            agent = Agent(self._model(), output_type=self._output_type(), system_prompt=SYSTEM_PROMPT, retries=1)
            result = await asyncio.wait_for(agent.run(user_prompt), timeout=timeout)
            return result.output
        except asyncio.TimeoutError as exc:
            raise LLMUnavailable(f"LLM timed out after {timeout:.0f}s") from exc
        except Exception as exc:  # connection refused, bad JSON after retries, tool-call unsupported...
            raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc

    async def general_answer(self, question: str, timeout: float) -> str:
        """Safe general Q&A: no production tools, no production data."""
        if not self.enabled:
            raise LLMUnavailable("LLM disabled by config")
        try:
            from pydantic_ai import Agent
            agent = Agent(self._model(), output_type=str, retries=1, system_prompt=(
                "You answer general manufacturing-test questions. You have NO access to production data or "
                "tools. If asked for production numbers, say you must run an analysis task instead. "
                "Never suggest or issue production-control commands. Keep answers short. "
                "Reply in the same language as the question; if Chinese, use Traditional Chinese (繁體中文)."))
            result = await asyncio.wait_for(agent.run(question), timeout=timeout)
            return result.output
        except asyncio.TimeoutError as exc:
            raise LLMUnavailable(f"LLM timed out after {timeout:.0f}s") from exc
        except Exception as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc
