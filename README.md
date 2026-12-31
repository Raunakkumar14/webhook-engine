# Webhook Delivery & Retry Engine

A reliable webhook delivery backend built with **FastAPI**, **PostgreSQL**, **SQLAlchemy 2.0**, and **Docker**. Event ingestion is decoupled from outbound HTTP delivery so customer downtime, timeouts, and network errors do not lose critical events.

## Features

- **Non-blocking ingestion:** `POST /events` persists the event and delivery rows atomically, then returns `202 Accepted`.
- **Idempotency:** Database constraints prevent duplicate events and duplicate event-to-endpoint deliveries.
- **Concurrent workers:** PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` allows multiple workers to claim jobs without blocking or double-sending.
- **Fast queue polling:** A partial index covers only `pending` and `failed` deliveries.
- **HMAC-SHA256 signatures:** Outbound payloads are signed with a per-endpoint secret.
- **Exponential backoff:** Retryable failures use an exponential delay with jitter.
- **Dead-letter handling:** Permanent `4xx` responses and exhausted retries move deliveries to `dead`.
- **Circuit breaker:** Endpoints are disabled after 10 consecutive failures.

## Tech Stack

- FastAPI
- PostgreSQL 16
- SQLAlchemy 2.0
- Psycopg 3
- HTTPX
- Pydantic
- Docker Compose
- Pytest

## Architecture

1. The API receives an event and stores it in PostgreSQL.
2. The API creates one delivery row for every active endpoint in the same transaction.
3. Worker processes poll due delivery rows and claim jobs with `FOR UPDATE SKIP LOCKED`.
4. Claimed rows become `processing` before an outbound HTTP request is sent.
5. Successful deliveries become `succeeded`.
6. `5xx` responses and network errors are retried with backoff.
7. `4xx` responses become `dead` immediately.
8. Deliveries that reach the attempt limit become `dead`.

Delivery states:

- `pending`
- `processing`
- `succeeded`
- `failed`
- `dead`

## Reliability and Safety

### Idempotency

The database enforces both:

- A unique `idempotency_key` on an event.
- A unique `(event_id, endpoint_id)` pair for deliveries.

Submitting the same event idempotency key twice returns the original event ID and queues no additional deliveries.

### Concurrent Workers

Workers claim batches with `FOR UPDATE SKIP LOCKED`, which prevents a worker from waiting on or processing a row already claimed by another worker.

The partial polling index is:

```sql
CREATE INDEX idx_deliveries_poll
ON deliveries (next_retry_at)
WHERE status IN ('pending', 'failed');
```

### HMAC Signatures

Each endpoint has a unique secret beginning with `whsec_`. The worker sends:

```text
X-Webhook-Timestamp: <Unix timestamp>
X-Webhook-Signature: sha256=<hex digest>
```

The signature is calculated over:

```text
<timestamp>.<raw_json_body>
```

The receiver can verify the timestamp and signature to reject tampered or replayed requests.

### Retries

| Attempt | Backoff before next attempt |
| --- | --- |
| 1 | About 20 seconds plus jitter |
| 2 | About 40 seconds plus jitter |
| 3 | About 80 seconds plus jitter |
| 4 | About 160 seconds plus jitter |
| 5 | No retry; delivery becomes `dead` |

The retry formula is `2^attempt * 10 seconds + random jitter from 0 to 3 seconds`.

## Running Locally

### Prerequisites

- Docker Desktop
- Python 3.11+

### 1. Start PostgreSQL

```powershell
docker compose up -d postgres
```

PostgreSQL is available on port `5433`:

```text
postgresql+psycopg://webhook_user:webhook_password@localhost:5433/webhook_db
```

### 2. Create a Virtual Environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 3. Create the Database Tables

```powershell
python -c "from app.db import engine; from app.schema import Base; Base.metadata.create_all(bind=engine)"
```

`DATABASE_URL` can override the default local connection string:

```powershell
$env:DATABASE_URL = "postgresql+psycopg://webhook_user:webhook_password@localhost:5433/webhook_db"
```

### 4. Start the API

```powershell
python -m uvicorn app.main:app --reload
```

API documentation:

- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

### 5. Start the Worker

Open a second terminal, activate the virtual environment, and run:

```powershell
python -m worker.runner
```

### 6. Start the Dummy Receiver

Open a third terminal, activate the virtual environment, and run:

```powershell
python -m uvicorn tests.dummy_receiver:app --port 9000
```

The dummy receiver exposes:

- `POST /webhook/ok`
- `POST /webhook/fail`
- `POST /webhook/notfound`

## Quick Test

Create an endpoint:

```powershell
$endpoint = Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8000/endpoints" `
  -ContentType "application/json" `
  -Body '{"url":"http://127.0.0.1:9000/webhook/ok"}'

$endpoint
```

Save the returned `secret_key` if you want to verify signatures in the dummy receiver:

```powershell
$env:WEBHOOK_SECRET = $endpoint.secret_key
```

The receiver terminal must be restarted after setting `WEBHOOK_SECRET`.

Ingest an event:

```powershell
$body = @{
  event_type = "order.created"
  idempotency_key = "order-42"
  payload = @{
    order_id = 42
  }
} | ConvertTo-Json -Depth 5

Invoke-RestMethod `
  -Method Post `
  -Uri "http://127.0.0.1:8000/events" `
  -ContentType "application/json" `
  -Body $body
```

Submitting the event again with the same `idempotency_key` is reported as a duplicate and does not create new deliveries.

## API Overview

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `POST` | `/endpoints` | Register an endpoint |
| `GET` | `/endpoints` | List endpoints; secret keys are not exposed |
| `POST` | `/events` | Atomically ingest an event and queue deliveries |
| `GET` | `/deliveries` | Inspect deliveries |

### Filter Deliveries

```text
GET /deliveries?status=failed
GET /deliveries?status=dead
GET /deliveries?event_id=<UUID>
GET /deliveries?limit=50
```

Supported delivery statuses:

```text
pending, processing, succeeded, failed, dead
```

## Test Suite

Run the tests from the project root:

```powershell
pytest -q
```

The suite covers:

- Secret key format
- HMAC signature generation
- Exponential backoff
- API health
- Endpoint and event idempotency

## Project Structure

```text
app/
  db.py          PostgreSQL engine and SQLAlchemy session
  main.py        FastAPI routes
  models.py      Pydantic request and response models
  schema.py      SQLAlchemy database models
  security.py    Signing secret and HMAC helpers
worker/
  runner.py      Queue polling and webhook delivery worker
tests/
  dummy_receiver.py  Local success and failure endpoints
  test_webhook_engine.py
docker-compose.yml
requirements.txt
```

## Docker Services

Stop the PostgreSQL container:

```powershell
docker compose down
```

Stop PostgreSQL and remove its persisted data volume:

```powershell
docker compose down -v
```
