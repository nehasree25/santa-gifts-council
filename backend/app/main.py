"""FastAPI application setup and simple service-status endpoints."""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

import app.models  # Importing the models registers their tables with Base.metadata.
from app.core.config import settings
from app.database.connection import Base, engine
from app.database.migrations import (
    add_gift_suggestion_history_fields,
    add_gift_suggestion_image_url,
    drop_gift_image_cache,
)
from app.routers.history import router as history_router
from app.routers.recommendation import router as recommendation_router
from app.services.groq_service import groq_service

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    """Create missing database tables before serving requests."""
    Base.metadata.create_all(bind=engine)
    drop_gift_image_cache(engine)
    add_gift_suggestion_image_url(engine)
    add_gift_suggestion_history_fields(engine)
    try:
        yield
    finally:
        await groq_service.close()


app = FastAPI(
    title=settings.app_name,
    debug=settings.debug,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(recommendation_router)
app.include_router(history_router)


@app.exception_handler(SQLAlchemyError)
async def handle_database_error(
    request: Request, exception: SQLAlchemyError
) -> JSONResponse:
    """Log database failures without returning internal details to API clients."""
    logger.exception("Database request failed", exc_info=exception)
    return JSONResponse(
        status_code=500,
        content={"detail": "A database error occurred."},
    )


@app.get("/")
def root() -> dict[str, str]:
    """Return a short welcome message."""
    return {
        "message": f"Welcome to {settings.app_name}!",
        "docs": "/docs",
    }


@app.get("/health")
def health_check() -> dict[str, str]:
    """Report that the API process is responding."""
    return {"status": "healthy", "application": settings.app_name}
