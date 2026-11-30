"""FastAPI entrypoint.  Run: uvicorn app.main:app  (see run.sh)"""
from __future__ import annotations

import logging
import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from app.agent.controller import Controller
from app.agent.llm_provider import LLMProvider
from app.api import routes_analysis, routes_events, routes_health, routes_production, routes_skills
from app.api.routes_llm_proxy import mount_llm_proxy
from app.config import load_settings
from app.database.connection import migrate
from app.logging_config import setup_logging

log = logging.getLogger("app")
WEB_DIR = Path(__file__).resolve().parent / "web"
LLAMA_CHAT_DIR = WEB_DIR / "llama-chat"
PRODUCTION_DIR = WEB_DIR / "production"

# Ensure JS modules get the right type when served from disk.
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/manifest+json", ".webmanifest")


def create_app() -> FastAPI:
    settings = load_settings()
    setup_logging(settings.log_dir, settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        version = migrate(settings.db_path)
        log.info("DB ready (schema v%s) at %s", version, settings.db_path)
        if not settings.api_key:
            log.warning("AGENT_API_KEY is empty: API authentication is DISABLED. Use only on localhost.")
        if not (LLAMA_CHAT_DIR / "index.html").is_file():
            log.warning("Llama Chat UI not built yet (missing %s). Run scripts/build_llama_chat.sh", LLAMA_CHAT_DIR)
        yield

    app = FastAPI(title="Production AI Agent", version="0.1.0", lifespan=lifespan)
    llm = LLMProvider(
        settings.llm_base_url,
        settings.llm_model,
        settings.llm_api_key,
        settings.llm_enabled,
        settings.llm_output_mode,
    )
    app.state.settings = settings
    app.state.llm = llm
    migrate(settings.db_path)
    app.state.controller = Controller(settings, llm)

    for r in (
        routes_health.router,
        routes_events.router,
        routes_production.router,
        routes_analysis.router,
        routes_skills.router,
    ):
        app.include_router(r)

    mount_llm_proxy(app)

    @app.get("/production", include_in_schema=False)
    @app.get("/production/", include_in_schema=False)
    def production_dashboard():
        return FileResponse(PRODUCTION_DIR / "index.html")

    @app.get("/production/skills", include_in_schema=False)
    def production_skills():
        return FileResponse(PRODUCTION_DIR / "skills.html")

    @app.get("/legacy", include_in_schema=False)
    def legacy_dashboard():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/", include_in_schema=False)
    def unified_index():
        # Intentionally no COEP/COOP: those headers break the production side panel iframe.
        index = LLAMA_CHAT_DIR / "index.html"
        if index.is_file():
            return FileResponse(index)
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/{asset_path:path}", include_in_schema=False)
    def llama_chat_assets(asset_path: str):
        # Do not steal API / production / proxied llama paths (those are registered above,
        # but keep an explicit deny list for clarity if routing order changes).
        first = asset_path.split("/", 1)[0]
        if first in {
            "api",
            "production",
            "legacy",
            "v1",
            "props",
            "models",
            "slots",
            "tools",
            "metrics",
            "health",
            "cors-proxy",
            "docs",
            "openapi.json",
            "redoc",
        }:
            raise HTTPException(status_code=404)
        if not (LLAMA_CHAT_DIR / "index.html").is_file():
            raise HTTPException(status_code=404)
        candidate = (LLAMA_CHAT_DIR / asset_path).resolve()
        try:
            candidate.relative_to(LLAMA_CHAT_DIR.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=404) from exc
        if not candidate.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(candidate)

    return app


app = create_app()
