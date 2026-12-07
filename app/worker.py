import asyncio
import logging
from contextlib import AsyncExitStack, suppress

import httpx
from faststream import AckPolicy, FastStream
from faststream.exceptions import NackMessage
from faststream.rabbit import Channel, RabbitBroker
from sqlalchemy.exc import (
    DBAPIError,
    DisconnectionError,
    OperationalError,
    SQLAlchemyError,
)
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app.db import open_database
from app.schemas.events import MAX_DATABASE_ATTEMPTS, EventMessage
from app.services.outbox import OutboxPublisher, dead_queue, exchange, work_queue
from app.services.processing import PaymentProcessor
from app.settings import settings

log = logging.getLogger(__name__)


def is_transient_database_error(exc: SQLAlchemyError | OSError) -> bool:
    if isinstance(exc, (DisconnectionError, SQLAlchemyTimeoutError, OSError)):
        return True
    if isinstance(exc, DBAPIError):
        if exc.connection_invalidated:
            return True
        sqlstate = getattr(exc.orig, "sqlstate", None)
        if sqlstate:
            return sqlstate.startswith(("08", "40")) or sqlstate in {
                "53300",  # too_many_connections
                "55P03",  # lock_not_available
                "57P01",  # admin_shutdown
                "57P02",  # crash_shutdown
                "57P03",  # cannot_connect_now
            }
    return isinstance(exc, OperationalError)


async def route_database_error(
    broker: RabbitBroker, message: EventMessage, exc: SQLAlchemyError | OSError
) -> None:
    retry = is_transient_database_error(exc) and message.database_attempt < MAX_DATABASE_ATTEMPTS
    body = message.model_dump(mode="json", exclude_none=True)
    if retry:
        body["database_attempt"] = message.database_attempt + 1
        target = work_queue.name
        await asyncio.sleep(2 ** (message.database_attempt - 1))
    else:
        body["error"] = "database_error"
        target = dead_queue.name

    log.warning(
        "Database error %s for event %s on attempt %d, routing to %s",
        type(exc).__name__,
        message.event_id,
        message.database_attempt,
        target,
    )
    try:
        confirmed = await broker.publish(
            body,
            exchange=exchange,
            routing_key=target,
            persist=True,
            mandatory=True,
            timeout=settings.broker_publish_timeout,
            message_id=str(message.event_id),
        )
        if confirmed is None:
            raise RuntimeError("RabbitMQ did not confirm the database failure event")
    except Exception as publish_error:
        log.exception("Could not publish database error outcome for %s", message.event_id)
        await asyncio.sleep(1)
        raise NackMessage(requeue=True) from publish_error


async def stop_task(task: asyncio.Task[None]) -> None:
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def main():
    engine, sessions = open_database()
    broker = RabbitBroker(
        settings.rabbitmq_dsn(),
        default_channel=Channel(prefetch_count=1, publisher_confirms=True, on_return_raises=True),
    )
    app = FastStream(broker)
    publisher = OutboxPublisher(sessions, broker)
    try:
        async with (
            httpx.AsyncClient(
                timeout=settings.webhook_timeout, trust_env=False, follow_redirects=False
            ) as client,
            AsyncExitStack() as publisher_lifecycle,
        ):
            processor = PaymentProcessor(sessions, client)

            @broker.subscriber(
                work_queue, exchange, ack_policy=AckPolicy.REJECT_ON_ERROR, no_reply=True
            )
            async def consume(message: EventMessage):
                try:
                    await processor.process(message.event_id, message.attempt)
                except (SQLAlchemyError, OSError) as exc:
                    await route_database_error(broker, message, exc)

            @app.after_startup
            async def start_publisher():
                queue = await broker.declare_queue(dead_queue)
                await queue.bind(
                    await broker.declare_exchange(exchange), routing_key=dead_queue.name
                )
                task = asyncio.create_task(publisher.run(), name="outbox-publisher")
                publisher_lifecycle.push_async_callback(stop_task, task)

            @app.on_shutdown
            async def stop_publisher():
                await publisher_lifecycle.aclose()

            await app.run()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
