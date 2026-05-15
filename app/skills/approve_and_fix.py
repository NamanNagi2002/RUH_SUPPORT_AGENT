"""Slack thread approval → Linear In Progress → ruh-code-agent → outcome reply.

Runs as a FastAPI BackgroundTask so the /slack/events handler can ack 200 within
3 seconds (Slack's retry threshold). The whole flow can take many minutes —
must never block the HTTP response."""
from __future__ import annotations

from typing import Any

import structlog
from sqlalchemy import select

from app.core.config import LinearStateIds, get_settings
from app.core.db import session_scope
from app.db import data_writer as dw
from app.db.models import ResultTicketCache, ResultTicketEventLog
from app.services import linear, slack
from app.services.code_fix import Outcome, invoke_ruh_code_agent

log = structlog.get_logger()


def _is_approval(text: str) -> bool:
    """The PRD's exact contract: ✅ or `approve` (case-insensitive)."""
    stripped = (text or "").strip()
    if stripped == "✅":
        return True
    if stripped.lower() == "approve":
        return True
    return False


def _lookup_ticket_from_thread(
    *, channel: str, thread_ts: str
) -> tuple[str, str, str] | None:
    """Resolve a Slack thread back to the Linear ticket whose card opened it.

    Returns (linear_ticket_id, linear_ticket_url, ticket_key) or None if the
    thread wasn't opened by one of our ticket cards.

    Match path: result_ticket_event_log row written by ingest_call with
    source='slack', external_event_id='<channel>:<ts>' carries the ticket ID."""
    external_id = f"{channel}:{thread_ts}"
    with session_scope() as s:
        row = s.execute(
            select(ResultTicketEventLog).where(
                ResultTicketEventLog.source == "slack",
                ResultTicketEventLog.external_event_id == external_id,
            )
        ).scalar_one_or_none()
        if not row or not row.linear_ticket_id:
            return None
        ticket_id = row.linear_ticket_id

        cache = s.execute(
            select(ResultTicketCache).where(
                ResultTicketCache.linear_ticket_id == ticket_id
            )
        ).scalar_one_or_none()
        if not cache:
            return None
        url = cache.linear_ticket_url
        # Extract ticket key like "TEC-8" from
        # https://linear.app/<workspace>/issue/TEC-8/<slug>
        ticket_key = "unknown"
        parts = url.split("/issue/")
        if len(parts) == 2:
            ticket_key = parts[1].split("/", 1)[0]
        return ticket_id, url, ticket_key


