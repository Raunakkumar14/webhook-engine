import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, HttpUrl


# --- Endpoints ---
class EndpointCreate(BaseModel):
    url: HttpUrl


class EndpointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    secret_key: str
    is_active: bool
    consecutive_failures: int
    created_at: datetime


class EndpointPublicResponse(BaseModel):
    """Used when listing endpoints (never leaks secret_key after creation)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    url: str
    is_active: bool
    consecutive_failures: int
    created_at: datetime


# --- Events ---
class EventCreate(BaseModel):
    event_type: str
    payload: dict[str, Any]
    idempotency_key: str | None = None


class EventAcceptedResponse(BaseModel):
    event_id: uuid.UUID
    deliveries_queued: int
    duplicate: bool = False


# --- Deliveries ---
class DeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID
    endpoint_id: uuid.UUID
    status: str
    attempt_count: int
    next_retry_at: datetime
    last_http_status: int | None
    last_error: str | None
    updated_at: datetime
