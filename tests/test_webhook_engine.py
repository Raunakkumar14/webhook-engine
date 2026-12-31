import hashlib
import hmac
import json
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.security import build_webhook_headers, generate_secret_key
from worker.runner import compute_next_retry

client = TestClient(app)


def test_generate_secret_key_format():
    key = generate_secret_key()
    assert key.startswith("whsec_")
    assert len(key) > 20


def test_hmac_signature_headers():
    secret = generate_secret_key()
    raw_body = json.dumps({"event_type": "payment.succeeded"}, separators=(",", ":")).encode()
    headers = build_webhook_headers(secret, raw_body)

    ts = headers["X-Webhook-Timestamp"]
    sig = headers["X-Webhook-Signature"]

    expected = "sha256=" + hmac.new(
        key=secret.encode("utf-8"),
        msg=f"{ts}.".encode("utf-8") + raw_body,
        digestmod=hashlib.sha256,
    ).hexdigest()

    assert hmac.compare_digest(expected, sig)


def test_exponential_backoff_increases():
    now = datetime.now(timezone.utc)
    retry_1 = (compute_next_retry(1) - now).total_seconds()
    retry_2 = (compute_next_retry(2) - now).total_seconds()
    retry_3 = (compute_next_retry(3) - now).total_seconds()

    assert 19 <= retry_1 <= 24
    assert 39 <= retry_2 <= 44
    assert 79 <= retry_3 <= 84


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_endpoint_and_event_idempotency():
    # 1. Register endpoint
    ep_res = client.post("/endpoints", json={"url": "http://127.0.0.1:9000/webhook/ok"})
    assert ep_res.status_code == 201
    assert "secret_key" in ep_res.json()

    # 2. First event ingest
    payload = {
        "event_type": "order.created",
        "idempotency_key": "pytest_idem_001",
        "payload": {"order_id": 42},
    }
    first = client.post("/events", json=payload)
    assert first.status_code == 202
    assert first.json()["duplicate"] is False

    # 3. Duplicate event ingest (same idempotency_key)
    second = client.post("/events", json=payload)
    assert second.status_code == 202
    assert second.json()["duplicate"] is True
    assert second.json()["deliveries_queued"] == 0
    assert second.json()["event_id"] == first.json()["event_id"]
