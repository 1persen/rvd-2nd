"""Admin refund endpoint tests (F1-2)."""
from uuid import uuid4

import pytest
import pytest_asyncio
from datetime import datetime, timezone
from sqlalchemy import select

from app.enums.payment_gateway import PaymentGateway
from app.enums.payment_status import PaymentStatus
from app.models.payment import Payment
from app.models.team import Team
from app.models.vote_log import VoteLog
from app.repositories import audit_log as audit_repo
from app.services import payment_service
from app.services.duitku_service import DuitkuRejected, DuitkuUncertain


@pytest_asyncio.fixture
async def success_duitku_payment(db_session, test_data):
    """Create a SUCCESS payment with Duitku merchant order id and vote_log."""
    payment = Payment(
        team_id=test_data["team"].id,
        event_id=test_data["event"].id,
        supporter_name="Refund Test User",
        supporter_email="refund@example.com",
        supporter_phone="081299999999",
        is_anonymous=False,
        package_code="PKG_TEST",
        package_label="Test Package",
        qty=2,
        voting_amount=2000,
        service_fee=0,
        total_amount=2000,
        amount=2000,
        votes=2,
        vote_snapshot={"votes": 2, "price_per_vote": 1000},
        status=PaymentStatus.SUCCESS,
        payment_gateway=PaymentGateway.DUITKU,
        duitku_merchant_order_id=f"DUITKU-ORDER-{uuid4().hex[:12]}",
        duitku_reference="DUITKU-REF-TEST",
        paid_at=datetime.now(timezone.utc),
        settled_at=datetime.now(timezone.utc),
        idempotency_key=f"idem-refund-{uuid4().hex}",
    )
    db_session.add(payment)
    await db_session.flush()

    # Vote log yang akan ditarik saat refund sukses
    vote_log = VoteLog(
        payment_id=payment.id,
        team_id=payment.team_id,
        event_id=payment.event_id,
        votes=payment.votes,
        payment_amount=payment.amount,
        package_code=payment.package_code,
        package_label=payment.package_label,
    )
    db_session.add(vote_log)

    # Counter team seperti hasil process_successful_payment
    team = await db_session.get(Team, payment.team_id)
    team.total_votes += payment.votes
    team.supporter_count += 1

    await db_session.commit()
    await db_session.refresh(payment)
    return payment


