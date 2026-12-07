import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Outbox, Payment
from app.schemas.payments import PaymentAccepted, PaymentDetails, PaymentInput


class IdempotencyConflict(Exception):
    pass


class PaymentNotFound(Exception):
    pass


class PaymentService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, body: PaymentInput, idempotency_key: str) -> PaymentAccepted:
        values = body.model_dump(mode="json")
        values["amount"] = format(body.amount, ".2f")
        data = json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False)
        fingerprint = hashlib.sha256(data.encode()).hexdigest()

        async with self.db.begin():
            statement = (
                insert(Payment)
                .values(
                    idempotency_key=idempotency_key,
                    request_hash=fingerprint,
                    amount=body.amount,
                    currency=body.currency,
                    description=body.description,
                    extra_data=body.metadata,
                    webhook_url=str(body.webhook_url),
                )
                .on_conflict_do_nothing(index_elements=[Payment.idempotency_key])
                .returning(Payment)
            )
            payment = (await self.db.scalars(statement)).one_or_none()
            if payment is None:
                existing = select(Payment).where(Payment.idempotency_key == idempotency_key)
                payment = (await self.db.scalars(existing)).one()
                if payment.request_hash != fingerprint:
                    raise IdempotencyConflict(
                        "Idempotency-Key was already used with a different request"
                    )
            else:
                self.db.add(Outbox(payment_id=payment.id))

            return PaymentAccepted(payment_id=payment.id, created_at=payment.created_at)

    async def get(self, payment_id: UUID) -> PaymentDetails:
        payment = await self.db.get(Payment, payment_id)
        if payment is None:
            raise PaymentNotFound("Payment not found")

        return PaymentDetails(
            payment_id=payment.id,
            amount=payment.amount,
            currency=payment.currency,
            description=payment.description,
            metadata=payment.extra_data,
            webhook_url=payment.webhook_url,
            status=payment.status,
            created_at=payment.created_at,
            processed_at=payment.processed_at,
        )
