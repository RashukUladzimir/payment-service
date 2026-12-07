from uuid import UUID

from pydantic import BaseModel, Field

MAX_WEBHOOK_ATTEMPTS = 3
MAX_DATABASE_ATTEMPTS = 3


class EventMessage(BaseModel):
    event_id: UUID
    payment_id: UUID | None = None
    attempt: int = Field(ge=1, le=MAX_WEBHOOK_ATTEMPTS)
    database_attempt: int = Field(default=1, ge=1, le=MAX_DATABASE_ATTEMPTS)
