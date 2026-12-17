"""
Admin API — dashboard stats, payments, audit logs, Excel export.
Semua endpoint admin butuh JWT authentication.

Legacy session-based auth is deprecated but still available at /api/v1/auth/*.
"""
from datetime import datetime, timedelta, timezone
import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.enums.payment_gateway import PaymentGateway
from app.enums.payment_status import PaymentStatus
from app.models.supporter import SUPPORTER_TAGS
from app.repositories import audit_log as audit_repo
from app.repositories import event as event_repo
from app.repositories import payment as payment_repo
from app.repositories import supporter as supporter_repo
from app.repositories import team as team_repo
from app.repositories import user as user_repo
from app.repositories import vote_log as vote_log_repo
from app.repositories import webhook_log as webhook_log_repo
from app.routers.deps import get_current_admin_jwt
from app.schemas.common import ok
from app.services import audit_service
from app.services import duitku_service
from app.services import export_service
from app.services import leaderboard_service
from app.services import payment_service
from app.services.vote_service import process_successful_payment

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(get_current_admin_jwt)],
)


@router.get("/dashboard")
async def dashboard(
    event_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
):
    events = await event_repo.list_events(session, limit=100)
    if not events:
        return ok({"events": 0, "teams": 0, "payments": 0, "votes": 0, "users": 0})

    target_id = event_id or (events[0].id if events else None)
    # One GROUP BY instead of loading every payment row (with JSON payloads).
    summary = await payment_repo.status_summary(session, target_id)

    def count(status: PaymentStatus) -> int:
        return summary.get(status, (0, 0))[0]

    success_count = count(PaymentStatus.SUCCESS)
    total_amount = summary.get(PaymentStatus.SUCCESS, (0, 0))[1]
    total_votes = await vote_log_repo.get_total_votes(session, event_id=target_id)
    users = await user_repo.list_users(session)

    target_event = await event_repo.get_event(session, target_id) if target_id else None

    return ok(
        {
            "events": len(events),
            "teams": len(await team_repo.list_teams(session, target_id)) if target_id else 0,
            "payments": sum(c for c, _ in summary.values()),
            "successful_payments": success_count,
            "total_amount": total_amount,
            "votes": total_votes,
            "users": len(users),
            "current_event_id": target_id,
            "event_name": target_event.name if target_event else None,
            "event_status": target_event.status.value if target_event else None,
            "pending_payments": count(PaymentStatus.PENDING),
            "failed_payments": count(PaymentStatus.FAILED),
            "expired_payments": count(PaymentStatus.EXPIRED),
            "canceled_payments": count(PaymentStatus.CANCELED),
        }
    )


@router.get("/payments")
async def list_payments(
    event_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    inquiry_state: str | None = Query(default=None),
    needs_review: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
):
    status_enum = PaymentStatus(status) if status else None
    offset = (page - 1) * per_page
    payments = await payment_repo.list_payments(session, event_id=event_id, status=status_enum, limit=per_page, offset=offset)
    total = await payment_repo.count_payments(session, event_id=event_id, status=status_enum)
    result = []
    for payment in payments:
        duitku_payload = payment.duitku_payload or {}
        # Filter JSON dilakukan di Python (bukan SQL) agar dialect-safe.
        if inquiry_state is not None and duitku_payload.get("_inquiry_state") != inquiry_state:
            continue
        if needs_review is not None and bool(duitku_payload.get("_needs_manual_review")) != needs_review:
            continue
        team = await team_repo.get_team(session, payment.team_id)
        event = await event_repo.get_event(session, payment.event_id)
        result.append(
            {
                "id": payment.id,
                "event_id": payment.event_id,
                "event_name": event.name if event else payment.event_id,
                "team_name": team.name if team else payment.team_id,
                "package": f"{payment.package_label} x{payment.qty}",
                "amount": payment.amount,
                "votes": payment.votes,
                "status": payment.status.value,
                "supporter_name": payment.supporter_name,
                "supporter_email": payment.supporter_email,
                "supporter_phone": payment.supporter_phone,
                "is_anonymous": payment.is_anonymous,
                "payment_gateway": payment.payment_gateway.value,
                "inquiry_state": duitku_payload.get("_inquiry_state"),
                "needs_manual_review": bool(duitku_payload.get("_needs_manual_review")),
                "created_at": payment.created_at.isoformat(),
                "paid_at": payment.paid_at.isoformat() if payment.paid_at else None,
                "expires_at": payment.expires_at.isoformat() if payment.expires_at else None,
                "refund_status": payment.refund_status,
                "refund_amount": payment.refund_amount,
                "refund_reference": payment.refund_reference,
                "refunded_at": payment.refunded_at.isoformat() if payment.refunded_at else None,
                "refund_note": payment.refund_note,
            }
        )
    return ok({
        "items": result,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": (total + per_page - 1) // per_page,
    })


