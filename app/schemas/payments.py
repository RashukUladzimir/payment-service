from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, JsonValue


class PaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    currency: Literal["RUB", "USD", "EUR"]
    description: str
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    webhook_url: HttpUrl


class PaymentAccepted(BaseModel):
    payment_id: UUID
    status: Literal["pending"] = "pending"
    created_at: datetime


class PaymentDetails(PaymentInput):
    payment_id: UUID
    status: Literal["pending", "succeeded", "failed"]
    created_at: datetime
    processed_at: datetime | None


class ValidationIssue(BaseModel):
    location: list[str | int]
    message: str


class PaymentError(BaseModel):
    code: str
    message: str
    details: list[ValidationIssue] = Field(default_factory=list)


class PaymentResponse(BaseModel):
    data: PaymentDetails | PaymentAccepted | None = None
    error: PaymentError | None = None


class PaymentAcceptedResponse(PaymentResponse):
    data: PaymentAccepted
    error: None = None


class PaymentDetailsResponse(PaymentResponse):
    data: PaymentDetails
    error: None = None


class PaymentErrorResponse(PaymentResponse):
    data: None = None
    error: PaymentError
