import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Outbox, Payment
from app.schemas.events import MAX_WEBHOOK_ATTEMPTS
from app.settings import settings

log = logging.getLogger(__name__)


async def simulate_gateway() -> str:
    await asyncio.sleep(random.uniform(settings.gateway_delay_min, settings.gateway_delay_max))
    return "succeeded" if random.random() < settings.gateway_success_rate else "failed"


class PaymentProcessor:
    def __init__(
        self,
        sessions: async_sessionmaker,
        client: httpx.AsyncClient,
        gateway: Callable[[], Awaitable[str]] = simulate_gateway,
    ) -> None:
        self.sessions = sessions
        self.client = client
        self.gateway = gateway

    async def process(self, event_id: UUID, attempt: int) -> None:
        # The gateway result must survive a failed or interrupted callback.
        await self._process_payment(event_id)
        await self._deliver_webhook(event_id, attempt)

    async def _process_payment(self, event_id: UUID) -> None:
        async with self.sessions.begin() as db:
            event = await db.get(Outbox, event_id)
            if event is None:
                raise ValueError(f"Unknown event {event_id}")
            payment = await db.get(Payment, event.payment_id, with_for_update=True)
            if payment.status == "pending":
                payment.status = await self.gateway()
                payment.processed_at = datetime.now(UTC)

    async def _deliver_webhook(self, event_id: UUID, attempt: int) -> None:
        async with self.sessions.begin() as db:
            event = await db.get(Outbox, event_id, with_for_update=True)
            if event.delivered_at or event.dead_letter or event.attempt != attempt:
                return
            payment = await db.get(Payment, event.payment_id)
            payload = {
                "event_id": str(event_id),
                "payment_id": str(payment.id),
                "status": payment.status,
                "processed_at": payment.processed_at.isoformat(),
            }
            try:
                async with asyncio.timeout(settings.webhook_timeout):
                    async with self.client.stream(
                        "POST", payment.webhook_url, json=payload
                    ) as response:
                        response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                error = f"HTTP {exc.response.status_code}"
            except (httpx.RequestError, TimeoutError) as exc:
                error = type(exc).__name__
            else:
                event.delivered_at = datetime.now(UTC)
                event.last_error = None
                return

            log.warning("Webhook %s attempt %d failed: %s", event_id, attempt, error)
            event.last_error = error
            event.published_at = None
            if attempt == MAX_WEBHOOK_ATTEMPTS:
                event.dead_letter = True
            else:
                event.attempt += 1
                event.available_at = datetime.now(UTC) + timedelta(seconds=2 ** (attempt - 1))