@router.post("/payments/{payment_id}/resolve")
async def resolve_payment(
    payment_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    """Tutup transaksi unknown secara manual, dengan alasan dan audit.

    `cancel_unpaid` hanya boleh tanpa referencia, atau setelah provider
    memastikan order tidak bisa dibayar (ABSENT_CONFIRMED). `confirm_paid`
    memakai `process_successful_payment` yang sama dengan jalur otomatis.
    """
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Body JSON tidak valid") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body JSON tidak valid")
    action = body.get("action")
    reason = (body.get("reason") or "").strip()
    if action not in ("cancel_unpaid", "confirm_paid"):
        raise HTTPException(status_code=400, detail="Action harus cancel_unpaid atau confirm_paid")
    if len(reason) < 5:
        raise HTTPException(status_code=400, detail="Alasan minimal 5 karakter")

    payment = await payment_repo.get_payment(session, payment_id, for_update=True)
    if not payment:
        raise HTTPException(status_code=404, detail="Invoice tidak ditemukan")
    payload = dict(payment.duitku_payload or {})

    if action == "cancel_unpaid":
        # Idempoten: invoice yang sudah ditutup dengan alasan yang sama = no-op.
        if payment.status == PaymentStatus.CANCELED and payload.get("_manual_resolution"):
            return ok(
                {
                    "id": payment.id,
                    "status": payment.status.value,
                    "resolution": payload.get("_manual_resolution"),
                },
                "Invoice sudah ditutup sebelumnya",
            )
        absent_verdict = payload.get("_last_verdict") == payment_service.ReconcileVerdict.ABSENT_CONFIRMED.value
        if payment.status != PaymentStatus.PENDING or (payment.duitku_reference and not absent_verdict):
            raise HTTPException(
                status_code=400,
                detail="Invoice hanya bisa dibatalkan bila belum ada referensi atau provider menyatakan tidak bisa dibayar",
            )
        resolution = {"action": action, "reason": reason,
                      "at": datetime.now(timezone.utc).isoformat()}
        payment.status = PaymentStatus.CANCELED
        payment.idempotency_key = None
        payload["_needs_manual_review"] = False
        payload["_inquiry_state"] = "rejected"
        payload["_manual_resolution"] = resolution
        payment.duitku_payload = payload
        await session.flush()
    else:  # confirm_paid
        if payment.status == PaymentStatus.SUCCESS:
            resolution = payload.get("_manual_resolution") or {}
        else:
            # Midtrans legacy tidak punya referensi Duitku; keputusan manual
            # berdasarkan bukti transfer tetap boleh dicatat admin.
            if not payment.duitku_reference and payment.payment_gateway == PaymentGateway.DUITKU:
                raise HTTPException(
                    status_code=400,
                    detail="Invoice belum punya referensi pembayaran; periksa status ke provider terlebih dahulu",
                )
            if payment.status not in (PaymentStatus.PENDING, PaymentStatus.EXPIRED, PaymentStatus.CANCELED):
                raise HTTPException(
                    status_code=400,
                    detail=f"Invoice berstatus {payment.status.value} tidak bisa dikonfirmasi dibayar",
                )
            now = datetime.now(timezone.utc)
            resolution = {"action": action, "reason": reason, "at": now.isoformat()}
            payment.status = PaymentStatus.SUCCESS
            payment.paid_at = payment.paid_at or now
            payment.settled_at = payment.settled_at or now
            payload["_needs_manual_review"] = False
            payload["_manual_resolution"] = resolution
            payment.duitku_payload = payload
            await session.flush()
            # Satu-satunya jalur pemberian vote (idempoten di dalam service).
            await process_successful_payment(session, payment)
            await session.flush()

    await audit_service.record(
        session,
        action="payment.manual_resolve",
        request=request,
        entity_type="payment",
        entity_id=payment.id,
        detail={"action": action, "reason": reason, "status": payment.status.value},
    )
    await session.commit()
    return ok({"id": payment.id, "status": payment.status.value, "resolution": resolution})


