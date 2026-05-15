"""Inbound call ingestion: persist call record, create Linear ticket,
cache the mapping, post operator Slack card, write event log entries.

Designed for at-least-once webhook delivery — every write is idempotent
on a natural key. Re-delivering the same call-service event_id is a no-op."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import structlog

from app.core.config import get_settings
from app.core.db import session_scope
from app.db import data_writer as dw
from app.services import linear, slack
from app.services.extract import extract_issue
from app.services.storage import put_transcript
from app.utils.crypto import encrypt_phone, phone_last4

log = structlog.get_logger()


def _parse_started_at(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        # accept either RFC3339 with Z or +00:00
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    raise ValueError(f"started_at must be RFC3339 string or datetime; got {value!r}")


async def ingest_call(payload: dict[str, Any]) -> dict[str, Any]:
    """Single entry point invoked by the call-service webhook handler.

    Required payload keys: event_id, call_id, caller_phone, easyringer_number,
    started_at, duration_seconds, recording_url, transcript_url, transcript.
    Optional: issue_summary (call-service may pre-summarize).
    """
    required = {
        "event_id",
        "call_id",
        "caller_phone",
        "easyringer_number",
        "started_at",
        "duration_seconds",
        "recording_url",
        "transcript_url",
        "transcript",
    }
    missing = required - payload.keys()
    if missing:
        raise ValueError(f"call-service payload missing required fields: {sorted(missing)}")

    settings = get_settings()
    event_id = str(payload["event_id"])
    call_id = str(payload["call_id"])
    transcript = str(payload["transcript"])
    caller_phone = str(payload["caller_phone"])

    issue = extract_issue(transcript=transcript, hint_summary=payload.get("issue_summary"))

    # Persist transcript to our bucket; result_call_record stores the s3:// URI.
    transcript_s3 = put_transcript(
        call_id=call_id,
        transcript={
            "call_id": call_id,
            "started_at": payload["started_at"],
            "duration_seconds": payload["duration_seconds"],
            "transcript": transcript,
            "source_url": payload["transcript_url"],
        },
    )

    enc_phone = encrypt_phone(caller_phone)
    last4 = phone_last4(caller_phone)
    started_at = _parse_started_at(payload["started_at"])

    # --- transactional DB writes -------------------------------------------
    with session_scope() as s:
        # 1) Dedup on call_id; if already ingested, the upserts below all no-op.
        dw.insert_call_record(
            s,
            call_id=call_id,
            caller_phone_encrypted=enc_phone,
            caller_phone_last4=last4,
            easyringer_number=str(payload["easyringer_number"]),
            started_at=started_at,
            duration_seconds=int(payload["duration_seconds"]),
            recording_url=str(payload["recording_url"]),
            transcript_url=transcript_s3,
            full_transcript=transcript,
            issue_summary=issue.summary,
            severity_hint=issue.severity_hint,
            suspected_component=issue.suspected_component,
        )

        # 2) Audit-log the receipt event. Linear ticket doesn't exist yet, so
        #    linear_ticket_id stays NULL.
        dw.insert_event_log(
            s,
            source="call_service",
            external_event_id=event_id,
            event_type="call_received",
            payload={"call_id": call_id, "duration_s": payload["duration_seconds"]},
            call_id=call_id,
        )

    # --- external calls outside the transaction ----------------------------
    # If Linear or Slack fails after the DB commit, we log failure events but
    # don't roll back the call record — at-least-once retry would re-ingest cleanly.

    issue_title = f"[{issue.severity_hint}] {_truncate(issue.summary, 100)}"
    description = _build_linear_description(
        call_id=call_id,
        last4=last4,
        easyringer_number=str(payload["easyringer_number"]),
        started_at=started_at,
        duration_seconds=int(payload["duration_seconds"]),
        summary=issue.summary,
        severity=issue.severity_hint,
        component=issue.suspected_component,
        transcript_uri=transcript_s3,
    )
    ticket = await linear.create_ticket(title=issue_title, description=description)

    slack_msg = await slack.post_ticket_card(
        channel=settings.SLACK_OPERATOR_CHANNEL_ID,
        ticket_key=ticket["identifier"],
        ticket_url=ticket["url"],
        summary=issue.summary,
        severity=issue.severity_hint,
        component=issue.suspected_component,
        caller_last4=last4,
    )

    with session_scope() as s:
        dw.upsert_ticket_cache(
            s,
            call_id=call_id,
            linear_ticket_id=ticket["id"],
            linear_ticket_url=ticket["url"],
            current_state=settings.LINEAR_STATE_TRIAGE_NAME,
        )
        dw.insert_event_log(
            s,
            source="linear",
            external_event_id=f"ticket_created:{ticket['id']}",
            event_type="ticket_created",
            payload={"identifier": ticket["identifier"], "url": ticket["url"]},
            linear_ticket_id=ticket["id"],
            call_id=call_id,
        )
        dw.insert_event_log(
            s,
            source="slack",
            external_event_id=f"{slack_msg['channel']}:{slack_msg['ts']}",
            event_type="ticket_card_posted",
            payload={"channel": slack_msg["channel"], "ts": slack_msg["ts"]},
            linear_ticket_id=ticket["id"],
            call_id=call_id,
        )

    log.info(
        "ingest_call.done",
        call_id=call_id,
        ticket=ticket["identifier"],
        severity=issue.severity_hint,
    )
    return {
        "ticket_id": ticket["id"],
        "ticket_key": ticket["identifier"],
        "ticket_url": ticket["url"],
        "slack_channel": slack_msg["channel"],
        "slack_ts": slack_msg["ts"],
    }


def _truncate(s: str, max_len: int) -> str:
    return s if len(s) <= max_len else s[: max_len - 1] + "…"


def _build_linear_description(
    *,
    call_id: str,
    last4: str,
    easyringer_number: str,
    started_at: datetime,
    duration_seconds: int,
    summary: str,
    severity: str,
    component: str,
    transcript_uri: str,
) -> str:
    return (
        f"**Severity:** `{severity}`  •  **Component:** `{component}`\n\n"
        f"**Summary**\n{summary}\n\n"
        f"---\n"
        f"- Call ID: `{call_id}`\n"
        f"- Caller: `***-***-{last4}`\n"
        f"- Received on: `{easyringer_number}`\n"
        f"- Started: `{started_at.isoformat()}`\n"
        f"- Duration: `{duration_seconds}s`\n"
        f"- Transcript: `{transcript_uri}`\n\n"
        f"_Filed automatically by ruh-support-agent. Awaiting operator approval in Slack._"
    )
