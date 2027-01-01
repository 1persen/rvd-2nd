#!/usr/bin/env python
"""Standalone Duitku reconciliation script for systemd timer.

Runs periodically (e.g., every minute) to check unknown/creating invoices.
Uses Redis lock to ensure only one instance runs at a time.
"""
import asyncio
import logging
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings
from app.core.database import async_session
from app.repositories import payment as payment_repo
from app.services import payment_service
from app.services.payment_service import _reconcile_lease_free
from app.services import leaderboard_service
from app.services import cache as cache_service
from datetime import datetime, timezone, timedelta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger(__name__)

RECONCILE_LOCK_KEY = "reconcile:duitku:lock"
RECONCILE_LOCK_TTL = 55  # seconds, less than timer interval (60s)


async def reconcile_pending_duitku_payments(limit: int = 50, window_hours: int = 6) -> int:
    """Find and reconcile pending Duitku invoices with unknown/creating state.

    Returns count of reconciled payments.
    """
    if not settings.DUITKU_MERCHANT_CODE or not settings.DUITKU_API_KEY:
        logger.debug("Duitku credentials not configured, skipping reconciliation")
        return 0

    if settings.midtrans_mock_enabled:
        logger.debug("Mock mode enabled, skipping reconciliation")
        return 0

    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    async with async_session() as session:
        stmt = (
            payment_repo.select_pending_duitku_candidates(session, limit, since)
        )
        rows = (await session.execute(stmt)).scalars().all()

        reconciled = 0
        for payment in rows:
            payload = payment.duitku_payload or {}
            inquiry_state = payload.get("_inquiry_state")
            if inquiry_state not in ("unknown", "creating"):
                continue
            if payload.get("_needs_manual_review"):
                continue
            # Check if lease is still active
            if not _reconcile_lease_free(payment, payload):
                continue

            try:
                result = await payment_service.reconcile_duitku_payment(session, payment.id)
                await session.commit()
                reconciled += 1
                if result.voted_now:
                    await leaderboard_service.schedule_push(payment.event_id)
                    await leaderboard_service.publish_support(session, payment)
            except Exception as exc:
                logger.warning("Reconciliation failed for payment %s: %s", payment.id, exc)
                await session.rollback()

        return reconciled


async def main() -> int:
    """Main entry point. Returns exit code."""
    import argparse
    parser = argparse.ArgumentParser(description="Duitku reconciliation")
    parser.add_argument("--limit", type=int, default=50, help="Max payments to reconcile")
    parser.add_argument("--window-hours", type=int, default=6, help="Hours to look back")
    parser.add_argument("--apply", action="store_true", help="Actually apply changes (default: dry-run)")
    # Only parse known args to avoid consuming pytest's args when imported
    args, _ = parser.parse_known_args()

    # Acquire Redis lock to prevent concurrent runs
    redis = await cache_service._get_redis()
    if redis is None:
        logger.info("Redis not available, skipping reconciliation")
        return 0
    lock_acquired = await redis.set(
        RECONCILE_LOCK_KEY,
        "1",
        nx=True,
        ex=RECONCILE_LOCK_TTL
    )

    if not lock_acquired:
        logger.info("Another reconciliation is running, skipping")
        return 0

    try:
        count = await reconcile_pending_duitku_payments(limit=args.limit, window_hours=args.window_hours)
        if count > 0:
            logger.info("Reconciled %d pending Duitku payments", count)
        return 0
    except Exception as exc:
        logger.error("Reconciliation failed: %s", exc, exc_info=True)
        return 1
    finally:
        await redis.delete(RECONCILE_LOCK_KEY)
        await redis.close()


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
