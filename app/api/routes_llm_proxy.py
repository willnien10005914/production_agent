"""Reverse-proxy llama-server so Llama Chat can use same-origin /v1, /props, etc."""
from __future__ import annotations

import logging
from urllib.parse import urlsplit

import httpx
from fastapi import Request, Response
from fastapi.responses import StreamingResponse

log = logging.getLogger("app.llm_proxy")

PROXY_ROOTS = ("v1", "props", "models", "slots", "tools", "metrics", "health", "cors-proxy")


def llm_origin(base_url: str) -> str:
    """http://127.0.0.1:8080/v1 -> http://127.0.0.1:8080"""
    parts = urlsplit(base_url.rstrip("/"))
    path = parts.path
    if path.endswith("/v1"):
        path = path[: -len("/v1")] or ""
    return f"{parts.scheme}://{parts.netloc}{path}"


def _hop_headers(request: Request) -> dict[str, str]:
    skip = {"host", "content-length", "connection", "transfer-encoding"}
    return {k: v for k, v in request.headers.items() if k.lower() not in skip}


async def _proxy_http(request: Request, full_path: str) -> Response:
    settings = request.app.state.settings
    origin = llm_origin(settings.llm_base_url)
    url = f"{origin}/{full_path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"
    body = await request.body()
    client = httpx.AsyncClient(timeout=None)
    try:
        upstream = await client.send(
            client.build_request(request.method, url, content=body, headers=_hop_headers(request)),
            stream=True,
        )
    except httpx.HTTPError as exc:
        await client.aclose()
        log.warning("llama-server proxy error %s %s: %s", request.method, url, exc)
        return Response(content=f"llama-server unreachable: {exc}", status_code=502)

    excluded = {"content-encoding", "content-length", "transfer-encoding", "connection"}
    headers = {k: v for k, v in upstream.headers.items() if k.lower() not in excluded}
    media = upstream.headers.get("content-type", "")

    async def stream_close():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    if "text/event-stream" in media or request.headers.get("accept", "").find("text/event-stream") >= 0:
        return StreamingResponse(stream_close(), status_code=upstream.status_code, headers=headers, media_type=media or "text/event-stream")

    # Non-streaming: buffer then close
    try:
        content = await upstream.aread()
    finally:
        await upstream.aclose()
        await client.aclose()
    return Response(content=content, status_code=upstream.status_code, headers=headers)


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