@router.post("/payments/{payment_id}/refund")
async def refund_payment(
    payment_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    """Refund invoice melalui Duitku (F1-2, admin-initiated).

    Body opsional: {"amount": int, "note": str}. Tanpa amount = full refund.
    Sukses → refund_status=SUCCESS + vote ditarik. Duitku menolak → 400,
    refund_status=FAILED. Hasil tidak pasti → 409, refund_status=PENDING
    (direkonsiliasi; vote belum ditarik).
    """
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Body JSON tidak valid") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body JSON tidak valid")

    amount = body.get("amount")
    note = (body.get("note") or "").strip() or None
    if amount is not None and (not isinstance(amount, int) or amount <= 0):
        raise HTTPException(status_code=400, detail="Amount harus bilangan bulat positif")

    try:
        payment = await payment_service.admin_refund_payment(
            session,
            payment_id,
            amount=amount,
            note=note,
            request=request,
        )
    except payment_service.PaymentNotFound as exc:
        await session.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except payment_service.RefundUncertain as exc:
        await session.commit()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except payment_service.RefundError as exc:
        # Service sudah menulis bookkeeping failure (refund_status=FAILED +
        # audit) sebelum raise — commit agar tersimpan, bukan rollback.
        await session.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await session.commit()
    return ok(
        {
            "id": payment.id,
            "status": payment.status.value,
            "refund_status": payment.refund_status,
            "refund_amount": payment.refund_amount,
            "refund_reference": payment.refund_reference,
            "refunded_at": payment.refunded_at.isoformat() if payment.refunded_at else None,
        },
        "Refund berhasil diproses",
    )


# ---------------------------------------------------------------------------
# Webhook logs (F1-3): inbox callback Duitku + admin "Retry Aman".
# ---------------------------------------------------------------------------

# Kunci payload yang tidak boleh pernah sampai ke browser.
_SENSITIVE_PAYLOAD_KEYS = {"merchantcode", "signature", "apikey"}


def _redact_payload(payload) -> dict:
    """Salinan payload callback dengan merchantCode/signature/apiKey ditutupi."""
    redacted = json.loads(json.dumps(payload or {}))
    def scrub(node):
        if isinstance(node, dict):
            for key in list(node.keys()):
                if str(key).lower() in _SENSITIVE_PAYLOAD_KEYS:
                    node[key] = "***REDACTED***"
                else:
                    scrub(node[key])
        elif isinstance(node, list):
            for item in node:
                scrub(item)
    scrub(redacted)
    return redacted


def _payload_excerpt(payload) -> dict:
    """Ringkasan ringan untuk list (tanpa signature/merchantCode)."""
    p = payload or {}
    return {
        "resultCode": p.get("resultCode"),
        "amount": p.get("amount"),
        "reference": p.get("reference"),
    }


def _webhook_log_out(log) -> dict:
    return {
        "id": log.id,
        "provider": log.provider,
        "payment_id": log.payment_id,
        "merchant_order_id": log.merchant_order_id,
        "is_valid": log.is_valid,
        "status": log.status,
        "retry_count": log.retry_count,
        "next_retry_at": log.next_retry_at.isoformat() if log.next_retry_at else None,
        "received_at": log.received_at.isoformat() if log.received_at else None,
        "processed_at": log.processed_at.isoformat() if log.processed_at else None,
    }


@router.get("/webhook-logs")
async def list_webhook_logs(
    status: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    payment_id: str | None = Query(default=None),
    merchant_order_id: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
):
    filters = {
        "status": status,
        "provider": provider,
        "payment_id": payment_id,
        "merchant_order_id": merchant_order_id,
    }
    offset = (page - 1) * per_page
    logs = await webhook_log_repo.list_webhook_logs(
        session, limit=per_page, offset=offset, **filters
    )
    total = await webhook_log_repo.count_webhook_logs(session, **filters)
    items = []
    for log in logs:
        item = _webhook_log_out(log)
        # Payload tidak dikirim utuh di list: hanya ringkasan tanpa kredensial.
        item["payload_excerpt"] = _payload_excerpt(log.payload)
        items.append(item)
    return ok({
        "items": items,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": (total + per_page - 1) // per_page if total > 0 else 0,
    })


