"""Smoke test for the /webhooks/call-service handler.

Reads CALL_SERVICE_WEBHOOK_SECRET from .env (via dotenv) and posts a signed
synthetic call event to the running service. Prints request/response so any
signature or payload mismatch is obvious.

Usage: poetry run python scripts/smoke_call.py
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timezone

import httpx
from dotenv import load_dotenv

load_dotenv()

SECRET = os.environ.get("CALL_SERVICE_WEBHOOK_SECRET")
if not SECRET:
    sys.exit("CALL_SERVICE_WEBHOOK_SECRET not set; source .env first")

URL = os.environ.get("AGENT_PUBLIC_URL", "http://localhost:8000").rstrip("/")

payload = {
    "event_id": f"smoke-{datetime.now(tz=timezone.utc).strftime('%Y%m%d-%H%M%S')}",
    "call_id": f"smoke-call-{datetime.now(tz=timezone.utc).strftime('%Y%m%d-%H%M%S')}",
    "caller_phone": "+917668477041",
    "easyringer_number": "+12086184949",
    "started_at": datetime.now(tz=timezone.utc).isoformat(),
    "duration_seconds": 42,
    "recording_url": "https://example.com/r.mp3",
    "transcript_url": "https://example.com/t.txt",
    "transcript": (
        "Hi, the audio is crackling on every call and I cannot hear the agent. "
        "This is broken, please look into it urgently."
    ),
}

body = json.dumps(payload).encode("utf-8")
sig = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()

print(f"client: secret_prefix={SECRET[:8]!r} body_len={len(body)} sig={sig}")
print(f"POST {URL}/webhooks/call-service")

r = httpx.post(
    f"{URL}/webhooks/call-service",
    content=body,
    headers={
        "Content-Type": "application/json",
        "X-Ruh-Signature": sig,
    },
    timeout=30,
)
print(f"status: {r.status_code}")
try:
    print(json.dumps(r.json(), indent=2))
except Exception:
    print(r.text)
