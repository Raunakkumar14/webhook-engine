import json
import random
import time
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.schema import Delivery, Endpoint, Event
from app.security import build_webhook_headers

BATCH_SIZE = 10
POLL_INTERVAL_SECONDS = 2
REQUEST_TIMEOUT_SECONDS = 5.0
MAX_ATTEMPTS = 5
CIRCUIT_BREAKER_THRESHOLD = 10


def compute_next_retry(attempt_count: int) -> datetime:
    """Exponential backoff: 2^attempt * 10s + small random jitter."""
    base_delay = (2**attempt_count) * 10
    jitter = random.uniform(0, 3)
    return datetime.now(timezone.utc) + timedelta(seconds=base_delay + jitter)


def claim_pending_deliveries(db: Session) -> list[Delivery]:
    """Safely claim a batch of due deliveries using FOR UPDATE SKIP LOCKED."""
    stmt = (
        select(Delivery)
        .where(
            Delivery.status.in_(["pending", "failed"]),
            Delivery.next_retry_at <= func.now(),
        )
        .order_by(Delivery.next_retry_at.asc())
        .limit(BATCH_SIZE)
        .with_for_update(skip_locked=True)
    )

    deliveries = list(db.scalars(stmt).all())
    for d in deliveries:
        d.status = "processing"

    # Commit immediately so row locks are released before making slow HTTP calls
    db.commit()
    return deliveries


def process_delivery(db: Session, client: httpx.Client, delivery_id) -> None:
    delivery = db.get(Delivery, delivery_id)
    if not delivery:
        return

    event = db.get(Event, delivery.event_id)
    endpoint = db.get(Endpoint, delivery.endpoint_id)
    if not event or not endpoint:
        delivery.status = "dead"
        delivery.last_error = "Missing event or endpoint record"
        db.commit()
        return

    raw_body = json.dumps(
        {
            "event_id": str(event.id),
            "event_type": event.event_type,
            "payload": event.payload,
        },
        separators=(",", ":"),
    ).encode("utf-8")

    headers = build_webhook_headers(endpoint.secret_key, raw_body)

    try:
        response = client.post(
            endpoint.url,
            content=raw_body,
            headers=headers,
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        status_code = response.status_code
        delivery.last_http_status = status_code

        if 200 <= status_code < 300:
            # Success
            delivery.status = "succeeded"
            delivery.last_error = None
            endpoint.consecutive_failures = 0
            print(f"[OK] delivery={delivery.id} status={status_code}")

        elif 400 <= status_code < 500:
            # Client error (bad URL, unauthorized, etc.) — don't waste retries
            delivery.status = "dead"
            delivery.last_error = f"HTTP {status_code}: {response.text[:200]}"
            endpoint.consecutive_failures += 1
            print(f"[DEAD 4xx] delivery={delivery.id} status={status_code}")

        else:
            # 5xx server error — retry with exponential backoff
            handle_retryable_failure(
                delivery, endpoint, f"HTTP {status_code}: {response.text[:200]}"
            )

    except httpx.RequestError as exc:
        # Timeout, DNS failure, connection refused, etc.
        handle_retryable_failure(delivery, endpoint, str(exc)[:300])

    # Circuit breaker: disable endpoint after too many consecutive failures
    if endpoint.consecutive_failures >= CIRCUIT_BREAKER_THRESHOLD and endpoint.is_active:
        endpoint.is_active = False
        print(f"[CIRCUIT BREAKER] Disabled endpoint={endpoint.id} url={endpoint.url}")

    db.commit()


def handle_retryable_failure(
    delivery: Delivery, endpoint: Endpoint, error_message: str
) -> None:
    delivery.attempt_count += 1
    delivery.last_error = error_message
    endpoint.consecutive_failures += 1

    if delivery.attempt_count >= MAX_ATTEMPTS:
        delivery.status = "dead"
        print(f"[DEAD max_attempts] delivery={delivery.id} error={error_message}")
    else:
        delivery.status = "failed"
        delivery.next_retry_at = compute_next_retry(delivery.attempt_count)
        print(
            f"[RETRY] delivery={delivery.id} attempt={delivery.attempt_count} "
            f"next={delivery.next_retry_at.isoformat()} error={error_message}"
        )


def run_forever() -> None:
    print("Webhook worker started. Polling for pending deliveries...")
    with httpx.Client() as client:
        while True:
            db = SessionLocal()
            try:
                claimed = claim_pending_deliveries(db)
                claimed_ids = [d.id for d in claimed]
                for delivery_id in claimed_ids:
                    process_delivery(db, client, delivery_id)
            except Exception as exc:
                db.rollback()
                print(f"[WORKER ERROR] {exc}")
            finally:
                db.close()

            time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    run_forever()
