from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from faststream.exceptions import NackMessage
from sqlalchemy.exc import IntegrityError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from app import worker
from app.schemas.events import EventMessage
from app.worker import route_database_error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error,attempt,queue,next_attempt,delay",
    [
        (IntegrityError(None, None, Exception()), 1, "payments.dlq", 1, None),
        (SQLAlchemyTimeoutError(), 1, "payments.new", 2, 1),
        (SQLAlchemyTimeoutError(), 2, "payments.new", 3, 2),
        (SQLAlchemyTimeoutError(), 3, "payments.dlq", 3, None),
    ],
)
async def test_database_error_routing(monkeypatch, error, attempt, queue, next_attempt, delay):
    monkeypatch.setattr(worker, "asyncio", AsyncMock())
    broker = AsyncMock()
    message = EventMessage(
        event_id=uuid4(), payment_id=uuid4(), attempt=2, database_attempt=attempt
    )

    await route_database_error(broker, message, error)

    if delay is None:
        worker.asyncio.sleep.assert_not_awaited()
    else:
        worker.asyncio.sleep.assert_awaited_once_with(delay)
    broker.publish.assert_awaited_once()
    args, kwargs = broker.publish.await_args
    expected_body = {
        "event_id": str(message.event_id),
        "payment_id": str(message.payment_id),
        "attempt": 2,
        "database_attempt": next_attempt,
    }
    if queue == "payments.dlq":
        expected_body["error"] = "database_error"
    assert args == (expected_body,)
    assert kwargs["routing_key"] == queue
    assert kwargs["persist"] and kwargs["mandatory"]


@pytest.mark.asyncio
async def test_database_error_publication_requires_confirmation(monkeypatch):
    monkeypatch.setattr(worker, "asyncio", AsyncMock())
    broker = AsyncMock()
    broker.publish.return_value = None
    message = EventMessage(event_id=uuid4(), attempt=1)

    with pytest.raises(NackMessage) as raised:
        await route_database_error(broker, message, IntegrityError(None, None, Exception()))

    assert raised.value.extra_options["requeue"] is True
