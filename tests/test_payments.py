import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.main import app
from app.models import Outbox, Payment
from app.services.outbox import OutboxPublisher
from app.services.payments import PaymentService
from app.services.processing import PaymentProcessor
from app.settings import settings

pytestmark = pytest.mark.asyncio
body = {
    "amount": "10.0",
    "currency": "RUB",
    "description": "Order 42",
    "metadata": {"order": 42},
    "webhook_url": "http://receiver:8080/ok",
}
headers = {"X-API-Key": "test-key", "Idempotency-Key": "order-42"}


@pytest_asyncio.fixture
async def sessions():
    url = os.environ.get("TEST_DATABASE_URL") or settings.postgres_dsn()
    schema = "test_" + uuid4().hex
    admin = create_async_engine(url)
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})

    def upgrade(connection):
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(upgrade)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


@pytest_asyncio.fixture
async def api(sessions):
    app.state.sessions = sessions
    app.state.api_key = b"test-key"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as client:
        yield client


async def test_payment_openapi():
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as client:
        response = await client.get("/openapi.json")
        for path in ("/docs", "/redoc"):
            assert (await client.get(path)).status_code == 200

    assert response.status_code == 200
    schema = response.json()
    paths = schema["paths"]
    cases = (
        (paths["/api/v1/payments"]["post"], "202", "PaymentAcceptedResponse", "400"),
        (paths["/api/v1/payments/{payment_id}"]["get"], "200", "PaymentDetailsResponse", "404"),
    )
    for operation, success_code, success_model, error_code in cases:
        assert operation["security"] == [{"APIKeyHeader": []}]
        expected = dict.fromkeys((error_code, "401", "422", "500"), "PaymentErrorResponse")
        expected[success_code] = success_model
        for code, model in expected.items():
            response_schema = operation["responses"][code]["content"]["application/json"]["schema"]
            assert response_schema["$ref"] == f"#/components/schemas/{model}"
    assert schema["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"


async def test_concurrent_posts(api, sessions):
    first, second = await asyncio.gather(
        api.post("/api/v1/payments", headers=headers, json=body),
        api.post("/api/v1/payments", headers=headers, json={**body, "amount": "10.00"}),
    )
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    assert first.json()["error"] is None
    assert first.json()["data"]["status"] == "pending"
    async with sessions() as db:
        for model in (Payment, Outbox):
            assert await db.scalar(select(func.count()).select_from(model)) == 1
    conflict = await api.post("/api/v1/payments", headers=headers, json={**body, "metadata": {}})
    assert conflict.status_code == 400
    assert conflict.json() == {
        "data": None,
        "error": {
            "code": "bad_request",
            "message": "Idempotency-Key was already used with a different request",
            "details": [],
        },
    }


async def test_auth_and_validation(api):
    unauthorized = await api.post("/api/v1/payments", json=body)
    assert unauthorized.status_code == 401
    assert unauthorized.json() == {
        "data": None,
        "error": {"code": "unauthorized", "message": "Invalid API key", "details": []},
    }
    assert (await api.get(f"/api/v1/payments/{uuid4()}")).status_code == 401
    missing = await api.get(f"/api/v1/payments/{uuid4()}", headers=headers)
    assert missing.status_code == 404
    assert missing.json() == {
        "data": None,
        "error": {"code": "not_found", "message": "Payment not found", "details": []},
    }
    assert (
        await api.post("/api/v1/payments", headers={"X-API-Key": "test-key"}, json=body)
    ).status_code == 422
    invalid = await api.post("/api/v1/payments", headers=headers, json={**body, "amount": "1.001"})
    assert invalid.status_code == 422
    assert invalid.json()["data"] is None
    assert invalid.json()["error"]["code"] == "validation_error"
    assert invalid.json()["error"]["details"][0]["location"] == ["body", "amount"]
    wrong_method = await api.delete("/api/v1/payments", headers=headers)
    assert wrong_method.status_code == 405
    assert "POST" in wrong_method.headers["allow"]
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"


async def test_internal_error_response(api, monkeypatch):
    async def broken_get(self, payment_id):
        raise RuntimeError("database connection details")

    monkeypatch.setattr(PaymentService, "get", broken_get)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
        response = await client.get(f"/api/v1/payments/{uuid4()}", headers=headers)
    assert response.status_code == 500
    assert response.json() == {
        "data": None,
        "error": {"code": "internal_error", "message": "Internal server error", "details": []},
    }


@pytest.mark.parametrize(
    "final_status,codes",
    [
        ("failed", [503, 503, 204]),
        ("succeeded", [503, 503, 503]),
        ("succeeded", [200]),
    ],
)
async def test_webhook_retries(api, sessions, final_status, codes):
    accepted = await api.post("/api/v1/payments", headers=headers, json=body)
    async with sessions() as db:
        event_id = await db.scalar(select(Outbox.event_id))
    gateway = AsyncMock(return_value=final_status)
    deliveries = []

    def callback(request):
        deliveries.append(request.content)
        return httpx.Response(codes[len(deliveries) - 1])

    async with httpx.AsyncClient(transport=httpx.MockTransport(callback)) as client:
        processor = PaymentProcessor(sessions, client, gateway=gateway)
        for attempt in range(1, len(codes) + 1):
            # Two deliveries of the same attempt can reach the processor concurrently.
            await asyncio.gather(
                processor.process(event_id, attempt),
                processor.process(event_id, attempt),
            )
    gateway.assert_awaited_once()
    assert len(deliveries) == len(codes)
    assert len(set(deliveries)) == 1
    async with sessions() as db:
        event = await db.get(Outbox, event_id)
        assert event.dead_letter == (codes[-1] == 503)
        assert (event.delivered_at is not None) == (codes[-1] != 503)
        assert event.attempt == len(codes)
    payment_id = accepted.json()["data"]["payment_id"]
    details = await api.get(f"/api/v1/payments/{payment_id}", headers=headers)
    assert details.status_code == 200
    assert details.json()["error"] is None
    assert details.json()["data"]["status"] == final_status
    assert details.json()["data"]["processed_at"]
    replay = await api.post("/api/v1/payments", headers=headers, json=body)
    assert replay.json() == accepted.json()


@pytest.mark.parametrize("failure", [TimeoutError(), None], ids=["timeout", "no-confirm"])
async def test_publish_failure_does_not_block_next_event(api, sessions, monkeypatch, failure):
    first = await api.post("/api/v1/payments", headers=headers, json=body)
    second = await api.post(
        "/api/v1/payments", headers={**headers, "Idempotency-Key": "order-43"}, json=body
    )
    assert first.status_code == second.status_code == 202
    first_id = UUID(first.json()["data"]["payment_id"])
    second_id = UUID(second.json()["data"]["payment_id"])
    now = datetime.now(UTC)
    async with sessions.begin() as db:
        rows = await db.scalars(select(Outbox))
        events = {event.payment_id: event for event in rows}
        events[first_id].available_at = now - timedelta(seconds=2)
        events[second_id].available_at = now - timedelta(seconds=1)

    monkeypatch.setattr(settings, "outbox_retry_interval", 60)
    broker = AsyncMock()
    broker.publish.side_effect = [failure, object()]
    publisher = OutboxPublisher(sessions, broker)
    assert await publisher.publish_next()
    assert await publisher.publish_next()
    assert not await publisher.publish_next()

    assert [call.args[0]["payment_id"] for call in broker.publish.await_args_list] == [
        str(first_id),
        str(second_id),
    ]
    async with sessions() as db:
        rows = await db.scalars(select(Outbox))
        events = {event.payment_id: event for event in rows}
        assert events[first_id].published_at is None
        assert events[first_id].available_at >= now + timedelta(seconds=60)
        assert events[second_id].published_at is not None
