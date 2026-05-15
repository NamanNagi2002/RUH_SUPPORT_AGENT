"""Linear Done → outbound notify-mode callback.

Guardrails per PRD:
1. Green CI verified on the latest PR
2. Linear ticket state == Done
3. ≤ CALLBACK_MAX_ATTEMPTS total attempts
4. ≥ CALLBACK_MIN_INTERVAL_SECONDS between attempts
5. Destination number equals the original inbound caller (no rewriting)
6. Within daily callback budget (CALLBACK_DAILY_MINUTE_CAP / CALLBACK_DAILY_BUDGET_USD)"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import structlog
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.db import session_scope
from app.db import data_writer as dw
from app.db.models import (
    ResultCallRecord,
    ResultCallbackRecord,
    ResultCodeFixPr,
    ResultTicketCache,
)
from app.services import slack
from app.services.openclaw_gateway import initiate_callback
from app.utils.crypto import decrypt_phone, phone_last4

log = structlog.get_logger()


class GuardrailFail(Exception):
    """Raised internally to short-circuit when a guardrail fails. The caller
    surfaces these to Slack as paused-flow alerts."""


def _ticket_key_from_url(url: str) -> str:
    parts = url.split("/issue/")
    if len(parts) == 2:
        return parts[1].split("/", 1)[0]
    return "unknown"


def _resolve_thread_for_ticket(ticket_id: str) -> tuple[str | None, str | None]:
    from app.db.models import ResultTicketEventLog
    with session_scope() as s:
        evt = s.execute(
            select(ResultTicketEventLog).where(
                ResultTicketEventLog.source == "slack",
                ResultTicketEventLog.linear_ticket_id == ticket_id,
                ResultTicketEventLog.event_type == "ticket_card_posted",
            )
        ).scalar_one_or_none()
        if not evt:
            return None, None
        return evt.payload.get("channel"), evt.payload.get("ts")


def _check_ci_green(linear_ticket_id: str) -> None:
    """Most recent PR for this ticket must have check_status='success'."""
    with session_scope() as s:
        pr = s.execute(
            select(ResultCodeFixPr)
            .where(ResultCodeFixPr.linear_ticket_id == linear_ticket_id)
            .order_by(ResultCodeFixPr.updated_at.desc())
        ).scalars().first()
        if pr is None:
            raise GuardrailFail("no PR linked to this ticket — cannot verify CI")
        if pr.check_status != "success":
            raise GuardrailFail(f"latest PR check_status={pr.check_status!r}, not success")


def _check_attempts_and_spacing(linear_ticket_id: str) -> int:
    """Returns next attempt_number if guardrails pass; raises otherwise."""
    settings = get_settings()
    with session_scope() as s:
        prior = s.execute(
            select(ResultCallbackRecord)
            .where(ResultCallbackRecord.linear_ticket_id == linear_ticket_id)
            .order_by(ResultCallbackRecord.attempt_number.desc())
        ).scalars().all()
        if len(prior) >= settings.CALLBACK_MAX_ATTEMPTS:
            raise GuardrailFail(
                f"already attempted callback {len(prior)} times "
                f"(max {settings.CALLBACK_MAX_ATTEMPTS})"
            )
        if prior:
            since = datetime.now(tz=timezone.utc) - prior[0].created_at
            if since < timedelta(seconds=settings.CALLBACK_MIN_INTERVAL_SECONDS):
                wait_s = settings.CALLBACK_MIN_INTERVAL_SECONDS - int(since.total_seconds())
                raise GuardrailFail(
                    f"last attempt was {int(since.total_seconds())}s ago; "
                    f"min spacing {settings.CALLBACK_MIN_INTERVAL_SECONDS}s. Try again in {wait_s}s."
                )
        return len(prior) + 1


def _check_daily_budget() -> None:
    """Approximate budget check: count attempts in last 24h. Each call is
    assumed to consume up to 1 minute under the notify-mode TTS template
    (~15 spoken seconds + dial setup). Adjust per real Twilio billing later."""
    settings = get_settings()
    with session_scope() as s:
        count_24h = s.execute(
            select(func.count(ResultCallbackRecord.id)).where(
                ResultCallbackRecord.created_at
                >= datetime.now(tz=timezone.utc) - timedelta(hours=24)
            )
        ).scalar_one()
        if int(count_24h) >= settings.CALLBACK_DAILY_MINUTE_CAP:
            raise GuardrailFail(
                f"daily callback minute cap reached "
                f"({count_24h}/{settings.CALLBACK_DAILY_MINUTE_CAP}). Pausing."
            )


def _load_callback_context(
    linear_ticket_id: str,
) -> tuple[str, str, str, str, str]:
    """Returns (call_id, dest_phone, last4, ticket_key, ticket_url).
    Decrypts the original caller phone from result_call_record."""
    with session_scope() as s:
        cache = s.execute(
            select(ResultTicketCache).where(
                ResultTicketCache.linear_ticket_id == linear_ticket_id
            )
        ).scalar_one_or_none()
        if not cache:
            raise GuardrailFail("no ticket_cache row — cannot resolve original caller")
        call = s.execute(
            select(ResultCallRecord).where(ResultCallRecord.call_id == cache.call_id)
        ).scalar_one_or_none()
        if not call:
            raise GuardrailFail("no call_record row — cannot resolve original caller")
        try:
            dest = decrypt_phone(call.caller_phone_encrypted)
        except Exception as e:
            raise GuardrailFail(f"could not decrypt caller phone: {e}") from e
        if not dest:
            raise GuardrailFail("decrypted caller phone is empty")
        ticket_key = _ticket_key_from_url(cache.linear_ticket_url)
        return cache.call_id, dest, phone_last4(dest), ticket_key, cache.linear_ticket_url


async def handle_linear_done(*, payload: dict[str, Any], delivery_id: str) -> None:
    """payload is the full Linear webhook body for an Issue update event.

    Triggers a callback only when the issue transitioned to the configured
    Done state name. Skips silently for other state changes."""
    settings = get_settings()
    data = payload.get("data") or {}
    new_state = ((data.get("state") or {}).get("name") or "").strip()
    linear_ticket_id = data.get("id") or ""
    if not linear_ticket_id:
        return
    if new_state != settings.LINEAR_STATE_DONE_NAME:
        log.info("linear.done.skipped", ticket=linear_ticket_id, state=new_state)
        return

    log.info("linear.done.received", ticket=linear_ticket_id)

    # Audit-log the event up-front so we have it even if guardrails fail.
    with session_scope() as s:
        dw.insert_event_log(
            s,
            source="linear",
            external_event_id=delivery_id or f"linear_done:{linear_ticket_id}",
            event_type="ticket_done",
            payload={"state": new_state},
            linear_ticket_id=linear_ticket_id,
        )

    channel: str | None = None
    ts: str | None = None

    try:
        call_id, dest_phone, last4, ticket_key, _ticket_url = _load_callback_context(linear_ticket_id)
        channel, ts = _resolve_thread_for_ticket(linear_ticket_id)
        _check_ci_green(linear_ticket_id)
        attempt_number = _check_attempts_and_spacing(linear_ticket_id)
        _check_daily_budget()
    except GuardrailFail as gf:
        log.warning("callback.guardrail_failed", ticket=linear_ticket_id, error=str(gf))
        if channel and ts:
            try:
                await slack.post_thread_reply(
                    channel=channel,
                    thread_ts=ts,
                    text=f":no_entry: Callback blocked for *{linear_ticket_id}*: `{gf}`. No call placed.",
                )
            except Exception as e:
                log.warning("callback.guardrail_slack_failed", error=str(e))
        return

    tts = settings.CALLBACK_TTS_TEMPLATE.format(ticket_key=ticket_key)
    result = await initiate_callback(to=dest_phone, message=tts, mode="notify")

    with session_scope() as s:
        dw.insert_callback_record(
            s,
            linear_ticket_id=linear_ticket_id,
            original_call_id=call_id,
            attempt_number=attempt_number,
            status="initiated" if result.ok else "failed",
            tts_message=tts,
            openclaw_call_id=result.call_id,
        )
        dw.insert_event_log(
            s,
            source="openclaw",
            external_event_id=f"callback:{linear_ticket_id}:{attempt_number}",
            event_type="callback_initiated" if result.ok else "callback_failed",
            payload={
                "attempt": attempt_number,
                "openclaw_call_id": result.call_id,
                "error": result.error,
                "to_last4": last4,
            },
            linear_ticket_id=linear_ticket_id,
            call_id=call_id,
        )

    if channel and ts:
        if result.ok:
            msg = (
                f":telephone_receiver: Callback initiated for *{ticket_key}* "
                f"to `***-***-{last4}` (attempt {attempt_number}). "
                f"OpenClaw call id: `{result.call_id}`."
            )
        else:
            msg = (
                f":warning: Callback for *{ticket_key}* failed: `{result.error}`. "
                f"Attempt {attempt_number} recorded; will retry per guardrails."
            )
        try:
            await slack.post_thread_reply(channel=channel, thread_ts=ts, text=msg)
        except Exception as e:
            log.warning("callback.post_failed", error=str(e))

    log.info(
        "callback.completed",
        ticket=ticket_key,
        attempt=attempt_number,
        ok=result.ok,
        openclaw_call_id=result.call_id,
    )
