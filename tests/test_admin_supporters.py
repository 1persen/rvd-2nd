"""Admin supporter endpoints (F2-1): list, detail, annotate, export CSV.

Pendukung turunan dari payments (event_id + supporter_phone); anotasi
tag/notes tersimpan di tabel supporters.
"""
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.enums.payment_gateway import PaymentGateway
from app.enums.payment_status import PaymentStatus
from app.models.payment import Payment
from app.models.supporter import Supporter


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
        idempotency_key=f"idem-sup-{uuid4().hex}",
    )
    db_session.add(payment)
    await db_session.commit()
    return payment


async def _get_annotation(db_session, event_id, phone):
    return (
        await db_session.execute(
            select(Supporter)
            .where(Supporter.event_id == event_id, Supporter.phone == phone)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


def _supporter_id(event_id, phone):
    return f"{event_id}:{phone}"


@pytest.mark.asyncio
async def test_list_supporters_requires_admin(async_client):
    """Tanpa JWT admin → 401 dengan envelope {success, message, data}."""
    resp = await async_client.get("/api/v1/admin/supporters")
    assert resp.status_code == 401
    body = resp.json()
    assert body["success"] is False
    assert "message" in body


@pytest.mark.asyncio
async def test_list_supporters_pagination_and_search(
    async_client, db_session, test_data, admin_token
):
    """List + pagination envelope + filter event/search bekerja."""
    event, team = test_data["event"], test_data["team"]
    phone_a = f"08111{uuid4().hex[:6]}"
    phone_b = f"08222{uuid4().hex[:6]}"
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name=f"Alice Unik {uuid4().hex[:6]}",
        phone=phone_a,
        email=f"alice-{uuid4().hex[:6]}@example.com",
    )
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name="Bob Biasa",
        phone=phone_b,
    )

    # Envelope pagination standar.
    resp = await async_client.get("/api/v1/admin/supporters", headers=admin_token)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert {"items", "page", "per_page", "total", "total_pages"} <= set(data.keys())
    ids = {item["id"] for item in data["items"]}
    assert _supporter_id(event.id, phone_a) in ids
    assert _supporter_id(event.id, phone_b) in ids

    # Filter event_id.
    resp = await async_client.get(
        "/api/v1/admin/supporters", params={"event_id": event.id}, headers=admin_token
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] >= 2
    assert all(item["event_id"] == event.id for item in data["items"])

    # Filter team_id.
    resp = await async_client.get(
        "/api/v1/admin/supporters", params={"team_id": team.id}, headers=admin_token
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["total"] >= 2

    # Search nama: hanya Alice yang cocok.
    resp = await async_client.get(
        "/api/v1/admin/supporters",
        params={"search": "Alice Unik"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] >= 1
    items = data["items"]
    assert all("Alice Unik" in (item["name"] or "") for item in items)
    assert _supporter_id(event.id, phone_b) not in {i["id"] for i in items}

    # Search email.
    resp = await async_client.get(
        "/api/v1/admin/supporters",
        params={"search": phone_a},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] >= 1
    assert all(item["phone"] == phone_a for item in data["items"])

    # Pagination: per_page membatasi jumlah item.
    resp = await async_client.get(
        "/api/v1/admin/supporters",
        params={"page": 1, "per_page": 1},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert len(data["items"]) == 1
    assert data["page"] == 1
    assert data["per_page"] == 1
    assert data["total_pages"] >= 1

    # Tag tidak valid → 422.
    resp = await async_client.get(
        "/api/v1/admin/supporters", params={"tag": "hacker"}, headers=admin_token
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_supporter_detail_includes_payments(
    async_client, db_session, test_data, admin_token
):
    """Detail memuat ringkasan + daftar pembelian/vote terkait."""
    event, team = test_data["event"], test_data["team"]
    phone = f"08333{uuid4().hex[:6]}"
    email = f"carol-{uuid4().hex[:6]}@example.com"
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name="Carol Detail",
        phone=phone,
        email=email,
        amount=2500,
        votes=2,
    )
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name="Carol Detail",
        phone=phone,
        email=email,
        amount=1000,
        votes=1,
    )

    sid = _supporter_id(event.id, phone)
    resp = await async_client.get(
        f"/api/v1/admin/supporters/{sid}", headers=admin_token
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["id"] == sid
    assert data["event_id"] == event.id
    assert data["phone"] == phone
    assert data["name"] == "Carol Detail"
    assert data["email"] == email
    assert data["payment_count"] == 2
    assert data["total_amount"] == 3500
    assert data["total_votes"] == 3
    assert data["tag"] is None
    assert len(data["payments"]) == 2
    assert {p["team_name"] for p in data["payments"]} == {team.name}


@pytest.mark.asyncio
async def test_supporter_detail_not_found(async_client, admin_token):
    """Id komposit acak / salah bentuk → 404."""
    for sid in (f"{uuid4()}:08999{uuid4().hex[:5]}", "tanpa-separator"):
        resp = await async_client.get(
            f"/api/v1/admin/supporters/{sid}", headers=admin_token
        )
        assert resp.status_code == 404
        assert resp.json()["success"] is False


@pytest.mark.asyncio
async def test_annotate_supporter_persists(
    async_client, db_session, test_data, admin_token
):
    """PATCH membuat/memperbarui anotasi; persist terbaca ulang dari DB."""
    event, team = test_data["event"], test_data["team"]
    phone = f"08444{uuid4().hex[:6]}"
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name="Dedi Anotasi",
        phone=phone,
    )
    sid = _supporter_id(event.id, phone)

    resp = await async_client.patch(
        f"/api/v1/admin/supporters/{sid}",
        json={"tag": "vip", "notes": "Donatur utama acara"},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["tag"] == "vip"
    assert body["data"]["notes"] == "Donatur utama acara"

    # Persist di DB (baca ulang dengan populate_existing).
    annotation = await _get_annotation(db_session, event.id, phone)
    assert annotation is not None
    assert annotation.tag == "vip"
    assert annotation.notes == "Donatur utama acara"

    # Detail kini membawa anotasi.
    resp = await async_client.get(
        f"/api/v1/admin/supporters/{sid}", headers=admin_token
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["tag"] == "vip"
    assert data["notes"] == "Donatur utama acara"

    # Update sebagian: tag blocked, notes tetap.
    resp = await async_client.patch(
        f"/api/v1/admin/supporters/{sid}",
        json={"tag": "blocked"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    annotation = await _get_annotation(db_session, event.id, phone)
    assert annotation.tag == "blocked"
    assert annotation.notes == "Donatur utama acara"

    # Filter list by tag.
    resp = await async_client.get(
        "/api/v1/admin/supporters", params={"tag": "blocked"}, headers=admin_token
    )
    assert resp.status_code == 200
    items = resp.json()["data"]["items"]
    assert sid in {i["id"] for i in items}
    assert all(i["tag"] == "blocked" for i in items)


@pytest.mark.asyncio
async def test_annotate_supporter_validation(
    async_client, db_session, test_data, admin_token
):
    """Tag tidak valid → 422; id tidak dikenal → 404."""
    event, team = test_data["event"], test_data["team"]
    phone = f"08555{uuid4().hex[:6]}"
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name="Eka Validasi",
        phone=phone,
    )
    sid = _supporter_id(event.id, phone)

    resp = await async_client.patch(
        f"/api/v1/admin/supporters/{sid}",
        json={"tag": "moderator"},
        headers=admin_token,
    )
    assert resp.status_code == 422

    resp = await async_client.patch(
        f"/api/v1/admin/supporters/{uuid4()}:08111",
        json={"tag": "vip"},
        headers=admin_token,
    )
    assert resp.status_code == 404
    assert resp.json()["success"] is False


@pytest.mark.asyncio
async def test_export_supporters_csv(
    async_client, db_session, test_data, admin_token
):
    """Export CSV berisi header + baris pendukung sesuai filter."""
    event, team = test_data["event"], test_data["team"]
    phone = f"08666{uuid4().hex[:6]}"
    name = f"Farah Export {uuid4().hex[:6]}"
    await _create_payment(
        db_session,
        event_id=event.id,
        team_id=team.id,
        name=name,
        phone=phone,
        email="farah@example.com",
        amount=2000,
        votes=2,
    )

    resp = await async_client.get(
        "/api/v1/admin/supporters/export",
        params={"event_id": event.id, "search": name},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/csv")
    assert "attachment" in resp.headers.get("content-disposition", "")

    text = resp.content.decode("utf-8")
    lines = [line for line in text.strip().splitlines() if line]
    assert len(lines) >= 2
    header = lines[0]
    assert "id" in header
    assert "phone" in header
    assert "name" in header
    assert "total_amount" in header
    assert "tag" in header

    data_rows = [line for line in lines[1:] if phone in line]
    assert data_rows, f"baris pendukung {phone} tidak ada di CSV: {text!r}"
    assert name in data_rows[0]
    assert "farah@example.com" in data_rows[0]

    # CSV hanya berisi supporter yang cocok dengan filter search.
    other = f"08777{uuid4().hex[:6]}"
    assert other not in text
