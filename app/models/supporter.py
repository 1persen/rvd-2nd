"""
Supporter annotation model (F2-1).

Pendukung TIDAK punya tabel identitas sendiri: identitas supporter turunan
dari payments (event_id + supporter_phone — lihat ix_payments_event_phone_status).
Tabel ini hanya menyimpan anotasi admin per (event_id, phone): tag VIP/blocked
dan catatan. Tanpa baris di sini = pendukung tanpa anotasi (list tetap tampil).
"""
from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import TimestampMixin, UUIDMixin
from app.utils import new_id

# Tag anotasi yang valid (divalidasi juga di router).
SUPPORTER_TAGS = ("vip", "blocked")


class Supporter(TimestampMixin, UUIDMixin, Base):
    __tablename__ = "supporters"

    id: Mapped[str] = mapped_column(
        String(40), primary_key=True, default=lambda: new_id("sup")
    )
    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    tag: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("event_id", "phone", name="uq_supporters_event_phone"),
    )
