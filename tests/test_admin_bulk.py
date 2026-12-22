"""Admin bulk actions endpoints (F2-2): teams verify/delete, payments verify/cancel."""

from uuid import uuid4

import pytest
import pytest_asyncio
from app.enums.payment_gateway import PaymentGateway
from app.enums.payment_status import PaymentStatus
from app.models.payment import Payment
from app.models.team import Team


@pytest_asyncio.fixture
async def admin_token(async_client, admin_credentials):
    """Login as admin and return Authorization header."""
    email, password = admin_credentials
    resp = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


async def _create_payment(
    db_session,
    *,
    event_id,
    team_id,
    name,
    phone,
    email=None,
    amount=1000,
    votes=1,
    status=PaymentStatus.SUCCESS,
    duitku_reference=None,
) -> Payment:
    payment = Payment(
        team_id=team_id,
        event_id=event_id,
        supporter_name=name,
        supporter_email=email,
        supporter_phone=phone,
        package_code=f"PKG-{uuid4().hex[:8]}",
        package_label="Paket Test",
        qty=1,
        voting_amount=amount,
        service_fee=0,
        total_amount=amount,
        amount=amount,
        votes=votes,
        vote_snapshot={"votes": votes, "price_per_vote": amount // votes},
        status=status,
        payment_gateway=PaymentGateway.DUITKU,
        duitku_merchant_order_id=f"DUITKU-ORDER-{uuid4().hex[:12]}",
        duitku_reference=duitku_reference,
        idempotency_key=f"idem-bulk-{uuid4().hex}",
    )
    db_session.add(payment)
    await db_session.commit()
    return payment


async def _create_team(db_session, event_id, name, school="Sekolah Test") -> Team:
    team = Team(
        event_id=event_id,
        name=name,
        school=school,
        education_level="sma-smk-ma",
        is_active=False,
    )
    db_session.add(team)
    await db_session.commit()
    await db_session.refresh(team)
    return team


class TestBulkTeams:
    @pytest.mark.asyncio
    async def test_bulk_teams_verify_requires_admin(self, async_client):
        resp = await async_client.post(
            "/api/v1/admin/teams/bulk", json={"action": "verify", "ids": []}
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_bulk_teams_verify_success(
        self, async_client, db_session, test_data, admin_token
    ):
        event = test_data["event"]
        team1 = await _create_team(db_session, event.id, f"Team Verify 1 {uuid4().hex[:4]}")
        team2 = await _create_team(db_session, event.id, f"Team Verify 2 {uuid4().hex[:4]}")

        resp = await async_client.post(
            "/api/v1/admin/teams/bulk",
            json={"action": "verify", "ids": [team1.id, team2.id], "reason": "Verifikasi bulk"},
            headers=admin_token,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["requested"] == 2
        assert data["succeeded"] == 2
        assert data["failed"] == []

        # Verify DB - use fresh query to see committed changes from endpoint's session
        from sqlalchemy import select
        for team_id in (team1.id, team2.id):
            team = (await db_session.execute(
                select(Team).where(Team.id == team_id).execution_options(populate_existing=True)
            )).scalar_one()
            assert team.is_active is True

    @pytest.mark.asyncio
    async def test_bulk_teams_verify_partial_failure(
        self, async_client, db_session, test_data, admin_token
    ):
        event = test_data["event"]
        team_ok = await _create_team(db_session, event.id, f"Team OK {uuid4().hex[:4]}")
        team_missing = str(uuid4())  # not exist

        resp = await async_client.post(
            "/api/v1/admin/teams/bulk",
            json={"action": "verify", "ids": [team_ok.id, team_missing], "reason": "Mixed"},
            headers=admin_token,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["requested"] == 2
        assert data["succeeded"] == 1
        assert len(data["failed"]) == 1
        assert data["failed"][0]["id"] == str(team_missing)
        assert "tidak ditemukan" in data["failed"][0]["reason"].lower()

    @pytest.mark.asyncio
    async def test_bulk_teams_delete_soft_deletes(
        self, async_client, db_session, test_data, admin_token
    ):
        event = test_data["event"]
        team1 = await _create_team(db_session, event.id, f"Team Del 1 {uuid4().hex[:4]}")
        team2 = await _create_team(db_session, event.id, f"Team Del 2 {uuid4().hex[:4]}")

        resp = await async_client.post(
            "/api/v1/admin/teams/bulk",
            json={"action": "delete", "ids": [team1.id, team2.id], "reason": "Hapus bulk"},
            headers=admin_token,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["succeeded"] == 2

        # Verify DB - use fresh query to see committed changes from endpoint's session
        from sqlalchemy import select
        for team_id in (team1.id, team2.id):
            team = (await db_session.execute(
                select(Team).where(Team.id == team_id).execution_options(populate_existing=True)
            )).scalar_one()
            assert team.deleted_at is not None

    @pytest.mark.asyncio
    async def test_bulk_teams_invalid_action(
        self, async_client, db_session, test_data, admin_token
    ):
        event = test_data["event"]
        team = await _create_team(db_session, event.id, f"Team Inv {uuid4().hex[:4]}")

        resp = await async_client.post(
            "/api/v1/admin/teams/bulk",
            json={"action": "hack", "ids": [team.id]},
            headers=admin_token,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["failed"][0]["reason"].startswith("Aksi tidak dikenal")

    @pytest.mark.asyncio
    async def test_bulk_teams_max_200(self, async_client, admin_token):
        ids = [str(uuid4()) for _ in range(201)]
        resp = await async_client.post(
            "/api/v1/admin/teams/bulk",
            json={"action": "verify", "ids": ids},
            headers=admin_token,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "error" in data
        assert "200" in data["error"]


class TestBulkPayments:
    @pytest.mark.asyncio
    async def test_bulk_payments_verify_success(
        self, async_client, db_session, test_data, admin_token
    ):
        event, team = test_data["event"], test_data["team"]
        # Verify pada invoice Duitku butuh duitku_reference (sudah terbit invoice provider)
        p1 = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk Pay 1",
            phone=f"08111{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
            amount=1000,
            votes=1,
            duitku_reference="DUITKU-REF-BULK-1",
        )
        p2 = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk Pay 2",
            phone=f"08222{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
            amount=2000,
            votes=2,
            duitku_reference="DUITKU-REF-BULK-2",
        )

        resp = await async_client.post(
            "/api/v1/admin/payments/bulk",
            json={"action": "verify", "ids": [p1.id, p2.id], "reason": "Konfirmasi manual bulk"},
            headers=admin_token,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["requested"] == 2
        assert data["succeeded"] == 2
        assert data["failed"] == []

        # Verify DB - use fresh query to see committed changes from endpoint's session
        from sqlalchemy import select
        for pay_id in (p1.id, p2.id):
            payment = (await db_session.execute(
                select(Payment).where(Payment.id == pay_id).execution_options(populate_existing=True)
            )).scalar_one()
            assert payment.status == PaymentStatus.SUCCESS
            assert (
                payment.duitku_payload.get("_manual_resolution", {}).get("action")
                == "confirm_paid"
            )

    @pytest.mark.asyncio
    async def test_bulk_payments_verify_partial(
        self, async_client, db_session, test_data, admin_token
    ):
        event, team = test_data["event"], test_data["team"]
        p_ok = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk OK",
            phone=f"08333{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
            duitku_reference="DUITKU-REF-OK",
        )
        p_already = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk Already",
            phone=f"08444{uuid4().hex[:6]}",
            status=PaymentStatus.SUCCESS,  # already success
        )
        p_missing = str(uuid4())

        resp = await async_client.post(
            "/api/v1/admin/payments/bulk",
            json={"action": "verify", "ids": [p_ok.id, p_already.id, p_missing], "reason": "Mixed"},
            headers=admin_token,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["requested"] == 3
        assert data["succeeded"] == 1
        assert len(data["failed"]) == 2
        # p_already: "Pembayaran sudah lunas"
        # p_missing: "Pembayaran tidak ditemukan"

    @pytest.mark.asyncio
    async def test_bulk_payments_cancel_success(
        self, async_client, db_session, test_data, admin_token
    ):
        event, team = test_data["event"], test_data["team"]
        # Cancel hanya untuk invoice TANPA duitku_reference
        p1 = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk Cancel 1",
            phone=f"08555{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
            duitku_reference=None,
        )
        p2 = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk Cancel 2",
            phone=f"08666{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
            duitku_reference=None,
        )

        resp = await async_client.post(
            "/api/v1/admin/payments/bulk",
            json={"action": "cancel", "ids": [p1.id, p2.id], "reason": "Batalkan manual bulk"},
            headers=admin_token,
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["requested"] == 2
        assert data["succeeded"] == 2

        # Verify DB - use fresh query to see committed changes from endpoint's session
        from sqlalchemy import select
        for pay_id in (p1.id, p2.id):
            payment = (await db_session.execute(
                select(Payment).where(Payment.id == pay_id).execution_options(populate_existing=True)
            )).scalar_one()
            assert payment.status == PaymentStatus.CANCELED
            assert (
                payment.duitku_payload.get("_manual_resolution", {}).get("action") == "cancel"
            )
            assert payment.duitku_payload.get("_inquiry_state") == "rejected"

    @pytest.mark.asyncio
    async def test_bulk_payments_cannot_delete(
        self, async_client, db_session, test_data, admin_token
    ):
        event, team = test_data["event"], test_data["team"]
        p = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk No Del",
            phone=f"08777{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
        )

        resp = await async_client.post(
            "/api/v1/admin/payments/bulk",
            json={"action": "delete", "ids": [p.id]},
            headers=admin_token,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "error" in data
        assert "tidak dapat dihapus" in data["error"]

    @pytest.mark.asyncio
    async def test_bulk_payments_cancel_with_duitku_ref_fails(
        self, async_client, db_session, test_data, admin_token
    ):
        """Payment dengan duitku_reference tidak bisa dibatalkan bulk."""
        event, team = test_data["event"], test_data["team"]
        p = await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Bulk Has Ref",
            phone=f"08888{uuid4().hex[:6]}",
            status=PaymentStatus.PENDING,
        )
        # Tambahkan duitku_reference
        p.duitku_reference = "DUITKU-REF-123"
        await db_session.commit()

        resp = await async_client.post(
            "/api/v1/admin/payments/bulk",
            json={"action": "cancel", "ids": [p.id], "reason": "Should fail"},
            headers=admin_token,
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert data["failed"][0]["reason"].startswith("Invoice sudah memiliki referensi Duitku")


class TestBulkSupporters:
    @pytest.mark.asyncio
    async def test_bulk_supporters_export_only(
        self, async_client, db_session, test_data, admin_token
    ):
        """Supporters hanya mendukung export, tidak aksi verify/delete."""
        event, team = test_data["event"], test_data["team"]
        await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Supporter 1",
            phone="08999123456",
            status=PaymentStatus.SUCCESS,
        )
        await _create_payment(
            db_session,
            event_id=event.id,
            team_id=team.id,
            name="Supporter 2",
            phone="08000123456",
            status=PaymentStatus.SUCCESS,
        )

        # Export pakai composite ID format event_id:phone
        supporter_ids = [f"{event.id}:08999123456", f"{event.id}:08000123456"]
        resp = await async_client.post(
            "/api/v1/admin/supporters/bulk",
            json={"action": "export", "ids": supporter_ids},
            headers=admin_token,
        )
        assert resp.status_code == 200, resp.text
        assert "spreadsheetml" in resp.headers.get("content-type", "")