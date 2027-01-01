"""F1-4: Audit severity & category — classify(), auto-fill di choke point,
filter endpoint admin, dan verifikasi backfill migration."""
import importlib.util
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from app.models.audit_log import AuditLog
from app.repositories import audit_log as audit_repo
from app.services import audit_service

ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = (
    ROOT
    / "migrations"
    / "versions"
    / "c2f5a8d1e4b7_add_severity_category_to_audit_logs.py"
)


def _load_migration_module():
    """Muat modul migration (bukan package) untuk mengambil BACKFILL_SQL asli."""
    spec = importlib.util.spec_from_file_location(
        "f14_severity_migration", MIGRATION_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest_asyncio.fixture
async def admin_token(async_client, admin_credentials):
    """Login as admin and return Authorization header."""
    email, password = admin_credentials
    resp = await async_client.post(
        "/api/v1/auth/admin/login", json={"email": email, "password": password}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['data']['access_token']}"}


async def _create_log(db_session, *, action, detail=None, entity_id=None):
    """Tulis satu baris audit via choke point (auto-classified)."""
    log = await audit_repo.create_audit_log(
        db_session,
        action=action,
        actor_type=None,
        entity_type=None,
        entity_id=entity_id,
        detail=detail,
    )
    await db_session.commit()
    return log


async def _get_log(db_session, log_id):
    return (
        await db_session.execute(
            select(AuditLog)
            .where(AuditLog.id == log_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


# ---------------------------------------------------------------------------
# Unit: classify()
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "action,severity,category",
    [
        ("admin.login", "info", "auth"),
        ("user.create", "warning", "auth"),
        ("event.create", "info", "data"),
        ("event.update", "info", "data"),
        ("event.delete", "warning", "data"),
        ("team.create", "info", "data"),
        ("team.update", "info", "data"),
        ("team.delete", "warning", "data"),
        ("team.import", "warning", "data"),
        ("vote.created", "info", "payment"),
        ("payment.manual_resolve", "critical", "payment"),
        ("payment.refund.success", "warning", "payment"),
        ("payment.refund.rejected", "warning", "payment"),
        ("payment.refund.uncertain", "critical", "payment"),
    ],
)
def test_classify_curated_actions(action, severity, category):
    """Semua 14 action curated dari laporan audit dipetakan eksplisit."""
    assert audit_service.classify(action) == (severity, category)


@pytest.mark.parametrize(
    "action,detail,severity,category",
    [
        # Middleware: kategori dari path segment SETELAH /api/v1.
        ("POST /api/v1/admin/events", {"status_code": 200}, "info", "data"),
        ("DELETE /api/v1/events/e1/teams/t1", {"status_code": 204}, "info", "data"),
        ("PUT /api/v1/admin/payments/p1/resolve", {"status_code": 200}, "info", "data"),
        # ...auth → auth, payments → payment.
        ("POST /api/v1/auth/admin/logout", {"status_code": 200}, "info", "auth"),
        ("POST /api/v1/payments/x/refund", {"status_code": 200}, "info", "payment"),
        # Middleware: severity dari status_code.
        ("POST /api/v1/admin/events", {"status_code": 400}, "warning", "data"),
        ("POST /api/v1/admin/events", {"status_code": 422}, "warning", "data"),
        ("POST /api/v1/admin/events", {"status_code": 500}, "critical", "data"),
        # Tanpa status_code (atau detail bukan dict) → info.
        ("POST /api/v1/admin/events", None, "info", "data"),
        ("POST /api/v1/admin/events", {"status_code": None}, "info", "data"),
    ],
)
def test_classify_middleware_actions(action, detail, severity, category):
    """Action dinamis middleware: category dari path, severity dari status_code."""
    assert audit_service.classify(action, detail) == (severity, category)


@pytest.mark.parametrize(
    "action",
    ["something.unknown", "weird action", "POST /other/path", "GET /api/v1x", ""],
)
def test_classify_unknown_defaults_to_info_system(action):
    """Action tak dikenal → bucket netral (info, system)."""
    assert audit_service.classify(action) == ("info", "system")


def test_classify_exact_action_wins_over_middleware_pattern():
    """Action curated yang kebetulan ber-format 'X /api/v1/...' tetap pakai tabel."""
    # "get" lowercase tidak dianggap middleware (head.isupper() gagal).
    assert audit_service.classify("payment.refund.uncertain", {"status_code": 500}) == (
        "critical",
        "payment",
    )


# ---------------------------------------------------------------------------
# Auto-classify saat create_audit_log dipanggil (choke point)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_audit_log_auto_fills_severity_and_category(db_session):
    """Kolom terisi otomatis di choke point, tanpa parameter eksplisit."""
    log = await _create_log(db_session, action="payment.refund.uncertain")
    row = await _get_log(db_session, log.id)
    assert row.severity == "critical"
    assert row.category == "payment"

    log2 = await _create_log(db_session, action="event.create")
    row2 = await _get_log(db_session, log2.id)
    assert row2.severity == "info"
    assert row2.category == "data"

    log3 = await _create_log(db_session, action="totally.unknown.action")
    row3 = await _get_log(db_session, log3.id)
    assert row3.severity == "info"
    assert row3.category == "system"


@pytest.mark.asyncio
async def test_audit_service_record_auto_classifies(db_session):
    """audit_service.record (jalur penulis lain) juga terklasifikasi otomatis."""
    await audit_service.record(
        db_session, action="admin.login", detail={"status_code": 200}
    )
    await db_session.commit()
    logs = await audit_repo.list_audit_logs(db_session, action="admin.login")
    assert logs, "audit row harus tertulis"
    assert logs[0].severity == "info"
    assert logs[0].category == "auth"


# ---------------------------------------------------------------------------
# Endpoint: filter severity & category
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_audit_logs_endpoint_returns_severity_and_category(
    async_client, db_session, admin_token
):
    unique = uuid.uuid4().hex[:8]
    critical = await _create_log(
        db_session, action="payment.manual_resolve", entity_id=f"pay-{unique}"
    )
    warning = await _create_log(
        db_session, action="event.delete", entity_id=f"evt-{unique}"
    )
    info = await _create_log(
        db_session, action="event.create", entity_id=f"evt2-{unique}"
    )

    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"entity_id": f"pay-{unique}"},
        headers=admin_token,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    data = body["data"]
    assert {"items", "page", "per_page", "total", "total_pages"} <= set(data.keys())
    item = next(x for x in data["items"] if x["id"] == critical.id)
    assert item["severity"] == "critical"
    assert item["category"] == "payment"

    # Filter severity=critical → hanya baris critical.
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"severity": "critical", "entity_id": f"pay-{unique}"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert [x["id"] for x in data["items"]] == [critical.id]

    # Filter severity=warning (entity berbeda) → hanya baris warning.
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"severity": "warning", "entity_id": f"evt-{unique}"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert [x["id"] for x in data["items"]] == [warning.id]

    # Filter category=data → subset yang benar, tanpa yang non-data.
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"category": "data", "entity_id": f"evt-{unique}"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert [x["id"] for x in data["items"]] == [warning.id]

    # Filter category=auth → 0 dari entity milik test ini.
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"category": "auth", "entity_id": f"evt2-{unique}"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 0
    assert data["items"] == []
    assert info.id not in [x["id"] for x in data["items"]]

    # Kombinasi severity + category.
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"severity": "critical", "category": "payment",
                "entity_id": f"pay-{unique}"},
        headers=admin_token,
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] == 1
    assert [x["id"] for x in data["items"]] == [critical.id]


