import hashlib
import hmac
import os

from fastapi import FastAPI, Header, HTTPException, Request

app = FastAPI(title="Dummy Webhook Receiver")

# Set this to the secret_key you got from POST /endpoints
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "")


def verify_signature(secret: str, timestamp: str, raw_body: bytes, signature: str) -> bool:
    signed_content = f"{timestamp}.".encode("utf-8") + raw_body
    expected = "sha256=" + hmac.new(
        key=secret.encode("utf-8"),
        msg=signed_content,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature)


@app.post("/webhook/ok")
async def webhook_ok(
    request: Request,
    x_webhook_timestamp: str = Header(...),
    x_webhook_signature: str = Header(...),
):
    raw_body = await request.body()
    if WEBHOOK_SECRET:
        valid = verify_signature(WEBHOOK_SECRET, x_webhook_timestamp, raw_body, x_webhook_signature)
        if not valid:
            raise HTTPException(status_code=401, detail="Invalid signature")

    print(f"[RECEIVER OK] verified={bool(WEBHOOK_SECRET)} body={raw_body.decode()}")
    return {"received": True}


@app.post("/webhook/fail")
async def webhook_fail():
    raise HTTPException(status_code=500, detail="Simulated customer server outage")


@app.post("/webhook/notfound")
async def webhook_notfound():
    raise HTTPException(status_code=404, detail="Simulated bad URL")
