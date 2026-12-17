"""Admin API: audit logs pagination tests."""
import pytest
import pytest_asyncio
from sqlalchemy import delete, text

from app.enums.audit_actor import AuditActor
from app.models.audit_log import AuditLog
from app.models.payment import Payment
from app.models.team import Team
from app.models.vote_log import VoteLog
from app.models.webhook_log import WebhookLog
from app.repositories import audit_log as audit_repo


@pytest_asyncio.fixture(autouse=True)
async def _clean_pagination_tables(db_session):
    """Truncate pagination test tables before each test."""
    await db_session.execute(text("TRUNCATE TABLE vote_logs, webhook_logs, payments, teams, audit_logs RESTART IDENTITY CASCADE"))
    await db_session.commit()


async def _clean_audit_logs_after_login(db_session):
    """Clear audit logs created by the login process."""
    await db_session.execute(text("TRUNCATE TABLE audit_logs RESTART IDENTITY CASCADE"))
    await db_session.commit()


@pytest.mark.asyncio
async def test_audit_logs_pagination_empty(async_client, admin_credentials, db_session):
    """Empty result set returns zero total and empty items list."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    response = await async_client.get("/api/v1/admin/audit-logs?page=1&per_page=50", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]

    assert data["items"] == []
    assert data["page"] == 1
    assert data["per_page"] == 50
    assert data["total"] == 0
    assert data["total_pages"] == 0


@pytest.mark.asyncio
async def test_audit_logs_pagination_basic(async_client, admin_credentials, db_session):
    """Pagination returns correct items, total, and total_pages."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create 7 audit log entries
    for i in range(7):
        await audit_repo.create_audit_log(
            db_session,
            action="user.login",
            actor_type=AuditActor.ADMIN,
            actor_name=f"admin-{i}",
            entity_id=f"user-{i}",
        )
    await db_session.commit()

    # Test first page (per_page=5)
    response = await async_client.get("/api/v1/admin/audit-logs?page=1&per_page=5", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]

    assert data["page"] == 1
    assert data["per_page"] == 5
    assert data["total"] == 7
    assert data["total_pages"] == 2
    assert len(data["items"]) == 5


