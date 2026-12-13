"""Tests for scripts/expire_sandbox_duitku.py"""
import uuid
from datetime import datetime, timezone

import pytest

from app.enums.payment_gateway import PaymentGateway
from app.enums.payment_status import PaymentStatus
from app.models.payment import Payment
from app.utils import new_id
from scripts.expire_sandbox_duitku import expire_sandbox_payments, is_sandbox_payment


@pytest.mark.asyncio
async def test_is_sandbox_payment_detection():
    # Sandbox via _environment
    p1 = Payment(duitku_payload={"_environment": "sandbox"})
    assert is_sandbox_payment(p1) is True

    # Production via _environment
    p2 = Payment(duitku_payload={"_environment": "production"})
    assert is_sandbox_payment(p2) is False

    # Sandbox via paymentUrl
    p3 = Payment(
        duitku_payload={"paymentUrl": "https://sandbox.duitku.com/topup/topupdirectv2.aspx?ref=123"}
    )
    assert is_sandbox_payment(p3) is True

    # Production via paymentUrl
    p4 = Payment(
        duitku_payload={"paymentUrl": "https://passport.duitku.com/topup/topupdirectv2.aspx?ref=123"}
    )
    assert is_sandbox_payment(p4) is False

    # Empty payload falls back to sandbox
    p5 = Payment(duitku_payload=None)
    assert is_sandbox_payment(p5) is True


@pytest.mark.asyncio
async def test_expire_sandbox_payments_dry_run_and_apply(test_data, db_session):
    event = test_data["event"]
    team = test_data["team"]

    # 1. Create a Sandbox PENDING payment with idempotency key
    key1 = f"test-key-sandbox-{uuid.uuid4().hex[:8]}"
    pay_sandbox = Payment(
        id=new_id("pay"),
        event_id=event.id,
        team_id=team.id,
        supporter_name="Tester Sandbox",
        supporter_phone="08123456789",
        package_code="STD",
        package_label="Standar",
        qty=1,
        amount=1000,
        votes=1,
        vote_snapshot={"team": team.id, "votes": 1},
        status=PaymentStatus.PENDING,
        payment_gateway=PaymentGateway.DUITKU,
        duitku_merchant_order_id=f"ORD-SB-{uuid.uuid4().hex[:6]}",
        duitku_payload={"_environment": "sandbox", "paymentUrl": "https://sandbox.duitku.com/ref"},
        idempotency_key=key1,
    )

    # 2. Create a Production PENDING payment (should NOT be expired)
    key2 = f"test-key-prod-{uuid.uuid4().hex[:8]}"
    pay_prod = Payment(
        id=new_id("pay"),
        event_id=event.id,
        team_id=team.id,
        supporter_name="Tester Prod",
        supporter_phone="08123456780",
        package_code="STD",
        package_label="Standar",
        qty=1,
        amount=1000,
        votes=1,
        vote_snapshot={"team": team.id, "votes": 1},
        status=PaymentStatus.PENDING,
        payment_gateway=PaymentGateway.DUITKU,
        duitku_merchant_order_id=f"ORD-PR-{uuid.uuid4().hex[:6]}",
        duitku_payload={"_environment": "production", "paymentUrl": "https://passport.duitku.com/ref"},
        idempotency_key=key2,
    )

    db_session.add_all([pay_sandbox, pay_prod])
    await db_session.commit()

    # Test Dry-run (apply=False)
    await expire_sandbox_payments(apply=False)

    await db_session.refresh(pay_sandbox)
    await db_session.refresh(pay_prod)
    assert pay_sandbox.status == PaymentStatus.PENDING
    assert pay_sandbox.idempotency_key == key1
    assert pay_prod.status == PaymentStatus.PENDING

    # Test Apply (apply=True)
    await expire_sandbox_payments(apply=True)

    await db_session.refresh(pay_sandbox)
    await db_session.refresh(pay_prod)
    assert pay_sandbox.status == PaymentStatus.EXPIRED
    assert pay_sandbox.idempotency_key is None
    assert pay_prod.status == PaymentStatus.PENDING
    assert pay_prod.idempotency_key == key2
