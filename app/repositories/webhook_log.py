"""
Webhook log repository — immutable records of incoming webhook payloads.
"""
from datetime import datetime, timezone
from typing import Optional, Sequence

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.webhook_log import WebhookLog
from app.utils import new_id


async def create_log(
    session: AsyncSession,
    *,
    payment_id: Optional[str],
    payload: dict,
    signature: Optional[str] = None,
    is_valid: bool = True,
    provider: str = "midtrans",
    merchant_order_id: Optional[str] = None,
) -> WebhookLog:
    log = WebhookLog(
        id=new_id("wlog"),
        payment_id=payment_id,
        merchant_order_id=merchant_order_id,
        provider=provider,
        payload=payload,
        signature=signature,
        is_valid=is_valid,
    )
    session.add(log)
    await session.flush()
    return log


async def mark_processed(session: AsyncSession, log_id: str, status: str) -> None:
    """Set processed_at dan status pada satu baris inbox."""
    await session.execute(
        update(WebhookLog)
        .where(WebhookLog.id == log_id)
        .values(processed_at=datetime.now(timezone.utc), status=status)
    )


async def attach_payment(session: AsyncSession, log_id: str, payment_id: str) -> None:
    """Hubungkan baris inbox ke payment setelah pencocokan berhasil."""
    await session.execute(
        update(WebhookLog)
        .where(WebhookLog.id == log_id)
        .values(payment_id=payment_id)
    )


async def list_by_payment(
    session: AsyncSession, payment_id: str
) -> Sequence[WebhookLog]:
    stmt = (
        select(WebhookLog)
        .where(WebhookLog.payment_id == payment_id)
        .order_by(WebhookLog.received_at.desc())
    )
    result = await session.execute(stmt)
    return result.scalars().all()


async def get_webhook_log(
    session: AsyncSession, log_id: str, for_update: bool = False
) -> Optional[WebhookLog]:
    if for_update:
        stmt = (
            select(WebhookLog)
            .where(WebhookLog.id == log_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        result = await session.execute(stmt)
        return result.scalar_one_or_none()
    # populate_existing: pembacaan ulang setelah commit session lain / UPDATE
    # bulk (mark_retry) tidak boleh menerima objek usang dari identity map.
    stmt = (
        select(WebhookLog)
        .where(WebhookLog.id == log_id)
        .execution_options(populate_existing=True)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_webhook_logs(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    provider: Optional[str] = None,
    payment_id: Optional[str] = None,
    merchant_order_id: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> Sequence[WebhookLog]:
    """Filter opsional + pagination, meniru pola list_payments."""
    stmt = select(WebhookLog).order_by(WebhookLog.received_at.desc())
    if status:
        stmt = stmt.where(WebhookLog.status == status)
    if provider:
        stmt = stmt.where(WebhookLog.provider == provider)
    if payment_id:
        stmt = stmt.where(WebhookLog.payment_id == payment_id)
    if merchant_order_id:
        stmt = stmt.where(WebhookLog.merchant_order_id == merchant_order_id)
    stmt = stmt.limit(limit).offset(offset)
    result = await session.execute(stmt)
    return result.scalars().all()


async def count_webhook_logs(
    session: AsyncSession,
    *,
    status: Optional[str] = None,
    provider: Optional[str] = None,
    payment_id: Optional[str] = None,
    merchant_order_id: Optional[str] = None,
) -> int:
    stmt = select(func.count(WebhookLog.id))
    if status:
        stmt = stmt.where(WebhookLog.status == status)
    if provider:
        stmt = stmt.where(WebhookLog.provider == provider)
    if payment_id:
        stmt = stmt.where(WebhookLog.payment_id == payment_id)
    if merchant_order_id:
        stmt = stmt.where(WebhookLog.merchant_order_id == merchant_order_id)
    result = await session.execute(stmt)
    return result.scalar_one()


async def mark_retry(
    session: AsyncSession,
    log_id: str,
    *,
    next_retry_at: Optional[datetime],
) -> int:
    """retry_count += 1 dan set next_retry_at (None saat retry berhasil)."""
    result = await session.execute(
        update(WebhookLog)
        .where(WebhookLog.id == log_id)
        .values(
            retry_count=WebhookLog.retry_count + 1,
            next_retry_at=next_retry_at,
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount
