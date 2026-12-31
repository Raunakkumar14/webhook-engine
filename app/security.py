import hashlib
import hmac
import secrets
import time


def generate_secret_key() -> str:
    """Generate a cryptographically secure webhook signing secret."""
    return f"whsec_{secrets.token_hex(24)}"


def sign_payload(secret_key: str, timestamp: int, raw_body: bytes) -> str:
    """Compute HMAC-SHA256 signature over '<timestamp>.<raw_body>'."""
    signed_content = f"{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(
        key=secret_key.encode("utf-8"),
        msg=signed_content,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return f"sha256={digest}"


def build_webhook_headers(secret_key: str, raw_body: bytes) -> dict[str, str]:
    """Build standard webhook headers including timestamp and HMAC signature."""
    timestamp = int(time.time())
    signature = sign_payload(secret_key, timestamp, raw_body)
    return {
        "Content-Type": "application/json",
        "X-Webhook-Timestamp": str(timestamp),
        "X-Webhook-Signature": signature,
    }