@router.get("/webhook-logs/{log_id}")
async def get_webhook_log_detail(
    log_id: str,
    session: AsyncSession = Depends(get_db),
):
    log = await webhook_log_repo.get_webhook_log(session, log_id)
    if not log:
        raise HTTPException(status_code=404, detail="Webhook log tidak ditemukan")
    payment = None
    if log.payment_id:
        row = await payment_repo.get_payment(session, log.payment_id)
        if row:
            payment = {
                "id": row.id,
                "status": row.status.value,
                "payment_gateway": row.payment_gateway.value,
                "duitku_reference": row.duitku_reference,
            }
    data = _webhook_log_out(log)
    # REDACT: payload utuh tetap ditampilkan, tapi merchantCode/signature/apiKey
    # ditutupi; kolom signature terpisah juga tidak pernah dikirim mentah.
    data["payload"] = _redact_payload(log.payload)
    data["signature"] = "***REDACTED***" if log.signature else None
    data["payment"] = payment
    return ok(data)


@router.post("/webhook-logs/{log_id}/retry")
async def retry_webhook_log(
    log_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    """Replay aman callback Duitku yang tersimpan (F1-3).

    Payload tersimpan adalah payload ASLI yang signature-nya valid saat masuk,
    dan process_duitku_callback idempoten di level payment & vote — jadi
    memanggil ulang tidak akan memberi vote ganda.
    """
    log = await webhook_log_repo.get_webhook_log(session, log_id, for_update=True)
    if not log:
        raise HTTPException(status_code=404, detail="Webhook log tidak ditemukan")
    if log.status == "processed":
        raise HTTPException(status_code=400, detail="Callback sudah diproses")
    if log.provider != "duitku":
        raise HTTPException(
            status_code=400, detail="Retry hanya tersedia untuk callback Duitku"
        )
    payload = log.payload
    # Defensive: verifikasi ulang signature tersimpan sebelum replay.
    if not duitku_service.valid_callback(payload):
        raise HTTPException(
            status_code=400, detail="Signature tersimpan tidak valid; callback tidak bisa di-replay"
        )

    retry_count_before = log.retry_count or 0
    verdict = "processed"
    try:
        payment, voted_now = await payment_service.process_duitku_callback(
            session, payload, inbox_id=log_id
        )
        # Sukses: bookkeeping retry ditambah, backoff dihapus.
        await webhook_log_repo.mark_retry(session, log_id, next_retry_at=None)
        verdict = "processed"
        if voted_now:
            await leaderboard_service.schedule_push(payment.event_id)
    except payment_service.PaymentNotFound as exc:
        await session.rollback()
        await webhook_log_repo.mark_processed(session, log_id, "unmatched")
        await _bump_retry(session, log_id, retry_count_before)
        verdict = "unmatched"
    except payment_service.PaymentUnavailable as exc:
        await session.rollback()
        await webhook_log_repo.mark_processed(session, log_id, "deferred")
        await _bump_retry(session, log_id, retry_count_before)
        verdict = "deferred"
    except payment_service.PaymentError as exc:
        await session.rollback()
        await webhook_log_repo.mark_processed(session, log_id, "rejected")
        await _bump_retry(session, log_id, retry_count_before)
        verdict = "rejected"

    await audit_service.record(
        session,
        action="webhook.retry",
        request=request,
        entity_type="webhook_log",
        entity_id=log_id,
        detail={"verdict": verdict, "provider": "duitku"},
    )
    await session.commit()

    log = await webhook_log_repo.get_webhook_log(session, log_id)
    if log is None:
        raise HTTPException(status_code=404, detail="Webhook log tidak ditemukan")
    payment_status = None
    if log.payment_id:
        row = await payment_repo.get_payment(session, log.payment_id)
        payment_status = row.status.value if row else None
    data = _webhook_log_out(log)
    data["verdict"] = verdict
    data["payment_status"] = payment_status
    return ok(data, "Callback berhasil di-replay")


async def _bump_retry(session: AsyncSession, log_id: str, retry_count_before: int) -> None:
    """Setelah replay gagal: retry_count += 1 + backoff next_retry_at."""
    next_attempt = retry_count_before + 1
    delay = payment_service.reconcile_delay(next_attempt)
    await webhook_log_repo.mark_retry(
        session,
        log_id,
        next_retry_at=datetime.now(timezone.utc) + timedelta(seconds=delay),
    )


@router.get("/audit-logs")
async def list_audit_logs(
    action: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    category: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
):
    if severity is not None and severity not in ("info", "warning", "critical"):
        raise HTTPException(status_code=422, detail="severity harus info/warning/critical")
    if category is not None and category not in ("auth", "payment", "data", "system"):
        raise HTTPException(status_code=422, detail="category harus auth/payment/data/system")
    offset = (page - 1) * per_page
    logs = await audit_repo.list_audit_logs(
        session,
        limit=per_page,
        offset=offset,
        action=action,
        entity_id=entity_id,
        start_date=start_date,
        end_date=end_date,
        severity=severity,
        category=category,
    )
    total = await audit_repo.count_audit_logs(
        session,
        action=action,
        entity_id=entity_id,
        start_date=start_date,
        end_date=end_date,
        severity=severity,
        category=category,
    )
    items = [
        {
            "id": log.id,
            "action": log.action,
            "actor_type": log.actor_type.value if log.actor_type else None,
            "actor_name": log.actor_name,
            "entity_type": log.entity_type,
            "entity_id": log.entity_id,
            "detail": log.detail,
            "severity": log.severity,
            "category": log.category,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "created_at": log.created_at.isoformat(),
        }
        for log in logs
    ]
    return ok({
        "items": items,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": (total + per_page - 1) // per_page if total > 0 else 0,
    })


# ---------------------------------------------------------------------------
# Supporter management (F2-1): list/detail/annotate/export pendukung.
# Pendukung turunan dari payments; identity id API = "{event_id}:{phone}".
# ---------------------------------------------------------------------------


def _supporter_identity(supporter_id: str) -> tuple[str, str] | None:
    """Pecah id komposit "{event_id}:{phone}" — None bila bentuknya salah."""
    event_id, sep, phone = supporter_id.partition(":")
    if not sep or not event_id or not phone:
        return None
    return event_id, phone


def _supporter_row_out(row) -> dict:
    return {
        "id": f"{row.event_id}:{row.supporter_phone}",
        "event_id": row.event_id,
        "phone": row.supporter_phone,
        "name": row.name,
        "email": row.email,
        "payment_count": row.payment_count,
        "total_amount": row.total_amount,
        "total_votes": row.total_votes,
        "last_payment_at": row.last_payment_at.isoformat() if row.last_payment_at else None,
        "tag": row.tag,
        "notes": row.notes,
    }


@router.get("/supporters")
async def list_supporters(
    event_id: str | None = Query(default=None),
    team_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
):
    if tag is not None and tag not in SUPPORTER_TAGS:
        raise HTTPException(status_code=422, detail="tag harus vip/blocked")
    filters = {
        "event_id": event_id,
        "team_id": team_id,
        "search": (search or "").strip() or None,
        "tag": tag,
    }
    offset = (page - 1) * per_page
    rows = await supporter_repo.list_supporters(
        session,
        event_id=filters["event_id"],
        team_id=filters["team_id"],
        search=filters["search"],
        tag=filters["tag"],
        limit=per_page,
        offset=offset,
    )
    total = await supporter_repo.count_supporters(
        session,
        event_id=filters["event_id"],
        team_id=filters["team_id"],
        search=filters["search"],
        tag=filters["tag"],
    )
    return ok({
        "items": [_supporter_row_out(row) for row in rows],
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": (total + per_page - 1) // per_page if total > 0 else 0,
    })


@router.get("/supporters/export")
async def export_supporters(
    event_id: str | None = Query(default=None),
    team_id: str | None = Query(default=None),
    search: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
):
    """CSV pendukung dengan filter aktif yang sama seperti list."""
    if tag is not None and tag not in SUPPORTER_TAGS:
        raise HTTPException(status_code=422, detail="tag harus vip/blocked")
    filters = {
        "event_id": event_id,
        "team_id": team_id,
        "search": (search or "").strip() or None,
        "tag": tag,
    }
    rows = await supporter_repo.list_supporters(
        session,
        event_id=filters["event_id"],
        team_id=filters["team_id"],
        search=filters["search"],
        tag=filters["tag"],
        limit=10000,
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "id", "event_id", "phone", "name", "email", "payment_count",
        "total_amount", "total_votes", "tag", "notes", "last_payment_at",
    ])
    for row in rows:
        out = _supporter_row_out(row)
        writer.writerow([
            out["id"], out["event_id"], out["phone"], out["name"] or "",
            out["email"] or "", out["payment_count"], out["total_amount"],
            out["total_votes"], out["tag"] or "", out["notes"] or "",
            out["last_payment_at"] or "",
        ])
    filename = "supporters.csv"
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/supporters/{supporter_id}")
async def get_supporter_detail(
    supporter_id: str,
    session: AsyncSession = Depends(get_db),
):
    identity = _supporter_identity(supporter_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Supporter tidak ditemukan")
    event_id, phone = identity

    summary = await supporter_repo.get_supporter_summary(session, event_id, phone)
    if summary is None:
        raise HTTPException(status_code=404, detail="Supporter tidak ditemukan")

    annotation = await supporter_repo.get_annotation(session, event_id, phone)
    payments = await supporter_repo.list_supporter_payments(
        session, event_id=event_id, phone=phone
    )
    data = {
        "id": supporter_id,
        "event_id": event_id,
        "phone": phone,
        "name": summary["name"],
        "email": summary["email"],
        "payment_count": summary["payment_count"],
        "total_amount": summary["total_amount"],
        "total_votes": summary["total_votes"],
        "first_payment_at": (
            summary["first_payment_at"].isoformat() if summary["first_payment_at"] else None
        ),
        "last_payment_at": (
            summary["last_payment_at"].isoformat() if summary["last_payment_at"] else None
        ),
        "tag": annotation.tag if annotation else None,
        "notes": annotation.notes if annotation else None,
        "payments": [
            {
                "id": p.id,
                "team_name": p.team_name,
                "package_label": p.package_label,
                "qty": p.qty,
                "amount": p.amount,
                "votes": p.votes,
                "status": p.status.value,
                "payment_gateway": p.payment_gateway.value,
                "support_message": p.support_message,
                "created_at": p.created_at.isoformat(),
                "paid_at": p.paid_at.isoformat() if p.paid_at else None,
            }
            for p in payments
        ],
    }
    return ok(data)


@router.patch("/supporters/{supporter_id}")
async def annotate_supporter(
    supporter_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    """Anotasi pendukung: tag VIP/blocked + catatan admin (F2-1).

    Body opsional: {"tag": "vip"|"blocked"|null, "notes": str|null}.
    Kolom yang tidak dikirim dibiarkan tidak berubah.
    """
    identity = _supporter_identity(supporter_id)
    if identity is None:
        raise HTTPException(status_code=404, detail="Supporter tidak ditemukan")
    event_id, phone = identity

    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Body JSON tidak valid") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body JSON tidak valid")

    tag = body.get("tag")
    if tag is not None and tag not in SUPPORTER_TAGS:
        raise HTTPException(status_code=422, detail="tag harus vip/blocked")
    notes = body.get("notes")
    if notes is not None and not isinstance(notes, str):
        raise HTTPException(status_code=422, detail="notes harus string")
    if isinstance(notes, str) and len(notes) > 1000:
        raise HTTPException(status_code=422, detail="notes maksimal 1000 karakter")

    # Pendukung tanpa satu pun payment tidak dikenal → 404 (id komposit salah).
    summary = await supporter_repo.get_supporter_summary(session, event_id, phone)
    if summary is None:
        raise HTTPException(status_code=404, detail="Supporter tidak ditemukan")

    annotation = await supporter_repo.upsert_annotation(
        session, event_id=event_id, phone=phone, tag=tag, notes=notes
    )

    await audit_service.record(
        session,
        action="supporter.annotate",
        request=request,
        entity_type="supporter",
        entity_id=supporter_id,
        detail={"tag": annotation.tag, "notes": annotation.notes},
    )
    await session.commit()

    annotation = await supporter_repo.get_annotation(session, event_id, phone)
    return ok(
        {
            "id": supporter_id,
            "event_id": event_id,
            "phone": phone,
            "tag": annotation.tag if annotation else None,
            "notes": annotation.notes if annotation else None,
        },
        "Anotasi pendukung tersimpan",
    )


@router.get("/settings")
async def get_settings(session: AsyncSession = Depends(get_db)):
    from app.repositories import system_settings as system_settings_repo
    settings = await system_settings_repo.get_bulk(session, [
        "maintenance_mode",
        "leaderboard_refresh",
        "queue_limit",
        "cloudflare_enabled",
        "site_name",
        "admin_email",
        "timezone",
        "currency",
    ])
    return ok(settings)


@router.put("/settings")
async def update_settings(request: Request, session: AsyncSession = Depends(get_db)):
    body = await request.json()
    from app.repositories import system_settings as system_settings_repo
    allowed_keys = ["site_name", "admin_email", "timezone", "currency"]
    for key in allowed_keys:
        if key in body:
            await system_settings_repo.set(session, key, str(body[key]))
    await session.commit()
    return ok(message="Pengaturan berhasil disimpan")


@router.put("/settings/system")
async def update_system_settings(request: Request, session: AsyncSession = Depends(get_db)):
    body = await request.json()
    from app.repositories import system_settings as system_settings_repo
    allowed_keys = ["maintenance_mode", "cloudflare_enabled", "queue_limit", "leaderboard_refresh"]
    for key in allowed_keys:
        if key in body:
            await system_settings_repo.set(session, key, str(body[key]))
    await session.commit()
    return ok(message="Konfigurasi berhasil disimpan")


@router.get("/exports/results")
async def export_results(
    event_id: str = Query(...),
    session: AsyncSession = Depends(get_db),
):
    try:
        content = await export_service.export_vote_results(session, event_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    filename = f"hasil-voting-{event_id}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/exports/payments")
async def export_payments(
    event_id: str = Query(...),
    status: str | None = Query(default=None),
    session: AsyncSession = Depends(get_db),
):
    content = await export_service.export_payment_report(session, event_id, status=status)
    filename = f"transaksi-{event_id}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# Bulk actions (F2-2): teams verify/delete, payments verify/cancel.
# Supporters bulk = export only (no verify/delete).
# ---------------------------------------------------------------------------

from app.services import bulk_service


@router.post("/teams/bulk")
async def bulk_teams(
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Body JSON tidak valid") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body JSON tidak valid")

    action = body.get("action")
    ids = body.get("ids", [])
    reason = (body.get("reason") or "").strip() or None

    result = await bulk_service.bulk_action_teams(
        session,
        action=action,
        ids=ids,
        reason=reason,
        request=request,
    )
    if "error" in result:
        return ok(result, "Gagal bulk action")
    await session.commit()
    return ok(result)


@router.post("/payments/bulk")
async def bulk_payments(
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Body JSON tidak valid") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body JSON tidak valid")

    action = body.get("action")
    ids = body.get("ids", [])
    reason = (body.get("reason") or "").strip() or None

    result = await bulk_service.bulk_action_payments(
        session,
        action=action,
        ids=ids,
        reason=reason,
        request=request,
    )
    if "error" in result:
        return ok(result, "Gagal bulk action")
    await session.commit()
    return ok(result)


@router.post("/supporters/bulk")
async def bulk_supporters(
    request: Request,
    session: AsyncSession = Depends(get_db),
):
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Body JSON tidak valid") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body JSON tidak valid")

    action = body.get("action")
    ids = body.get("ids", [])

    if action != "export":
        raise HTTPException(
            status_code=400,
            detail="Supporters hanya mendukung action export",
        )

    # For supporters, ids are composite "event_id:phone"
    # Just delegate to export endpoint logic
    from app.services import export_service

    if not ids:
        raise HTTPException(status_code=400, detail="IDS wajib diisi")

    # Parse first id to get event_id (all should be same event)
    first_id = ids[0]
    if ":" not in first_id:
        raise HTTPException(status_code=400, detail="Format ID supporters: event_id:phone")
    event_id = first_id.split(":")[0]

    content = await export_service.export_payment_report(session, event_id, status=PaymentStatus.SUCCESS.value)
    filename = f"supporters-{event_id}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