@pytest.mark.asyncio
async def test_audit_logs_endpoint_rejects_invalid_filter_values(
    async_client, admin_token
):
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"severity": "bogus"},
        headers=admin_token,
    )
    assert resp.status_code == 422
    resp = await async_client.get(
        "/api/v1/admin/audit-logs",
        params={"category": "bogus"},
        headers=admin_token,
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_audit_logs_endpoint_requires_admin(async_client):
    resp = await async_client.get("/api/v1/admin/audit-logs")
    assert resp.status_code == 401
    body = resp.json()
    assert body["success"] is False
    assert "message" in body


# ---------------------------------------------------------------------------
# Backfill migration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_backfill_sql_classifies_preexisting_rows(db_session):
    """BACKFILL_SQL migration mengklasifikasi row 'pra-migration' yang masih
    memakai default (info/system) persis seperti classify()."""
    module = _load_migration_module()
    stamp = uuid.uuid4().hex[:8]
    actions = [
        ("payment.manual_resolve", "critical", "payment"),
        ("payment.refund.uncertain", "critical", "payment"),
        ("payment.refund.success", "warning", "payment"),
        ("payment.refund.rejected", "warning", "payment"),
        ("user.create", "warning", "auth"),
        ("admin.login", "info", "auth"),
        ("event.delete", "warning", "data"),
        ("team.import", "warning", "data"),
        ("event.create", "info", "data"),
        ("vote.created", "info", "payment"),
        ("totally.unknown.action", "info", "system"),
        ("POST /api/v1/auth/admin/logout", "info", "auth"),
        ("POST /api/v1/admin/events", "warning", "data"),
        ("POST /api/v1/payments/p/refund", "info", "payment"),
    ]

    # Simulasikan row pra-migration: kolom masih default (info/system) —
    # disisipkan langsung lewat SQL, bukan choke point.
    ids = []
    for action, _, _ in actions:
        log_id = f"alog-bf-{stamp}-{len(ids)}"
        ids.append(log_id)
        await db_session.execute(
            text(
                "INSERT INTO audit_logs (id, action, detail, severity, category,"
                " created_at) VALUES (:id, :action, CAST(:detail AS JSON), 'info',"
                " 'system', NOW())"
            ),
            {
                "id": log_id,
                "action": action,
                "detail": (
                    '{"status_code": 422}' if action.startswith("POST /api/v1/admin") else "null"
                ),
            },
        )
    await db_session.commit()

    await db_session.execute(text(module.BACKFILL_SQL))
    await db_session.commit()

    for log_id, (action, severity, category) in zip(ids, actions):
        row = (
            await db_session.execute(
                select(AuditLog)
                .where(AuditLog.id == log_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert row.severity == severity, f"backfill severity salah untuk {action!r}"
        assert row.category == category, f"backfill category salah untuk {action!r}"

    # Bersihkan baris uji agar tidak mengotori asersi endpoint lain.
    await db_session.execute(
        AuditLog.__table__.delete().where(AuditLog.id.in_(ids))
    )
    await db_session.commit()


def test_migration_revision_chained_to_current_head():
    """Migration F1-4 harus menuruni b9e4f7a2c3d1 (head saat task)."""
    module = _load_migration_module()
    assert module.down_revision == "b9e4f7a2c3d1"
    assert module.revision == "c2f5a8d1e4b7"