async def handle_thread_message(event: dict[str, Any], outer_event_id: str) -> None:
    """Entry point invoked from /slack/events as a background task.

    Idempotency: we record this Slack event in result_ticket_event_log keyed
    on (source='slack', external_event_id=outer_event_id) BEFORE doing any
    work; if Slack redelivers, the unique-constraint conflict short-circuits us."""
    settings = get_settings()
    channel = event.get("channel") or ""
    thread_ts = event.get("thread_ts") or ""
    user = event.get("user") or ""
    text = event.get("text") or ""
    msg_ts = event.get("ts") or ""

    if not thread_ts:
        return  # not a thread reply
    if event.get("bot_id") or event.get("subtype") == "bot_message":
        return  # ignore the bot's own posts

    if not _is_approval(text):
        log.info(
            "approval.ignored",
            reason="text not an approval keyword",
            channel=channel,
            thread_ts=thread_ts,
        )
        return

    lookup = _lookup_ticket_from_thread(channel=channel, thread_ts=thread_ts)
    if lookup is None:
        log.info(
            "approval.ignored",
            reason="thread not linked to a known ticket",
            channel=channel,
            thread_ts=thread_ts,
        )
        return
    linear_ticket_id, ticket_url, ticket_key = lookup

    # Audit-log THIS slack message (idempotent on outer_event_id).
    with session_scope() as s:
        dw.insert_event_log(
            s,
            source="slack",
            external_event_id=outer_event_id,
            event_type="approval_received",
            payload={"channel": channel, "ts": msg_ts, "user": user},
            linear_ticket_id=linear_ticket_id,
        )

        # Approval trail itself — keyed on (channel, msg_ts) so re-delivery
        # of the same Slack message ts does not double-approve.
        dw.insert_approval_trail(
            s,
            linear_ticket_id=linear_ticket_id,
            operator_user_id=user,
            channel=channel,
            message_id=msg_ts,
            thread_ts=thread_ts,
            decision="approved",
            reasoning=text,
        )

        # Was this the FIRST approval (i.e. did the insert actually take)?
        # If a duplicate came through, has_approval would already be True
        # before this insert. We want to guard against running ruh-code-agent
        # twice for the same ticket.
        approved_count = sum(
            1
            for _ in s.execute(
                select(ResultTicketCache).where(
                    ResultTicketCache.linear_ticket_id == linear_ticket_id
                )
            )
        )
        del approved_count  # placeholder for future per-ticket dedup logic

    log.info("approval.accepted", ticket=ticket_key, user=user)

    # Acknowledge in-thread immediately so the operator sees movement.
    try:
        await slack.post_thread_reply(
            channel=channel,
            thread_ts=thread_ts,
            text=(
                f":white_check_mark: Approval recorded for *{ticket_key}* by <@{user}>. "
                f"Moving to *In Progress* and invoking `ruh-code-agent`…"
            ),
        )
    except Exception as e:
        log.warning("approval.ack_post_failed", error=str(e))

    # Transition Linear to In Progress.
    try:
        await linear.transition_state(
            ticket_id=linear_ticket_id, state_id=LinearStateIds.in_progress
        )
    except Exception as e:
        log.exception("approval.linear_transition_failed", error=str(e))
        await slack.post_thread_reply(
            channel=channel,
            thread_ts=thread_ts,
            text=f":warning: Could not transition {ticket_key} to In Progress: `{e}`. Pausing.",
        )
        return

    # Update ticket cache pointer.
    with session_scope() as s:
        cache_row = s.execute(
            select(ResultTicketCache).where(
                ResultTicketCache.linear_ticket_id == linear_ticket_id
            )
        ).scalar_one_or_none()
        if cache_row:
            dw.upsert_ticket_cache(
                s,
                call_id=cache_row.call_id,
                linear_ticket_id=linear_ticket_id,
                linear_ticket_url=cache_row.linear_ticket_url,
                current_state=settings.LINEAR_STATE_IN_PROGRESS_NAME,
            )

    # Resolve transcript_path from the ticket cache → call_record. For v1 we
    # pass the s3:// URI we stored at ingest time; the CLI is responsible for
    # fetching it (or running against a local fixture if STUB_OUTCOME is set).
    transcript_path = ""
    with session_scope() as s:
        from app.db.models import ResultCallRecord
        cache_row = s.execute(
            select(ResultTicketCache).where(
                ResultTicketCache.linear_ticket_id == linear_ticket_id
            )
        ).scalar_one()
        call_row = s.execute(
            select(ResultCallRecord).where(
                ResultCallRecord.call_id == cache_row.call_id
            )
        ).scalar_one_or_none()
        if call_row:
            transcript_path = call_row.transcript_url

    # Spawn ruh-code-agent. This can take many minutes.
    result = await invoke_ruh_code_agent(
        linear_ticket_id=linear_ticket_id,
        ticket_key=ticket_key,
        transcript_path=transcript_path,
    )

    # Persist the session row regardless of outcome.
    with session_scope() as s:
        dw.upsert_code_fix_session(
            s,
            linear_ticket_id=linear_ticket_id,
            ruh_code_agent_session_id=result.session_id,
            transcript_path=transcript_path,
            logs_path=result.session_log_path,
            pr_url=result.pr_url,
            exit_status=result.outcome.value,
        )
        dw.insert_event_log(
            s,
            source="github" if result.pr_url else "slack",
            external_event_id=f"code_fix:{result.session_id}",
            event_type=f"code_fix_{result.outcome.value}",
            payload={
                "session_id": result.session_id,
                "pr_url": result.pr_url,
                "exit_code": result.exit_code,
                "error": result.error,
            },
            linear_ticket_id=linear_ticket_id,
        )

    # Reply to the thread with the outcome.
    if result.outcome == Outcome.SUCCESS:
        msg = (
            f":hammer_and_wrench: `ruh-code-agent` opened a PR for *{ticket_key}*: "
            f"<{result.pr_url}|view PR>. Watching CI."
        )
    elif result.outcome == Outcome.NOT_ACTIONABLE:
        msg = (
            f":mag: `ruh-code-agent` reviewed *{ticket_key}* but could not produce a "
            f"safe automated fix. Pausing for human review. "
            f"Session log: `{result.session_log_path}`."
        )
    else:  # FAILURE
        msg = (
            f":x: `ruh-code-agent` failed on *{ticket_key}*: `{result.error}`. "
            f"Pausing. No callback will be placed. "
            f"Logs: `{result.session_log_path or 'unavailable'}`."
        )

    try:
        await slack.post_thread_reply(channel=channel, thread_ts=thread_ts, text=msg)
    except Exception as e:
        log.warning("approval.outcome_post_failed", error=str(e))
