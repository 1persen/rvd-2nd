"""FastAPI lifespan for application startup/shutdown.

Reconciliation is handled by external systemd timer running scripts/reconcile_duitku.py,
not by an in-process scheduler.
"""
import logging
from contextlib import asynccontextmanager

from app.core.config import settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    """FastAPI lifespan - simple startup/shutdown logging."""
    logger.info("Application starting: %s v%s", settings.APP_NAME, settings.APP_VERSION)
    logger.info("Duitku reconciliation: external (systemd timer -> scripts/reconcile_duitku.py)")

    yield

    logger.info("Application shutting down")