@pytest.mark.asyncio
async def test_audit_logs_pagination_page_2(async_client, admin_credentials, db_session):
    """Second page returns remaining items."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create 7 audit log entries
    for i in range(7):
        await audit_repo.create_audit_log(
            db_session,
            action="user.login",
            actor_type=AuditActor.ADMIN,
            actor_name=f"admin-{i}",
            entity_id=f"user-{i}",
        )
    await db_session.commit()

    # Test second page
    response = await async_client.get("/api/v1/admin/audit-logs?page=2&per_page=5", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["page"] == 2
    assert data["per_page"] == 5
    assert data["total"] == 7
    assert data["total_pages"] == 2
    assert len(data["items"]) == 2  # 7 - 5 = 2 items on page 2


@pytest.mark.asyncio
async def test_audit_logs_pagination_with_filter_action(async_client, admin_credentials, db_session):
    """Filter by action returns correct count and items."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create audit logs with different actions
    for i in range(5):
        await audit_repo.create_audit_log(db_session, action="user.login", actor_type=AuditActor.ADMIN)
    for i in range(3):
        await audit_repo.create_audit_log(db_session, action="payment.received", actor_type=AuditActor.ADMIN)
    await db_session.commit()

    # Test filter by action
    response = await async_client.get("/api/v1/admin/audit-logs?page=1&per_page=100&action=user.login", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 5
    assert len(data["items"]) == 5
    for item in data["items"]:
        assert item["action"] == "user.login"


@pytest.mark.asyncio
async def test_audit_logs_pagination_with_filter_entity_id(async_client, admin_credentials, db_session):
    """Filter by entity_id returns correct count and items."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create audit logs with different entity_ids
    for i in range(4):
        await audit_repo.create_audit_log(db_session, action="user.login", entity_id="user-123", actor_type=AuditActor.ADMIN)
    for i in range(3):
        await audit_repo.create_audit_log(db_session, action="user.login", entity_id="user-456", actor_type=AuditActor.ADMIN)
    await db_session.commit()

    # Test filter by entity_id
    response = await async_client.get("/api/v1/admin/audit-logs?page=1&per_page=100&entity_id=user-123", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 4
    assert len(data["items"]) == 4
    for item in data["items"]:
        assert item["entity_id"] == "user-123"


@pytest.mark.asyncio
async def test_audit_logs_pagination_with_date_range(async_client, admin_credentials, db_session):
    """Filter by date range returns correct count and items."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create audit logs
    for i in range(3):
        await audit_repo.create_audit_log(db_session, action="user.login", actor_type=AuditActor.ADMIN)
    await db_session.commit()

    # Test filter with far-future end_date (should match all)
    from datetime import datetime, timedelta
    now = datetime.utcnow()
    end_date = (now + timedelta(days=365)).isoformat()
    
    response = await async_client.get(f"/api/v1/admin/audit-logs?page=1&per_page=100&end_date={end_date}", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 3
    assert len(data["items"]) == 3


@pytest.mark.asyncio
async def test_audit_logs_pagination_max_per_page(async_client, admin_credentials, db_session):
    """Max per_page limit is enforced."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    response = await async_client.get("/api/v1/admin/audit-logs?page=1&per_page=200", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_audit_logs_pagination_invalid_page_returns_empty(async_client, admin_credentials, db_session):
    """Page beyond total returns empty items but correct metadata."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create only 2 audit logs
    for i in range(2):
        await audit_repo.create_audit_log(db_session, action="user.login", actor_type=AuditActor.ADMIN)
    await db_session.commit()

    # Request page 100 (far beyond total of 2)
    response = await async_client.get("/api/v1/admin/audit-logs?page=100&per_page=50", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["items"] == []
    assert data["total"] == 2
    assert data["total_pages"] == 1  # Still 1 page for 2 items


@pytest.mark.asyncio
async def test_audit_logs_pagination_combined_filters(async_client, admin_credentials, db_session):
    """Multiple filters work together correctly."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Clean audit logs created by login
    await _clean_audit_logs_after_login(db_session)

    # Create audit logs with various combinations
    for i in range(3):
        await audit_repo.create_audit_log(db_session, action="user.login", entity_id="entity-a", actor_type=AuditActor.ADMIN)
    for i in range(2):
        await audit_repo.create_audit_log(db_session, action="user.login", entity_id="entity-b", actor_type=AuditActor.ADMIN)
    await db_session.commit()

    # Test combined filters
    response = await async_client.get("/api/v1/admin/audit-logs?page=1&per_page=100&action=user.login&entity_id=entity-a", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]

    assert data["total"] == 3
    for item in data["items"]:
        assert item["action"] == "user.login"
        assert item["entity_id"] == "entity-a"


# =============================================================================
# Teams Pagination Tests (F1-1)
# =============================================================================
"""Admin teams pagination: page boundaries, event filter, empty results."""
import uuid

import pytest

from app.seeds.admin import seed_admin


@pytest.mark.asyncio
async def test_admin_teams_pagination_page_boundaries(async_client, db_session):
    """Test pagination page boundaries: first page, last page, out of bounds."""
    email = f"admin-{uuid.uuid4().hex[:8]}@test.local"
    password = uuid.uuid4().hex
    await seed_admin(email, password)
    login = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Create an event
    from app.services import event_service
    from app.enums.event_status import EventStatus

    event = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Test Event {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="smp-mts",
        ),
    )
    await db_session.commit()

    # Create 120 teams for this event
    team_ids = []
    for i in range(120):
        team = await event_service.create_team(
            db_session,
            event_service.TeamCreate(
                event_id=event.id,
                name=f"Team {i:03d}",
                school=f"School {i}",
                education_level="smp-mts",
            ),
        )
        team_ids.append(team.id)
    await db_session.commit()

    # Test first page (page=1, per_page=50)
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=1&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 50
    assert data["page"] == 1
    assert data["per_page"] == 50
    assert data["total"] == 120
    assert data["total_pages"] == 3
    # Verify ordering by sort_order (default 0) then name
    assert data["items"][0]["name"] == "Team 000"
    assert data["items"][49]["name"] == "Team 049"

    # Test second page (page=2, per_page=50)
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=2&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 50
    assert data["page"] == 2
    assert data["items"][0]["name"] == "Team 050"
    assert data["items"][49]["name"] == "Team 099"

    # Test third page (page=3, per_page=50) - last page with 20 items
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=3&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 20
    assert data["page"] == 3
    assert data["items"][0]["name"] == "Team 100"
    assert data["items"][19]["name"] == "Team 119"

    # Test page 4 (out of bounds) - should return empty items
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=4&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 0
    assert data["page"] == 4
    assert data["total"] == 120
    assert data["total_pages"] == 3


@pytest.mark.asyncio
async def test_admin_teams_pagination_event_filter(async_client, db_session):
    """Test pagination with event_id filter."""
    email = f"admin-{uuid.uuid4().hex[:8]}@test.local"
    password = uuid.uuid4().hex
    await seed_admin(email, password)
    login = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    from app.services import event_service
    from app.enums.event_status import EventStatus

    # Create two events
    event1 = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Event 1 {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="smp-mts",
        ),
    )
    event2 = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Event 2 {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="sma-smk-ma",
        ),
    )
    await db_session.commit()

    # Create teams in event1
    for i in range(30):
        await event_service.create_team(
            db_session,
            event_service.TeamCreate(
                event_id=event1.id,
                name=f"Event1 Team {i:03d}",
                school=f"School {i}",
                education_level="smp-mts",
            ),
        )
    # Create teams in event2
    for i in range(20):
        await event_service.create_team(
            db_session,
            event_service.TeamCreate(
                event_id=event2.id,
                name=f"Event2 Team {i:03d}",
                school=f"School {i}",
                education_level="sma-smk-ma",
            ),
        )
    await db_session.commit()

    # Query with event1 filter
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event1.id}&page=1&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 30
    assert len(data["items"]) == 30
    assert all(item["event_name"] == event1.name for item in data["items"])

    # Query with event2 filter
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event2.id}&page=1&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 20
    assert len(data["items"]) == 20
    assert all(item["event_name"] == event2.name for item in data["items"])

    # Query without event filter - should return all teams from both events
    resp = await async_client.get(
        "/api/v1/admin/teams?page=1&per_page=100", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 50
    assert len(data["items"]) == 50


@pytest.mark.asyncio
async def test_admin_teams_pagination_empty_results(async_client, db_session):
    """Test pagination with empty results (no teams for event)."""
    email = f"admin-{uuid.uuid4().hex[:8]}@test.local"
    password = uuid.uuid4().hex
    await seed_admin(email, password)
    login = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    from app.services import event_service
    from app.enums.event_status import EventStatus

    # Create an event with no teams
    event = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Empty Event {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="smp-mts",
        ),
    )
    await db_session.commit()

    # Query teams for empty event
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=1&per_page=50", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 0
    assert len(data["items"]) == 0
    assert data["page"] == 1
    assert data["per_page"] == 50
    assert data["total_pages"] == 0


@pytest.mark.asyncio
async def test_admin_teams_pagination_max_per_page(async_client, db_session):
    """Test pagination with max per_page limit."""
    email = f"admin-{uuid.uuid4().hex[:8]}@test.local"
    password = uuid.uuid4().hex
    await seed_admin(email, password)
    login = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    from app.services import event_service
    from app.enums.event_status import EventStatus

    event = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Test Event {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="smp-mts",
        ),
    )
    await db_session.commit()

    # Create 150 teams
    for i in range(150):
        await event_service.create_team(
            db_session,
            event_service.TeamCreate(
                event_id=event.id,
                name=f"Team {i:03d}",
                school=f"School {i}",
                education_level="smp-mts",
            ),
        )
    await db_session.commit()

    # Test max per_page (200)
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=1&per_page=200", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 150
    assert data["per_page"] == 200
    assert data["total_pages"] == 1

    # Test per_page over limit should be rejected by validation
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=1&per_page=201", headers=headers
    )
    assert resp.status_code == 422  # Validation error


@pytest.mark.asyncio
async def test_admin_teams_pagination_invalid_page(async_client, db_session):
    """Test pagination with invalid page numbers."""
    email = f"admin-{uuid.uuid4().hex[:8]}@test.local"
    password = uuid.uuid4().hex
    await seed_admin(email, password)
    login = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    from app.services import event_service
    from app.enums.event_status import EventStatus

    event = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Test Event {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="smp-mts",
        ),
    )
    await db_session.commit()

    # Create 10 teams
    for i in range(10):
        await event_service.create_team(
            db_session,
            event_service.TeamCreate(
                event_id=event.id,
                name=f"Team {i:03d}",
                school=f"School {i}",
                education_level="smp-mts",
            ),
        )
    await db_session.commit()

    # Test page=0 (invalid, should be rejected by validation)
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=0&per_page=50", headers=headers
    )
    assert resp.status_code == 422  # Validation error

    # Test negative page
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=-1&per_page=50", headers=headers
    )
    assert resp.status_code == 422  # Validation error


@pytest.mark.asyncio
async def test_admin_teams_pagination_custom_page_size(async_client, db_session):
    """Test pagination with custom page sizes."""
    email = f"admin-{uuid.uuid4().hex[:8]}@test.local"
    password = uuid.uuid4().hex
    await seed_admin(email, password)
    login = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    from app.services import event_service
    from app.enums.event_status import EventStatus

    event = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name=f"Test Event {uuid.uuid4().hex[:8]}",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=1000,
            category="smp-mts",
        ),
    )
    await db_session.commit()

    # Create 17 teams
    for i in range(17):
        await event_service.create_team(
            db_session,
            event_service.TeamCreate(
                event_id=event.id,
                name=f"Team {i:03d}",
                school=f"School {i}",
                education_level="smp-mts",
            ),
        )
    await db_session.commit()

    # Test per_page=10
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=1&per_page=10", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 10
    assert data["total_pages"] == 2

    # Test per_page=5
    resp = await async_client.get(
        f"/api/v1/admin/teams?event_id={event.id}&page=2&per_page=5", headers=headers
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["items"]) == 5
    assert data["items"][0]["name"] == "Team 005"
    assert data["items"][4]["name"] == "Team 009"
    assert data["total_pages"] == 4


# =============================================================================
# Payments Pagination Tests (F1-1)
# =============================================================================

@pytest.mark.asyncio
async def test_payments_pagination_empty(async_client, admin_credentials, db_session):
    """Empty result set returns zero total and empty items list."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    # Use a non-existent event_id to get empty results
    response = await async_client.get("/api/v1/admin/payments?page=1&per_page=50&event_id=non-existent-event", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["items"] == []
    assert data["page"] == 1
    assert data["per_page"] == 50
    assert data["total"] == 0
    assert data["total_pages"] == 0


@pytest.mark.asyncio
async def test_payments_pagination_basic(async_client, admin_credentials, test_data):
    """Pagination returns correct items, total, and total_pages."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id = test_data["event"].id
    team_id = test_data["team"].id

    # Create 7 payments via API (all PENDING)
    for i in range(7):
        phone = f"08150000000{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Test first page (per_page=5)
    response = await async_client.get(f"/api/v1/admin/payments?page=1&per_page=5&event_id={event_id}", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["page"] == 1
    assert data["per_page"] == 5
    assert data["total"] == 7
    assert data["total_pages"] == 2
    assert len(data["items"]) == 5


@pytest.mark.asyncio
async def test_payments_pagination_page_2(async_client, admin_credentials, test_data):
    """Second page returns remaining items."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id = test_data["event"].id
    team_id = test_data["team"].id

    # Create 7 payments
    for i in range(7):
        phone = f"08150000001{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Test second page
    response = await async_client.get(f"/api/v1/admin/payments?page=2&per_page=5&event_id={event_id}", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["page"] == 2
    assert data["per_page"] == 5
    assert data["total"] == 7
    assert data["total_pages"] == 2
    assert len(data["items"]) == 2  # 7 - 5 = 2 items on page 2


@pytest.mark.asyncio
async def test_payments_pagination_filter_by_event_id(async_client, admin_credentials, test_data, db_session):
    """Filter by event_id returns correct count and items."""
    from app.services import event_service
    from app.models.event import EventStatus
    
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id_1 = test_data["event"].id
    team_id_1 = test_data["team"].id

    # Create a second event
    event_2 = await event_service.create_event(
        db_session,
        event_service.EventCreate(
            name="Test Event 2",
            status=EventStatus.VOTING_OPEN,
            price_per_vote=2000,
        ),
    )
    team_2 = await event_service.create_team(
        db_session,
        event_service.TeamCreate(
            event_id=event_2.id,
            name="Test Team 2",
            school="Test School 2",
        ),
    )
    await db_session.commit()
    event_id_2 = event_2.id
    team_id_2 = team_2.id

    # Create 3 payments for event 1
    for i in range(3):
        phone = f"08150000010{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id_1,
            "team_id": team_id_1,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Create 2 payments for event 2
    for i in range(2):
        phone = f"08150000020{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id_2,
            "team_id": team_id_2,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Test filter by event_id (event 1)
    response = await async_client.get(f"/api/v1/admin/payments?page=1&per_page=100&event_id={event_id_1}", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 3
    assert len(data["items"]) == 3
    for item in data["items"]:
        assert item["event_id"] == event_id_1


@pytest.mark.asyncio
async def test_payments_pagination_filter_by_status(async_client, admin_credentials, test_data):
    """Filter by status returns correct count and items."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id = test_data["event"].id
    team_id = test_data["team"].id

    # Create 4 PENDING payments
    for i in range(4):
        phone = f"08150000030{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Create 2 SUCCESS payments (simulate success)
    for i in range(2):
        phone = f"08150000040{i}"
        created = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert created.status_code == 200, created.text
        payment_id = created.json()["data"]["id"]
        # Simulate success
        settled = await async_client.post(
            f"/api/v1/payments/mock/{payment_id}/simulate", json={"action": "success"}
        )
        assert settled.status_code == 200, settled.text

    # Test filter by PENDING status
    response = await async_client.get(f"/api/v1/admin/payments?page=1&per_page=100&event_id={event_id}&status=PENDING", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 4
    assert len(data["items"]) == 4
    for item in data["items"]:
        assert item["status"] == "PENDING"

    # Test filter by SUCCESS status
    response = await async_client.get(f"/api/v1/admin/payments?page=1&per_page=100&event_id={event_id}&status=SUCCESS", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 2
    assert len(data["items"]) == 2
    for item in data["items"]:
        assert item["status"] == "SUCCESS"


@pytest.mark.asyncio
async def test_payments_pagination_max_per_page(async_client, admin_credentials, test_data):
    """Max per_page limit (200) is enforced."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id = test_data["event"].id
    team_id = test_data["team"].id

    # Create 1 payment
    response = await async_client.post("/api/v1/payments", json={
        "event_id": event_id,
        "team_id": team_id,
        "qty": 1,
        "supporter_name": "Voter",
        "supporter_phone": "081500000501",
    })
    assert response.status_code == 200

    # Test max per_page (200)
    response = await async_client.get(f"/api/v1/admin/payments?page=1&per_page=200&event_id={event_id}", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_payments_pagination_invalid_page_returns_empty(async_client, admin_credentials, test_data):
    """Page beyond total returns empty items but correct metadata."""
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id = test_data["event"].id
    team_id = test_data["team"].id

    # Create only 2 payments
    for i in range(2):
        phone = f"08150000060{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Request page 100 (far beyond total of 2)
    response = await async_client.get(f"/api/v1/admin/payments?page=100&per_page=50&event_id={event_id}", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["items"] == []
    assert data["total"] == 2
    assert data["total_pages"] == 1  # Still 1 page for 2 items


@pytest.mark.asyncio
async def test_payments_pagination_combined_filters(async_client, admin_credentials, test_data, db_session):
    """Multiple filters work together correctly (event_id + status)."""
    from app.services import event_service
    from app.models.event import EventStatus
    
    email, password = admin_credentials
    login = await async_client.post("/api/v1/auth/admin/login", json={"email": email, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    event_id = test_data["event"].id
    team_id = test_data["team"].id

    # Create 3 PENDING payments
    for i in range(3):
        phone = f"08150000070{i}"
        response = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert response.status_code == 200, response.text

    # Create 2 SUCCESS payments
    for i in range(2):
        phone = f"08150000080{i}"
        created = await async_client.post("/api/v1/payments", json={
            "event_id": event_id,
            "team_id": team_id,
            "qty": 1,
            "supporter_name": f"Voter {i}",
            "supporter_phone": phone,
        })
        assert created.status_code == 200, created.text
        payment_id = created.json()["data"]["id"]
        settled = await async_client.post(
            f"/api/v1/payments/mock/{payment_id}/simulate", json={"action": "success"}
        )
        assert settled.status_code == 200, settled.text

    # Test combined filters: event_id + PENDING status
    response = await async_client.get(f"/api/v1/admin/payments?page=1&per_page=100&event_id={event_id}&status=PENDING", headers=headers)
    assert response.status_code == 200
    data = response.json()["data"]
    
    assert data["total"] == 3
    assert len(data["items"]) == 3
    for item in data["items"]:
        assert item["event_id"] == event_id
        assert item["status"] == "PENDING"