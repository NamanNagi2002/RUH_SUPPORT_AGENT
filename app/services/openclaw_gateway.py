"""OpenClaw gateway websocket RPC client.

Used by the callback skill to invoke `voicecall.initiate` — the OpenClaw
`@openclaw/voice-call` plugin handles the actual Twilio outbound call.

Skips cleanly when OPENCLAW_GATEWAY_URL is the local placeholder so we can
stub-test the callback flow without a real gateway running."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import structlog
import websockets

from app.core.config import get_settings

log = structlog.get_logger()

_PLACEHOLDER_URLS = {"ws://placeholder:19000", "ws://localhost:19000", "ws://127.0.0.1:19000"}


def _gateway_configured() -> bool:
    s = get_settings()
    return (
        s.OPENCLAW_GATEWAY_URL not in _PLACEHOLDER_URLS
        and s.OPENCLAW_GATEWAY_TOKEN not in {"", "placeholder"}
    )


@dataclass(frozen=True)
class VoiceCallResult:
    ok: bool
    call_id: str | None
    error: str | None


async def initiate_callback(
    *,
    to: str,
    message: str,
    mode: str = "notify",
    timeout_seconds: int = 30,
) -> VoiceCallResult:
    """Calls `voicecall.initiate` on the OpenClaw gateway.

    Returns a VoiceCallResult; never raises. Failures are surfaced as ok=False
    with an error message. When the gateway URL/token are placeholders, returns
    a synthesized stub success result for dev testing."""
    settings = get_settings()

    if not _gateway_configured():
        stub_id = f"stub-call-{uuid.uuid4().hex[:8]}"
        log.info("openclaw.gateway.stub", reason="placeholder url/token", stub_call_id=stub_id, to=to)
        return VoiceCallResult(ok=True, call_id=stub_id, error=None)

    request_id = uuid.uuid4().hex
    rpc = {
        "id": request_id,
        "method": "voicecall.initiate",
        "params": {"to": to, "message": message, "mode": mode},
    }
    url = settings.OPENCLAW_GATEWAY_URL
    headers = {"Authorization": f"Bearer {settings.OPENCLAW_GATEWAY_TOKEN}"}

    try:
        async with websockets.connect(
            url,
            additional_headers=headers,
            open_timeout=10,
            close_timeout=5,
            max_size=2**20,
        ) as ws:
            await ws.send(json.dumps(rpc))
            # Drain messages until our request_id replies or timeout.
            import asyncio
            try:
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=timeout_seconds)
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("id") != request_id:
                        continue  # event for another caller; skip
                    if "error" in msg:
                        return VoiceCallResult(
                            ok=False, call_id=None, error=str(msg["error"])
                        )
                    result = msg.get("result") or {}
                    return VoiceCallResult(
                        ok=True,
                        call_id=str(result.get("call_id") or result.get("id") or ""),
                        error=None,
                    )
            except asyncio.TimeoutError:
                return VoiceCallResult(
                    ok=False,
                    call_id=None,
                    error=f"voicecall.initiate timed out after {timeout_seconds}s",
                )
    except (OSError, websockets.exceptions.WebSocketException) as e:
        return VoiceCallResult(ok=False, call_id=None, error=f"gateway connect failed: {e}")
