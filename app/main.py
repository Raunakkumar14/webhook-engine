import uuid

from fastapi import Depends, FastAPI, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    DeliveryResponse,
    EndpointCreate,
    EndpointPublicResponse,
    EndpointResponse,
    EventAcceptedResponse,
    EventCreate,
)
from app.schema import Delivery, Endpoint, Event
from app.security import generate_secret_key

app = FastAPI(title="Webhook Delivery & Retry Engine")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post(
    "/endpoints",
    response_model=EndpointResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_endpoint(body: EndpointCreate, db: Session = Depends(get_db)):
    endpoint = Endpoint(
        url=str(body.url),
        secret_key=generate_secret_key(),
    )
    db.add(endpoint)
    db.commit()
    db.refresh(endpoint)
    return endpoint

@app.get("/endpoints", response_model=list[EndpointPublicResponse])
def list_endpoints(db: Session = Depends(get_db)):
    return db.scalars(select(Endpoint).order_by(Endpoint.created_at.desc())).all()

@app.post(
    "/events",
    response_model=EventAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def ingest_event(body: EventCreate, db: Session = Depends(get_db)):
    event = Event(
        event_type=body.event_type,
        payload=body.payload,
        idempotency_key=body.idempotency_key,
    )
    db.add(event)

    try:
        # Flush writes the event inside the transaction so event.id is generated
        # and the UNIQUE constraint on idempotency_key is checked immediately.
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(Event).where(Event.idempotency_key == body.idempotency_key)
        )
        return EventAcceptedResponse(
            event_id=existing.id,
            deliveries_queued=0,
            duplicate=True,
        )

    active_endpoints = db.scalars(
        select(Endpoint).where(Endpoint.is_active.is_(True))
    ).all()

    deliveries = [
        Delivery(event_id=event.id, endpoint_id=ep.id) for ep in active_endpoints
    ]
    if deliveries:
        db.add_all(deliveries)

    db.commit()

    return EventAcceptedResponse(
        event_id=event.id,
        deliveries_queued=len(deliveries),
        duplicate=False,
    )

@app.get("/deliveries", response_model=list[DeliveryResponse])
def list_deliveries(
    status_filter: str | None = Query(default=None, alias="status"),
    event_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    stmt = select(Delivery).order_by(Delivery.updated_at.desc()).limit(limit)
    if status_filter is not None:
        stmt = stmt.where(Delivery.status == status_filter)
    if event_id is not None:
        stmt = stmt.where(Delivery.event_id == event_id)
    return db.scalars(stmt).all()
