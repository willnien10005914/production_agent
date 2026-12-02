"""Reverse-proxy the local LLM so Llama Chat can use same-origin /v1, /props, etc.

Supports:
  - llama-server (Jetson / Ubuntu): proxy all paths upstream
  - Ollama (Windows default): OpenAI /v1 proxy + synthesized /props + /health
    so the Llama Chat UI does not show "Server unavailable"
"""
from __future__ import annotations

import json
import logging
from urllib.parse import urlsplit

import httpx
from fastapi import Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

log = logging.getLogger("app.llm_proxy")

PROXY_ROOTS = ("v1", "props", "models", "slots", "tools", "metrics", "health", "cors-proxy")

# Minimal chat template so Llama Chat treats the backend as chat-capable.
_QWEN_CHAT_TEMPLATE = (
    "{% for message in messages %}"
    "{% if message['role'] == 'system' %}{{ '<|im_start|>system\\n' + message['content'] + '<|im_end|>\\n' }}"
    "{% elif message['role'] == 'user' %}{{ '<|im_start|>user\\n' + message['content'] + '<|im_end|>\\n' }}"
    "{% elif message['role'] == 'assistant' %}{{ '<|im_start|>assistant\\n' + message['content'] + '<|im_end|>\\n' }}"
    "{% endif %}{% endfor %}"
    "{% if add_generation_prompt %}{{ '<|im_start|>assistant\\n' }}{% endif %}"
)


def llm_origin(base_url: str) -> str:
    """http://127.0.0.1:8080/v1 -> http://127.0.0.1:8080"""
    parts = urlsplit(base_url.rstrip("/"))
    path = parts.path
    if path.endswith("/v1"):
        path = path[: -len("/v1")] or ""
    return f"{parts.scheme}://{parts.netloc}{path}"


def is_ollama_backend(base_url: str) -> bool:
    """True when LLM_BASE_URL points at Ollama (default port 11434)."""
    parts = urlsplit(base_url.rstrip("/"))
    hostport = (parts.netloc or "").lower()
    return hostport.endswith(":11434") or hostport == "11434" or "ollama" in hostport


def _hop_headers(request: Request) -> dict[str, str]:
    skip = {"host", "content-length", "connection", "transfer-encoding"}
    return {k: v for k, v in request.headers.items() if k.lower() not in skip}


async def _ollama_reachable(origin: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{origin}/v1/models")
            return r.status_code < 500
    except httpx.HTTPError:
        return False


def _synthetic_props(model: str) -> dict:
    """Shape matching llama-server GET /props so Llama Chat initializes."""
    return {
        "default_generation_settings": {
            "id": 0,
            "id_task": -1,
            "n_ctx": 8192,
            "speculative": False,
            "is_processing": False,
            "params": {
                "n_predict": -1,
                "temperature": 0.8,
                "top_k": 40,
                "top_p": 0.95,
                "min_p": 0.05,
                "repeat_penalty": 1.1,
                "stream": True,
            },
            "prompt": "",
            "next_token": {
                "has_next_token": True,
                "has_new_line": False,
                "n_remain": -1,
                "n_decoded": 0,
                "stopping_word": "",
            },
        },
        "total_slots": 1,
        "model_path": model,
        "model_alias": model,
        "chat_template": _QWEN_CHAT_TEMPLATE,
        "chat_template_caps": {
            "supports_tools": False,
            "supports_parallel_tool_calls": False,
            "supports_tool_calls": False,
        },
        "modalities": {"vision": False, "audio": False},
        "build_info": "ollama-compat",
        "is_sleeping": False,
    }


async def _maybe_ollama_shim(request: Request, full_path: str) -> Response | None:
    """Return a response for llama-server-only paths when using Ollama; else None."""
    settings = request.app.state.settings
    if not is_ollama_backend(settings.llm_base_url):
        return None

    origin = llm_origin(settings.llm_base_url)
    root = full_path.split("/", 1)[0]

    if root == "props" and request.method in {"GET", "HEAD"}:
        if not await _ollama_reachable(origin):
            return JSONResponse(
                {"error": "Ollama unreachable", "hint": "Start Ollama Desktop or `ollama serve`"},
                status_code=502,
            )
        return JSONResponse(_synthetic_props(settings.llm_model))

    if root == "health" and request.method in {"GET", "HEAD"}:
        ok = await _ollama_reachable(origin)
        return JSONResponse(
            {"status": "ok" if ok else "error", "backend": "ollama"},
            status_code=200 if ok else 503,
        )

    # Benign empty responses for UI probes that only exist on llama-server.
    if root in {"slots", "metrics"} and request.method in {"GET", "HEAD"}:
        return JSONResponse([] if root == "slots" else {})

    return None


async def _proxy_http(request: Request, full_path: str) -> Response:
    shim = await _maybe_ollama_shim(request, full_path)
    if shim is not None:
        return shim

    settings = request.app.state.settings
    origin = llm_origin(settings.llm_base_url)
    url = f"{origin}/{full_path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"
    body = await request.body()

    # Llama Chat may send a GGUF path as model id; force configured Ollama model name.
    if (
        is_ollama_backend(settings.llm_base_url)
        and full_path.startswith("v1/chat/completions")
        and body
    ):
        try:
            payload = json.loads(body)
            if isinstance(payload, dict):
                payload["model"] = settings.llm_model
                body = json.dumps(payload).encode("utf-8")
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError):
            pass

    headers = _hop_headers(request)
    if settings.llm_api_key and "authorization" not in {k.lower() for k in headers}:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"

    client = httpx.AsyncClient(timeout=None)
    try:
        upstream = await client.send(
            client.build_request(request.method, url, content=body, headers=headers),
            stream=True,
        )
    except httpx.HTTPError as exc:
        await client.aclose()
        log.warning("LLM proxy error %s %s: %s", request.method, url, exc)
        return Response(content=f"LLM upstream unreachable: {exc}", status_code=502)

    excluded = {"content-encoding", "content-length", "transfer-encoding", "connection"}
    out_headers = {k: v for k, v in upstream.headers.items() if k.lower() not in excluded}
    media = upstream.headers.get("content-type", "")

    async def stream_close():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    if "text/event-stream" in media or "text/event-stream" in request.headers.get("accept", ""):
        return StreamingResponse(
            stream_close(),
            status_code=upstream.status_code,
            headers=out_headers,
            media_type=media or "text/event-stream",
        )

    try:
        content = await upstream.aread()
    finally:
        await upstream.aclose()
        await client.aclose()
    return Response(content=content, status_code=upstream.status_code, headers=out_headers)


def mount_llm_proxy(app) -> None:
    for root in PROXY_ROOTS:
        app.add_api_route(
            f"/{root}",
            _make_http_handler(root),
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
            include_in_schema=False,
        )
        app.add_api_route(
            f"/{root}/{{full_path:path}}",
            _make_http_handler(root),
            methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
            include_in_schema=False,
        )


def _make_http_handler(root: str):
    async def handler(request: Request, full_path: str = "") -> Response:
        path = root if not full_path else f"{root}/{full_path}"
        return await _proxy_http(request, path)

    return handler
