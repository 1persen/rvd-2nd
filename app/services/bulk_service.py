"""
Bulk actions service for teams and payments.
Validates per-item actions, applies business rules, records audit logs, and returns structured success/failure results.
"""
import logging
from typing import List, Dict, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import Request

from app.models.team import Team
from app.models.payment import Payment
from app.services import payment_service, event_service
from app.services import audit_service
from app.enums.payment_status import PaymentStatus

logger = logging.getLogger(__name__)


async def bulk_action_teams(
    session: AsyncSession,
    *,
    action: str,
    ids: List[str],
    reason: Optional[str] = None,
    request: Optional[Request] = None,
) -> Dict[str, Any]:
    if not ids:
        return {"requested": 0, "succeeded": 0, "failed": []}
    if len(ids) > 200:
        return {"error": "Maksimal 200 item per batch bulk action"}

    succeeded = 0
    failed = []

    for team_id in ids:
        try:
            team = await session.get(Team, team_id)
            if not team or team.deleted_at is not None:
                failed.append({"id": team_id, "reason": "Tim tidak ditemukan"})
                continue

            if action == "verify":
                team.is_active = True
                await session.flush()
                await audit_service.record(
                    session,
                    action="team.bulk_verify",
                    request=request,
                    entity_type="team",
                    entity_id=team_id,
                    detail={"reason": reason},
                )
                succeeded += 1
            elif action == "delete":
                await event_service.soft_delete_team(session, team.event_id, team_id)
                await audit_service.record(
                    session,
                    action="team.bulk_delete",
                    request=request,
                    entity_type="team",
                    entity_id=team_id,
                    detail={"reason": reason},
                )
                succeeded += 1
            else:
                failed.append({"id": team_id, "reason": f"Aksi tidak dikenal: {action}"})
        except Exception as exc:
            logger.exception("Error bulk action team %s: %s", team_id, exc)
            failed.append({"id": team_id, "reason": str(exc)})

    return {
        "requested": len(ids),
        "succeeded": succeeded,
        "failed": failed,
    }


async def bulk_action_payments(
    session: AsyncSession,
    *,
    action: str,
    ids: List[str],
    reason: Optional[str] = None,
    request: Optional[Request] = None,
) -> Dict[str, Any]:
    """Bulk actions for payments: verify (confirm_success), cancel (reject)."""
    from datetime import datetime, timezone
    from app.services.payment_service import (
        process_successful_payment,
        ReconcileVerdict,
    )
    from app.enums.payment_gateway import PaymentGateway

    if not ids:
        return {"requested": 0, "succeeded": 0, "failed": []}
    if len(ids) > 200:
        return {"error": "Maksimal 200 item per batch bulk action"}

    if action == "delete":
        return {"error": "Pembayaran tidak dapat dihapus (aturan bisnis no hard delete)"}

    succeeded = 0
    failed = []

    for payment_id in ids:
        try:
            payment = await session.get(Payment, payment_id)
            if not payment:
                failed.append({"id": payment_id, "reason": "Pembayaran tidak ditemukan"})
                continue

            if action == "verify" or action == "confirm_success":
                # Verify as success (similar to resolve_payment confirm_paid)
                if payment.status == PaymentStatus.SUCCESS:
                    failed.append({"id": payment_id, "reason": "Pembayaran sudah lunas"})
                    continue
                if payment.status not in (
                    PaymentStatus.PENDING,
                    PaymentStatus.EXPIRED,
                    PaymentStatus.CANCELED,
                ):
                    failed.append({"id": payment_id, "reason": f"Status {payment.status.value} tidak dapat dikonfirmasi"})
                    continue
                if (
                    payment.payment_gateway == PaymentGateway.DUITKU
                    and not payment.duitku_reference
                ):
                    failed.append({"id": payment_id, "reason": "Invoice belum punya referensi pembayaran; periksa status ke provider terlebih dahulu"})
                    continue

                now = datetime.now(timezone.utc)
                resolution = {"action": "confirm_paid", "reason": reason or "Bulk manual confirm", "at": now.isoformat()}
                payment.status = PaymentStatus.SUCCESS
                payment.paid_at = payment.paid_at or now
                payment.settled_at = payment.settled_at or now
                payment.duitku_payload = {
                    **(payment.duitku_payload or {}),
                    "_needs_manual_review": False,
                    "_manual_resolution": resolution,
                }
                await session.flush()
                await process_successful_payment(session, payment)
                await session.flush()

                await audit_service.record(
                    session,
                    action="payment.bulk_confirm",
                    request=request,
                    entity_type="payment",
                    entity_id=payment_id,
                    detail={"status": PaymentStatus.SUCCESS.value, "reason": reason},
                )
                succeeded += 1

            elif action == "cancel" or action == "reject":
                # Cancel/reject (similar to resolve_payment cancel_unpaid)
                if payment.status == PaymentStatus.CANCELED:
                    failed.append({"id": payment_id, "reason": "Pembayaran sudah dibatalkan"})
                    continue
                if payment.status == PaymentStatus.FAILED:
                    failed.append({"id": payment_id, "reason": "Pembayaran sudah gagal"})
                    continue
                if payment.payment_gateway == PaymentGateway.DUITKU and payment.duitku_reference:
                    failed.append({"id": payment_id, "reason": "Invoice sudah memiliki referensi Duitku; tidak dapat dibatalkan secara bulk"})
                    continue

                payload = dict(payment.duitku_payload or {})
                absent_verdict = payload.get("_last_verdict") == ReconcileVerdict.ABSENT_CONFIRMED.value
                if payment.status != PaymentStatus.PENDING or (payment.duitku_reference and not absent_verdict):
                    failed.append({"id": payment_id, "reason": "Invoice hanya bisa dibatalkan bila belum ada referensi atau provider menyatakan tidak bisa dibayar"})
                    continue

                resolution = {"action": "cancel", "reason": reason or "Bulk manual cancel", "at": datetime.now(timezone.utc).isoformat()}
                payment.status = PaymentStatus.CANCELED
                payment.idempotency_key = None
                payload["_needs_manual_review"] = False
                payload["_inquiry_state"] = "rejected"
                payload["_manual_resolution"] = resolution
                payment.duitku_payload = payload
                await session.flush()

                await audit_service.record(
                    session,
                    action="payment.bulk_cancel",
                    request=request,
                    entity_type="payment",
                    entity_id=payment_id,
                    detail={"status": PaymentStatus.CANCELED.value, "reason": reason},
                )
                succeeded += 1

            else:
                failed.append({"id": payment_id, "reason": f"Aksi pembayaran tidak dikenal: {action}"})
        except Exception as exc:
            logger.exception("Error bulk action payment %s: %s", payment_id, exc)
            failed.append({"id": payment_id, "reason": str(exc)})

    return {
        "requested": len(ids),
        "succeeded": succeeded,
        "failed": failed,
    }
