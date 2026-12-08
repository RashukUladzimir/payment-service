import asyncio
import logging
from datetime import UTC, datetime, timedelta

from faststream.rabbit import RabbitBroker, RabbitExchange, RabbitQueue
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.outbox import Outbox
from app.settings import settings

log = logging.getLogger(__name__)
exchange = RabbitExchange("payments", durable=True)
dead_queue = RabbitQueue("payments.dlq", durable=True)
work_queue = RabbitQueue(
    "payments.new",
    durable=True,
    arguments={
        "x-dead-letter-exchange": exchange.name,
        "x-dead-letter-routing-key": dead_queue.name,
    },
)


class OutboxPublisher:
    def __init__(self, sessions: async_sessionmaker, broker: RabbitBroker) -> None:
        self.sessions = sessions
        self.broker = broker

    async def publish_next(self) -> bool:
        async with self.sessions.begin() as db:
            statement = (
                select(Outbox)
                .where(Outbox.published_at.is_(None), Outbox.available_at <= func.now())
                .order_by(Outbox.available_at, Outbox.event_id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            event = (await db.scalars(statement)).one_or_none()
            if event is None:
                return False
            body = {
                "event_id": str(event.event_id),
                "payment_id": str(event.payment_id),
                "attempt": event.attempt,
            }
            if event.dead_letter:
                body["error"] = event.last_error
            try:
                confirmed = await self.broker.publish(
                    body,
                    exchange=exchange,
                    routing_key=dead_queue.name if event.dead_letter else work_queue.name,
                    persist=True,
                    mandatory=True,
                    timeout=settings.broker_publish_timeout,
                    message_id=str(event.event_id),
                )
                if confirmed is None:
                    raise RuntimeError("RabbitMQ did not confirm the event")
            except Exception:
                event.available_at = datetime.now(UTC) + timedelta(
                    seconds=settings.outbox_retry_interval
                )
                log.exception(
                    "Could not publish outbox event %s, retry scheduled for %s",
                    event.event_id,
                    event.available_at,
                )
            else:
                event.published_at = datetime.now(UTC)

            return True

    async def run(self) -> None:
        while True:
            try:
                if not await self.publish_next():
                    await asyncio.sleep(settings.outbox_poll_interval)
            except Exception:
                log.exception("Outbox publication failed, retrying")
                await asyncio.sleep(settings.outbox_retry_interval)
