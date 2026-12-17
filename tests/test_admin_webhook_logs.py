"""Admin webhook log endpoints + Retry Aman (F1-3)."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.enums.payment_gateway import PaymentGateway
from app.enums.payment_status import PaymentStatus
from app.models.payment import Payment
from app.models.webhook_log import WebhookLog
from app.repositories import audit_log as audit_repo
from app.repositories import webhook_log as webhook_log_repo
from app.services import payment_service


@pytest_asyncio.fixture
async def admin_token(async_client, admin_credentials):
    """Login as admin and return Authorization header."""
    email, password = admin_credentials
    resp = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


async def _get_log(db_session, log_id):
    return (
        await db_session.execute(
            select(WebhookLog)
            .where(WebhookLog.id == log_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


def _callback_payload(order_id, amount, merchant_code="MC-TEST", reference="REF-TEST"):
    """Payload callback Duitku bentuk nyata (merchantCode + signature di dalamnya)."""
    return {
        "merchantCode": merchant_code,
        "merchantOrderId": order_id,
        "amount": str(amount),
        "resultCode": "00",
        "reference": reference,
        "signature": "a" * 64,
    }


async def _create_log(
    db_session,
    *,
    status="unmatched",
    provider="duitku",
    payload=None,
    payment_id=None,
    retry_count=0,
) -> WebhookLog:
    log = WebhookLog(
        id=f"wlog-{uuid4().hex[:20]}",
        payment_id=payment_id,
        merchant_order_id=(payload or {}).get("merchantOrderId"),
        provider=provider,
        payload=payload or _callback_payload(f"ORDER-{uuid4().hex[:12]}", 2000),
        signature="a" * 64,
        is_valid=True,
        status=status,
        processed_at=datetime.now(timezone.utc) if status else None,
        retry_count=retry_count,
    )
    db_session.add(log)
    await db_session.commit()
    return log


@pytest.fixture(autouse=True)
def _valid_callback_signature(monkeypatch):
    """Detail/retry endpoint memverifikasi ulang signature tersimpan.

    Payload fixture tidak di-HMAC dengan API key sungguhan, jadi verifikasi
    defensive ini dipalsukan valid (payload tersimpan memang payload asli yang
    valid saat masuk — di produksi).
    """
    monkeypatch.setattr(payment_service.duitku_service, "valid_callback", lambda p: True)


@pytest.mark.asyncio
async def test_list_webhook_logs_pagination_and_status_filter(
    async_client, db_session, admin_token
):
    """List + pagination envelope + filter status bekerja."""
    statuses = ["unmatched", "deferred", "processed"]
    created = []
    for status in statuses:
        created.append(await _create_log(db_session, status=status))

    resp = await async_client.get(
        "/api/v1/admin/webhook-logs", headers=admin_token
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert {"items", "page", "per_page", "total", "total_pages"} <= set(data.keys())
    assert data["total"] >= len(statuses)
    ids = {item["id"] for item in data["items"]}
    assert {log.id for log in created} <= ids
    # Payload tidak dikirim utuh di list — hanya excerpt tanpa merchantCode/signature.
    item = next(x for x in data["items"] if x["id"] == created[0].id)
    assert "payload" not in item
    assert "signature" not in item["payload_excerpt"]
    assert "merchantCode" not in item["payload_excerpt"]

    # Filter status
    resp = await async_client.get(
        "/api/v1/admin/webhook-logs",
        params={"status": "unmatched"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] >= 1
    assert all(item["status"] == "unmatched" for item in data["items"])

    # Pagination: per_page membatasi jumlah item
    resp = await async_client.get(
        "/api/v1/admin/webhook-logs",
        params={"page": 1, "per_page": 2},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data["items"]) <= 2
    assert data["page"] == 1
    assert data["per_page"] == 2


@pytest.mark.asyncio
async def test_list_webhook_logs_requires_admin(async_client):
    """Tanpa JWT admin → 401 dengan envelope {success, message, data}."""
    resp = await async_client.get("/api/v1/admin/webhook-logs")
    assert resp.status_code == 401
    body = resp.json()
    assert body["success"] is False
    assert "message" in body


@pytest.mark.asyncio
async def test_webhook_log_detail_redacts_merchant_code_and_signature(
    async_client, db_session, admin_token
):
    """Detail meredact merchantCode + signature dari payload sebelum return."""
    log = await _create_log(db_session, status="unmatched")

    resp = await async_client.get(
        f"/api/v1/admin/webhook-logs/{log.id}", headers=admin_token
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    # Kolom signature terpisah juga tidak pernah dikirim mentah.
    assert data["signature"] == "***REDACTED***"
    raw = resp.text
    assert log.payload["merchantCode"] not in raw
    assert log.payload["signature"] not in raw
    assert raw.count("***REDACTED***") >= 2
    # Field non-sensitif tetap tampil.
    assert data["payload"]["merchantOrderId"] == log.payload["merchantOrderId"]
    assert data["payload"]["amount"] == log.payload["amount"]


@pytest.mark.asyncio
async def test_webhook_log_detail_not_found(async_client, admin_token):
    resp = await async_client.get(
        f"/api/v1/admin/webhook-logs/wlog-{uuid4().hex[:16]}", headers=admin_token
    )
    assert resp.status_code == 404
    body = resp.json()
    assert body["success"] is False


@pytest.mark.asyncio
async def test_retry_success_replays_callback(
    async_client, db_session, test_data, admin_token, monkeypatch
):
    """Retry unmatched → replay process_duitku_callback dengan payload tersimpan."""
    order_id = f"DUITKU-ORDER-{uuid4().hex[:12]}"
    payload = _callback_payload(order_id, 2000)
    log = await _create_log(db_session, status="unmatched", payload=payload)

    calls = []

    async def mock_process(session, cb_payload, inbox_id=None):
        calls.append({"payload": dict(cb_payload), "inbox_id": inbox_id})
        return None, False

    monkeypatch.setattr(
        payment_service, "process_duitku_callback", mock_process
    )

    resp = await async_client.post(
        f"/api/v1/admin/webhook-logs/{log.id}/retry",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["verdict"] == "processed"
    assert data["retry_count"] == 1
    # Replay memakai payload tersimpan + inbox_id yang sama (idempoten).
    assert len(calls) == 1
    assert calls[0]["payload"] == payload
    assert calls[0]["inbox_id"] == log.id
    # next_retry_at dibersihkan saat sukses.
    refreshed = await _get_log(db_session, log.id)
    assert refreshed.retry_count == 1
    assert refreshed.next_retry_at is None


@pytest.mark.asyncio
async def test_retry_rejected_when_processed(
    async_client, db_session, admin_token, monkeypatch
):
    """Callback berstatus processed ditolak 400; service TIDAK dipanggil."""

    async def mock_process(session, payload, inbox_id=None):
        raise AssertionError("process_duitku_callback tidak boleh dipanggil")

    monkeypatch.setattr(payment_service, "process_duitku_callback", mock_process)

    log = await _create_log(db_session, status="processed")
    resp = await async_client.post(
        f"/api/v1/admin/webhook-logs/{log.id}/retry",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["success"] is False
    assert "sudah diproses" in body["message"]

    # retry_count tidak bertambah
    refreshed = await _get_log(db_session, log.id)
    assert refreshed.retry_count == 0


@pytest.mark.asyncio
async def test_retry_unmatched_increments_retry_count_and_sets_backoff(
    async_client, db_session, admin_token, monkeypatch
):
    """Replay yang gagal pencocokan → unmatched, retry_count bertambah, backoff diset."""
    payload = _callback_payload(f"ORDER-{uuid4().hex[:12]}", 2000)
    log = await _create_log(db_session, status="deferred", payload=payload, retry_count=2)

    async def mock_process(session, cb_payload, inbox_id=None):
        raise payment_service.PaymentNotFound("Invoice tidak ditemukan")

    monkeypatch.setattr(payment_service, "process_duitku_callback", mock_process)

    resp = await async_client.post(
        f"/api/v1/admin/webhook-logs/{log.id}/retry",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["verdict"] == "unmatched"

    refreshed = await _get_log(db_session, log.id)
    assert refreshed.status == "unmatched"
    assert refreshed.retry_count == 3
    assert refreshed.next_retry_at is not None


@pytest.mark.asyncio
async def test_retry_rejected_maps_payment_error_to_rejected(
    async_client, db_session, admin_token, monkeypatch
):
    """PaymentError dari service → status baris 'rejected', bukan HTTP 500."""
    payload = _callback_payload(f"ORDER-{uuid4().hex[:12]}", 2000)
    log = await _create_log(db_session, status="unmatched", payload=payload)

    async def mock_process(session, cb_payload, inbox_id=None):
        raise payment_service.PaymentError("Jumlah pembayaran tidak sesuai")

    monkeypatch.setattr(payment_service, "process_duitku_callback", mock_process)

    resp = await async_client.post(
        f"/api/v1/admin/webhook-logs/{log.id}/retry",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["verdict"] == "rejected"
    refreshed = await _get_log(db_session, log.id)
    assert refreshed.status == "rejected"
    assert refreshed.retry_count == 1


@pytest.mark.asyncio
async def test_retry_writes_audit_log(
    async_client, db_session, admin_token, monkeypatch
):
    """Retry menulis audit action=webhook.retry dengan entity_id baris inbox."""
    payload = _callback_payload(f"ORDER-{uuid4().hex[:12]}", 2000)
    log = await _create_log(db_session, status="unmatched", payload=payload)

    async def mock_process(session, cb_payload, inbox_id=None):
        return None, False

    monkeypatch.setattr(payment_service, "process_duitku_callback", mock_process)

    resp = await async_client.post(
        f"/api/v1/admin/webhook-logs/{log.id}/retry",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text

    logs = await audit_repo.list_audit_logs(
        db_session,
        action="webhook.retry",
        entity_id=log.id,
    )
    assert len(logs) == 1
    audit_entry = logs[0]
    assert audit_entry.entity_type == "webhook_log"
    assert audit_entry.detail["verdict"] == "processed"


@pytest.mark.asyncio
async def test_list_by_payment_bug_deleted_at_fixed(db_session, test_data):
    """Bug F1-3: list_by_payment memakai WebhookLog.deleted_at yang sudah tidak
    ada (kolom di-drop migration 1f07e149984b) → AttributeError. Harus normal."""
    log = await _create_log(db_session, status="processed")
    logs = await webhook_log_repo.list_by_payment(db_session, log.payment_id or "")
    # Tidak ada payment_id di fixture ini → hasil kosong, tapi query tidak error.
    assert logs == []

    payment = Payment(
        team_id=test_data["team"].id,
        event_id=test_data["event"].id,
        supporter_name="WLog",
        supporter_email="wlog@example.com",
        supporter_phone=f"0812345{uuid4().hex[:5]}",
        package_code="PKG_WLOG",
        package_label="WLog",
        qty=1,
        voting_amount=1000,
        service_fee=0,
        total_amount=1000,
        amount=1000,
        votes=1,
        vote_snapshot={"votes": 1, "price_per_vote": 1000},
        status=PaymentStatus.SUCCESS,
        payment_gateway=PaymentGateway.DUITKU,
        duitku_merchant_order_id=f"DUITKU-ORDER-{uuid4().hex[:12]}",
        idempotency_key=f"idem-wlog-{uuid4().hex}",
    )
    db_session.add(payment)
    await db_session.flush()
    log2 = await _create_log(db_session, status="processed", payment_id=payment.id)
    logs = await webhook_log_repo.list_by_payment(db_session, payment.id)
    assert [x.id for x in logs] == [log2.id]