async def _get_vote_log(db_session, payment_id):
    return (
        await db_session.execute(
            select(VoteLog)
            .where(VoteLog.payment_id == payment_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _get_team(db_session, team_id):
    return (
        await db_session.execute(
            select(Team)
            .where(Team.id == team_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _get_payment(db_session, payment_id):
    return (
        await db_session.execute(
            select(Payment)
            .where(Payment.id == payment_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


@pytest_asyncio.fixture
async def admin_token(async_client, admin_credentials):
    """Login as admin and return Authorization header."""
    email, password = admin_credentials
    resp = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


@pytest.mark.asyncio
async def test_refund_success_full_amount(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Full refund via Duitku → refund_status=SUCCESS + vote ditarik."""

    async def mock_create_refund(**kwargs):
        return {"statusCode": "00", "reference": "DUITKU-REFUND-001"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["refund_status"] == "SUCCESS"
    assert data["refund_amount"] == success_duitku_payment.amount
    assert data["refund_reference"] == "DUITKU-REFUND-001"

    # Vote log ditandai reversed
    vlog = await _get_vote_log(db_session, success_duitku_payment.id)
    assert vlog.reversed_at is not None

    # Team total_votes dikurangi
    team = await _get_team(db_session, success_duitku_payment.team_id)
    assert team.total_votes == 0


@pytest.mark.asyncio
async def test_refund_success_partial_amount(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Partial refund ≤ amount → refund_status=SUCCESS, vote masih ditarik."""
    partial = 1000

    async def mock_create_refund(**kwargs):
        return {"statusCode": "00", "reference": "DUITKU-REFUND-002"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={"amount": partial, "note": "Partial refund"},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["refund_status"] == "SUCCESS"
    assert data["refund_amount"] == partial

    # Note tersimpan di payment
    payment = await _get_payment(db_session, success_duitku_payment.id)
    assert payment.refund_note == "Partial refund"

    # Vote log tetap reversed (business: partial refund masih ditarik vote)
    vlog = await _get_vote_log(db_session, success_duitku_payment.id)
    assert vlog.reversed_at is not None


@pytest.mark.asyncio
async def test_refund_rejected_by_duitku(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Duitku menolak refund → 400, refund_status=FAILED, vote TIDAK ditarik."""

    async def mock_create_refund(**kwargs):
        raise DuitkuRejected("Refund amount exceeds available balance", "12")

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 400
    assert "Duitku menolak refund" in resp.json()["message"]

    # Vote log TIDAK reversed
    vlog = await _get_vote_log(db_session, success_duitku_payment.id)
    assert vlog.reversed_at is None

    # Team total_votes tetap
    team = await _get_team(db_session, success_duitku_payment.team_id)
    assert team.total_votes == 2

    # refund_status FAILED tersimpan
    payment = await _get_payment(db_session, success_duitku_payment.id)
    assert payment.refund_status == "FAILED"


@pytest.mark.asyncio
async def test_refund_uncertain_timeout(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Duitku timeout/5xx → 409, refund_status=PENDING, vote BELUM ditarik."""

    async def mock_create_refund(**kwargs):
        raise DuitkuUncertain("timeout", "TimeoutException")

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 409
    assert "tidak pasti" in resp.json()["message"]

    # Refund status PENDING, vote BELUM ditarik
    payment = await _get_payment(db_session, success_duitku_payment.id)
    assert payment.refund_status == "PENDING"

    vlog = await _get_vote_log(db_session, success_duitku_payment.id)
    assert vlog.reversed_at is None


@pytest.mark.asyncio
async def test_refund_non_success_payment_forbidden(
    async_client, db_session, test_data, admin_token, monkeypatch
):
    """Hanya payment SUCCESS yang bisa di-refund (PENDING/EXPIRED/FAILED → 400)."""
    payment = Payment(
        team_id=test_data["team"].id,
        event_id=test_data["event"].id,
        supporter_name="Test",
        supporter_email="test@example.com",
        supporter_phone="081200000001",
        package_code="PKG_TEST",
        package_label="Test",
        qty=1,
        voting_amount=1000,
        service_fee=0,
        total_amount=1000,
        amount=1000,
        votes=1,
        vote_snapshot={"votes": 1, "price_per_vote": 1000},
        status=PaymentStatus.PENDING,
        payment_gateway=PaymentGateway.DUITKU,
        duitku_merchant_order_id=f"DUITKU-ORDER-{uuid4().hex[:12]}",
        idempotency_key=f"idem-pending-{uuid4().hex}",
    )
    db_session.add(payment)
    await db_session.commit()
    await db_session.refresh(payment)

    async def mock_create_refund(**kwargs):
        return {"statusCode": "00"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{payment.id}/refund",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 400
    assert "sudah dibayar" in resp.json()["message"]


@pytest.mark.asyncio
async def test_refund_already_refunded_forbidden(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Invoice yang sudah di-refund tidak bisa di-refund lagi."""
    success_duitku_payment.refund_status = "SUCCESS"
    await db_session.commit()

    async def mock_create_refund(**kwargs):
        return {"statusCode": "00"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 400
    assert "sudah pernah diajukan" in resp.json()["message"]


@pytest.mark.asyncio
async def test_refund_invalid_amount(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Amount > payment.amount atau <= 0 → 400."""
    async def mock_create_refund(**kwargs):
        return {"statusCode": "00"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    for invalid_amount, expected_msg in [
        (0, "Amount harus bilangan bulat positif"),
        (-100, "Amount harus bilangan bulat positif"),
        (success_duitku_payment.amount + 1, "Nominal refund tidak valid"),
    ]:
        resp = await async_client.post(
            f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
            json={"amount": invalid_amount},
            headers=admin_token,
        )
        assert resp.status_code == 400, resp.text
        assert expected_msg in resp.json()["message"]


@pytest.mark.asyncio
async def test_refund_missing_duitku_order_id(
    async_client, db_session, test_data, admin_token, monkeypatch
):
    """Payment tanpa duitku_merchant_order_id → 400."""
    payment = Payment(
        team_id=test_data["team"].id,
        event_id=test_data["event"].id,
        supporter_name="Test",
        supporter_email="test@example.com",
        supporter_phone="081200000002",
        package_code="PKG_TEST",
        package_label="Test",
        qty=1,
        voting_amount=1000,
        service_fee=0,
        total_amount=1000,
        amount=1000,
        votes=1,
        vote_snapshot={"votes": 1, "price_per_vote": 1000},
        status=PaymentStatus.SUCCESS,
        payment_gateway=PaymentGateway.DUITKU,
        # duitku_merchant_order_id sengaja tidak diset
        paid_at=datetime.now(timezone.utc),
        idempotency_key=f"idem-noduitku-{uuid4().hex}",
    )
    db_session.add(payment)
    await db_session.commit()
    await db_session.refresh(payment)

    async def mock_create_refund(**kwargs):
        return {"statusCode": "00"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    resp = await async_client.post(
        f"/api/v1/admin/payments/{payment.id}/refund",
        json={},
        headers=admin_token,
    )
    assert resp.status_code == 400
    assert "referensi order Duitku" in resp.json()["message"]


@pytest.mark.asyncio
async def test_refund_includes_refund_fields_in_list_payments(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """GET /admin/payments mengembalikan field refund_*."""
    async def mock_create_refund(**kwargs):
        return {"statusCode": "00", "reference": "DUITKU-REFUND-LIST"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    # Refund dulu
    await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={},
        headers=admin_token,
    )

    # List payments
    resp = await async_client.get("/api/v1/admin/payments", headers=admin_token)
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    p = next(x for x in items if x["id"] == success_duitku_payment.id)
    assert "refund_status" in p
    assert p["refund_status"] == "SUCCESS"
    assert p["refund_amount"] == success_duitku_payment.amount
    assert p["refund_reference"] == "DUITKU-REFUND-LIST"
    assert p["refunded_at"] is not None


@pytest.mark.asyncio
async def test_refund_creates_audit_log(
    async_client, db_session, success_duitku_payment, admin_token, monkeypatch
):
    """Refund sukses menulis audit log action=payment.refund.success."""
    async def mock_create_refund(**kwargs):
        return {"statusCode": "00", "reference": "DUITKU-REFUND-AUDIT"}

    monkeypatch.setattr(payment_service.duitku_service, "create_refund", mock_create_refund)

    await async_client.post(
        f"/api/v1/admin/payments/{success_duitku_payment.id}/refund",
        json={},
        headers=admin_token,
    )

    from app.repositories import audit_log as audit_repo
    logs = await audit_repo.list_audit_logs(
        db_session,
        action="payment.refund.success",
        entity_id=success_duitku_payment.id,
    )
    assert len(logs) == 1
    log = logs[0]
    assert log.entity_type == "payment"
    assert log.entity_id == success_duitku_payment.id
    assert log.detail["amount"] == success_duitku_payment.amount
    assert log.detail["reference"] == "DUITKU-REFUND-AUDIT"