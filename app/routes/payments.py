from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException

from app.dependencies import authenticate, get_payment_service
from app.schemas.payments import (
    PaymentAcceptedResponse,
    PaymentDetailsResponse,
    PaymentErrorResponse,
    PaymentInput,
)
from app.services.payments import IdempotencyConflict, PaymentNotFound, PaymentService

Service = Annotated[PaymentService, Depends(get_payment_service)]
router = APIRouter(
    prefix="/api/v1/payments",
    dependencies=[Depends(authenticate)],
    tags=["payments"],
    responses={
        401: {"model": PaymentErrorResponse, "description": "Missing or invalid API key"},
        422: {"model": PaymentErrorResponse, "description": "Request validation failed"},
        500: {"model": PaymentErrorResponse, "description": "Internal server error"},
    },
)


@router.post(
    "",
    status_code=202,
    response_model=PaymentAcceptedResponse,
    responses={
        400: {"model": PaymentErrorResponse, "description": "Idempotency key conflict"},
    },
)
async def create_payment(
    body: PaymentInput,
    service: Service,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=255, pattern=r"\S")],
) -> PaymentAcceptedResponse:
    try:
        return PaymentAcceptedResponse(data=await service.create(body, idempotency_key))
    except IdempotencyConflict as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get(
    "/{payment_id}",
    response_model=PaymentDetailsResponse,
    responses={404: {"model": PaymentErrorResponse, "description": "Payment not found"}},
)
async def get_payment(payment_id: UUID, service: Service) -> PaymentDetailsResponse:
    try:
        return PaymentDetailsResponse(data=await service.get(payment_id))
    except PaymentNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
