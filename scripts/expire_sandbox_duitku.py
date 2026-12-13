"""Skrip pembersihan invoice sandbox Duitku saat migrasi ke produksi.

Menandai semua invoice Duitku PENDING bertipe sandbox (atau ber-paymentUrl
sandbox.duitku.com) sebagai EXPIRED dan menghapus `idempotency_key`-nya agar
user tidak mendapati replay invoice sandbox yang sudah tidak aktif.

Penggunaan:
    python scripts/expire_sandbox_duitku.py            # dry-run
    python scripts/expire_sandbox_duitku.py --apply    # mengeksekusi perubahan
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import async_session  # noqa: E402
from app.enums.payment_gateway import PaymentGateway  # noqa: E402
from app.enums.payment_status import PaymentStatus  # noqa: E402
from app.models.payment import Payment  # noqa: E402
from app.services import duitku_service  # noqa: E402


def is_sandbox_payment(payment: Payment) -> bool:
    payload = payment.duitku_payload or {}
    env = payload.get("_environment")
    if env == "sandbox":
        return True
    payment_url = payload.get("paymentUrl")
    if payment_url and duitku_service.is_sandbox_payment_url(payment_url):
        return True
    # Jika tidak ada _environment dan paymentUrl, tetapi gateway DUITKU dan status PENDING
    # sementara kita berjalan sebelum migrasi prod — secara default adalah sandbox.
    if env is None and not payment_url:
        return True
    return False


async def select_sandbox_pendings() -> list[Payment]:
    stmt = (
        select(Payment)
        .where(Payment.payment_gateway == PaymentGateway.DUITKU)
        .where(Payment.status == PaymentStatus.PENDING)
        .order_by(Payment.created_at.asc())
    )
    async with async_session() as session:
        rows = (await session.execute(stmt)).scalars().all()
        return [p for p in rows if is_sandbox_payment(p)]


async def expire_sandbox_payments(apply: bool) -> int:
    print(f"database    : {'sqlite' if settings.is_sqlite else 'postgresql'}")
    print(f"environment : {settings.DUITKU_ENVIRONMENT}")
    print(f"mode        : {'APPLY' if apply else 'DRY-RUN (tidak menulis)'}")

    async with async_session() as session:
        stmt = (
            select(Payment)
            .where(Payment.payment_gateway == PaymentGateway.DUITKU)
            .where(Payment.status == PaymentStatus.PENDING)
            .order_by(Payment.created_at.asc())
            .with_for_update()
        )
        rows = (await session.execute(stmt)).scalars().all()
        candidates = [p for p in rows if is_sandbox_payment(p)]

        print(f"\nKandidat sandbox PENDING ditemukan: {len(candidates)}")
        if not candidates:
            print("Tidak ada invoice sandbox PENDING yang perlu dibersihkan.")
            return 0

        for p in candidates:
            print(
                f"  [{'APPLY' if apply else 'DRY-RUN'}] id={p.id} "
                f"order_id={p.duitku_merchant_order_id} "
                f"phone={p.supporter_phone} key={p.idempotency_key}"
            )
            if apply:
                p.status = PaymentStatus.EXPIRED
                p.idempotency_key = None

        if apply:
            await session.commit()
            print(f"\nBerhasil meng-expire {len(candidates)} invoice sandbox PENDING.")
        else:
            print("\nDry-run selesai: tidak ada baris yang diubah. Jalankan dengan --apply untuk mengeksekusi.")

    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Bersihkan (expire) invoice Duitku PENDING sandbox sebelum migrasi ke produksi."
    )
    parser.add_argument("--apply", action="store_true", help="tulis perubahan ke DB (default: dry-run)")
    args = parser.parse_args()
    exit_code = asyncio.run(expire_sandbox_payments(args.apply))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
