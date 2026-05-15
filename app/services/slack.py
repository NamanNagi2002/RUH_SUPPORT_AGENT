"""Slack Web API client. Only the methods we actually use."""
from __future__ import annotations

from typing import Any

import httpx
import structlog

from app.core.config import get_settings

log = structlog.get_logger()

SLACK_API = "https://slack.com/api"


async def _post(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    s = get_settings()
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as cx:
        r = await cx.post(
            f"{SLACK_API}/{method}",
            headers={
                "Authorization": f"Bearer {s.SLACK_BOT_TOKEN}",
                "Content-Type": "application/json; charset=utf-8",
            },
            json=payload,
        )
        r.raise_for_status()
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Slack {method} failed: {data.get('error')!r} payload={payload}")
        return data


async def post_ticket_card(
    *,
    channel: str,
    ticket_key: str,
    ticket_url: str,
    summary: str,
    severity: str,
    component: str,
    caller_last4: str,
) -> dict[str, str]:
    """Posts the operator ticket card. Returns {channel, ts} so we can match the
    approval reply back to this thread later. ts also serves as the message_id
    for the approval-trail unique constraint (channel_id, ts)."""
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f":bell: {ticket_key} — new support ticket"},
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Severity:* `{severity}`"},
                {"type": "mrkdwn", "text": f"*Component:* `{component}`"},
                {"type": "mrkdwn", "text": f"*Caller:* `***-***-{caller_last4}`"},
                {"type": "mrkdwn", "text": f"*Linear:* <{ticket_url}|{ticket_key}>"},
            ],
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Summary*\n{summary}"},
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "Reply ✅ or `approve` *in this thread* to authorize the code fix.",
                }
            ],
        },
    ]
    data = await _post(
        "chat.postMessage",
        {
            "channel": channel,
            "text": f"{ticket_key} — new support ticket ({severity})",
            "blocks": blocks,
        },
    )
    return {"channel": data["channel"], "ts": data["ts"]}


async def post_thread_reply(*, channel: str, thread_ts: str, text: str) -> None:
    await _post(
        "chat.postMessage",
        {"channel": channel, "thread_ts": thread_ts, "text": text},
    )


async def post_alert(*, channel: str, text: str) -> None:
    """Top-level (non-threaded) failure alert."""
    await _post("chat.postMessage", {"channel": channel, "text": text})
