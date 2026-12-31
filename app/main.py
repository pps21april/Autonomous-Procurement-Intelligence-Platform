"""FastAPI application factory and entrypoint for ProcureAI."""

import asyncio
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

# psycopg v3 async (used by LangGraph AsyncPostgresSaver) requires SelectorEventLoop on Windows.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from app.api import (
    analysis_routes,
    approval_routes,
    auth_routes,
    extraction_routes,
    health_routes,
    procurement_routes,
    quotation_routes,
    retrieval_routes,
    vendor_routes,
)
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.database.session import dispose_engine, get_session_factory
from app.services.analysis_service import recover_stale_runs
from app.services.checkpointer import close_checkpointer, init_checkpointer

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage startup security checks, logging, checkpointer, stale-run recovery, and shutdown."""
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_runtime_security()
    await init_checkpointer(settings)
    if settings.app_env != "test":
        try:
            await recover_stale_runs(get_session_factory())
        except Exception:
            logger.exception("startup_stale_run_recovery_failed")
    yield
    await close_checkpointer()
    await dispose_engine()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()
    app = FastAPI(
        title=f"{settings.app_name} API",
        description=(
            "Enterprise AI Procurement & Vendor Intelligence Platform — "
            "Day 5 hardened backend with JWT/RBAC (separation of duties), classified retries "
            "and timeouts, node-level execution tracking, checkpoint resume (/retry), stale-run "
            "recovery, report downloads, and CORS."
        ),
        version=settings.app_version,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_allowed_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID", "Content-Disposition"],
    )
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    api_v1 = APIRouter(prefix=settings.api_v1_prefix)
    api_v1.include_router(health_routes.router)
    api_v1.include_router(auth_routes.router)
    api_v1.include_router(procurement_routes.router)
    api_v1.include_router(vendor_routes.router)
    api_v1.include_router(quotation_routes.router)
    api_v1.include_router(extraction_routes.router)
    api_v1.include_router(retrieval_routes.router)
    api_v1.include_router(analysis_routes.router)
    api_v1.include_router(approval_routes.router)
    app.include_router(api_v1)

    return app


app = create_app()
