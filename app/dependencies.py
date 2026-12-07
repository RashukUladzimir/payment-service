import secrets
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader

from .services.payments import PaymentService

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def authenticate(
    request: Request, x_api_key: Annotated[str | None, Depends(api_key_header)]
) -> None:
    if not secrets.compare_digest((x_api_key or "").encode(), request.app.state.api_key):
        raise HTTPException(401, "Invalid API key")


async def get_payment_service(request: Request) -> AsyncIterator[PaymentService]:
    async with request.app.state.sessions() as db:
        yield PaymentService(db)
