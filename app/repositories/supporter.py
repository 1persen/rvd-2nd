"""
Supporter repository (F2-1) — pendukung turunan dari payments.

Identitas pendukung = (event_id, supporter_phone) pada tabel payments
(index ix_payments_event_phone_status). Tabel `supporters` hanya anotasi
(tag/notes) yang di-LEFT JOIN ke agregat. Semua query di sini dialect-safe
(postgres/asyncpg) dan tanpa JSON payload columns.
"""
from datetime import datetime
from typing import Optional, Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.payment import Payment
from app.models.supporter import Supporter
from app.models.team import Team

_LIMIT_CAP = 10000


def _supporter_filters(
    *,
    event_id: Optional[str] = None,
    team_id: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
) -> list:
    """Kondisi WHERE tingkat baris-payment yang dipakai list & count & export."""
    conditions = []
    if event_id:
        conditions.append(Payment.event_id == event_id)
    if team_id:
        conditions.append(Payment.team_id == team_id)
    if search:
        needle = f"%{search}%"
        conditions.append(
            or_(
                Payment.supporter_name.ilike(needle),
                Payment.supporter_email.ilike(needle),
                Payment.supporter_phone.ilike(needle),
            )
        )
    if tag:
        conditions.append(Supporter.tag == tag)
    return conditions


def _grouped_stmt(session: AsyncSession, conditions: Sequence):
    """Agregat per pendukung + anotasi (LEFT JOIN supporters), belum dipaginasi."""
    stmt = select(
        Payment.event_id,
        Payment.supporter_phone,
        func.max(Payment.supporter_name).label("name"),
        func.max(Payment.supporter_email).label("email"),
        func.count(Payment.id).label("payment_count"),
        func.coalesce(func.sum(Payment.amount), 0).label("total_amount"),
        func.coalesce(func.sum(Payment.votes), 0).label("total_votes"),
        func.max(Payment.created_at).label("last_payment_at"),
        Supporter.tag.label("tag"),
        Supporter.notes.label("notes"),
    ).outerjoin(
        Supporter,
        (Supporter.event_id == Payment.event_id)
        & (Supporter.phone == Payment.supporter_phone),
    )
    if conditions:
        stmt = stmt.where(*conditions)
    stmt = stmt.group_by(
        Payment.event_id,
        Payment.supporter_phone,
        Supporter.tag,
        Supporter.notes,
    ).order_by(func.max(Payment.created_at).desc())
    return stmt


async def list_supporters(
    session: AsyncSession,
    *,
    event_id: Optional[str] = None,
    team_id: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> Sequence:
    """Baris pendukung teragregasi: (event_id, phone, name, email, payment_count,
    total_amount, total_votes, last_payment_at, tag, notes), terbaru dulu."""
    conditions = _supporter_filters(
        event_id=event_id, team_id=team_id, search=search, tag=tag
    )
    stmt = _grouped_stmt(session, conditions).limit(
        min(max(limit, 1), _LIMIT_CAP)
    ).offset(max(offset, 0))
    result = await session.execute(stmt)
    return result.all()


async def count_supporters(
    session: AsyncSession,
    *,
    event_id: Optional[str] = None,
    team_id: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
) -> int:
    """Jumlah grup pendukung dengan filter yang sama (count over subquery)."""
    conditions = _supporter_filters(
        event_id=event_id, team_id=team_id, search=search, tag=tag
    )
    sub = select(Payment.event_id, Payment.supporter_phone).outerjoin(
        Supporter,
        (Supporter.event_id == Payment.event_id)
        & (Supporter.phone == Payment.supporter_phone),
    )
    if conditions:
        sub = sub.where(*conditions)
    sub = sub.group_by(Payment.event_id, Payment.supporter_phone)
    stmt = select(func.count()).select_from(sub.subquery())
    result = await session.execute(stmt)
    return int(result.scalar_one())


async def get_supporter_summary(
    session: AsyncSession, event_id: str, phone: str
) -> Optional[dict]:
    """Ringkasan satu pendukung; None bila tidak ada payment sama sekali."""
    stmt = select(
        func.max(Payment.supporter_name).label("name"),
        func.max(Payment.supporter_email).label("email"),
        func.count(Payment.id).label("payment_count"),
        func.coalesce(func.sum(Payment.amount), 0).label("total_amount"),
        func.coalesce(func.sum(Payment.votes), 0).label("total_votes"),
        func.max(Payment.created_at).label("last_payment_at"),
        func.min(Payment.created_at).label("first_payment_at"),
    ).where(Payment.event_id == event_id, Payment.supporter_phone == phone)
    row = (await session.execute(stmt)).one()
    if row.payment_count == 0:
        return None
    return dict(row._mapping)


async def get_annotation(
    session: AsyncSession, event_id: str, phone: str
) -> Optional[Supporter]:
    stmt = select(Supporter).where(
        Supporter.event_id == event_id, Supporter.phone == phone
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def get_annotation_by_id(
    session: AsyncSession, annotation_id: str
) -> Optional[Supporter]:
    return await session.get(Supporter, annotation_id)


async def upsert_annotation(
    session: AsyncSession,
    *,
    event_id: str,
    phone: str,
    tag: Optional[str] = None,
    notes: Optional[str] = None,
) -> Supporter:
    """Buat/perbarui baris anotasi; kolom None dibiarkan tidak berubah."""
    annotation = await get_annotation(session, event_id, phone)
    if annotation is None:
        annotation = Supporter(event_id=event_id, phone=phone)
        session.add(annotation)
    if tag is not None:
        annotation.tag = tag or None
    if notes is not None:
        annotation.notes = notes or None
    await session.flush()
    return annotation


async def list_supporter_payments(
    session: AsyncSession,
    *,
    event_id: str,
    phone: str,
    limit: int = 50,
) -> Sequence:
    """Semua invoice milik pendukung (pembelian + vote terkait), terbaru dulu."""
    stmt = (
        select(
            Payment.id,
            Payment.package_label,
            Payment.qty,
            Payment.amount,
            Payment.votes,
            Payment.status,
            Payment.payment_gateway,
            Payment.support_message,
            Payment.created_at,
            Payment.paid_at,
            Team.name.label("team_name"),
        )
        .join(Team, Team.id == Payment.team_id)
        .where(Payment.event_id == event_id, Payment.supporter_phone == phone)
        .order_by(Payment.created_at.desc())
        .limit(min(max(limit, 1), _LIMIT_CAP))
    )
    result = await session.execute(stmt)
    return result.all()
