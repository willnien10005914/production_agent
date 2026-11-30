"""FastAPI entrypoint.  Run: uvicorn app.main:app  (see run.sh)"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.agent.controller import Controller
from app.agent.llm_provider import LLMProvider
from app.api import routes_analysis, routes_events, routes_health, routes_production
from app.config import load_settings
from app.database.connection import migrate
from app.logging_config import setup_logging

log = logging.getLogger("app")
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")


def create_app() -> FastAPI:
    settings = load_settings()
    setup_logging(settings.log_dir, settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        version = migrate(settings.db_path)
        log.info("DB ready (schema v%s) at %s", version, settings.db_path)
        if not settings.api_key:
            log.warning("AGENT_API_KEY is empty: API authentication is DISABLED. Use only on localhost.")
        yield

    app = FastAPI(title="Production AI Agent", version="0.1.0", lifespan=lifespan)
    llm = LLMProvider(settings.llm_base_url, settings.llm_model, settings.llm_api_key,
                      settings.llm_enabled, settings.llm_output_mode)
    app.state.settings = settings
    app.state.llm = llm
    migrate(settings.db_path)  # also at construction so tests / TestClient w/o lifespan work
    app.state.controller = Controller(settings, llm)
    for r in (routes_health.router, routes_events.router, routes_production.router, routes_analysis.router):
        app.include_router(r)

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(os.path.join(WEB_DIR, "index.html"))

    return app


app = create_app()
