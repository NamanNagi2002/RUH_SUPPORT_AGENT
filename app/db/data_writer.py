"""Postgres write helpers. Every result table has a single typed upsert function.

write_modes per TRD:
- do_nothing: ON CONFLICT DO NOTHING (insert-only with dedup)
- upsert:     ON CONFLICT DO UPDATE on the conflict columns

Callers pass plain dicts; this module is the single place SQL touches happen.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db.models import (
    ResultApprovalTrail,
    ResultCallRecord,
    ResultCallbackRecord,
    ResultCiRun,
    ResultCodeFixPr,
    ResultCodeFixSession,
    ResultTicketCache,
    ResultTicketEventLog,
)


def _now() -> datetime:
    return datetime.now(tz=timezone.utc)


# --- Calls / tickets -------------------------------------------------------

def insert_call_record(session: Session, **fields: Any) -> None:
    """ON CONFLICT (call_id) DO NOTHING."""
    stmt = (
        insert(ResultCallRecord.__table__)
        .values(id=uuid.uuid4(), **fields)
        .on_conflict_do_nothing(index_elements=["call_id"])
    )
    session.execute(stmt)


def upsert_ticket_cache(
    session: Session,
    *,
    call_id: str,
    linear_ticket_id: str,
    linear_ticket_url: str,
    current_state: str,
    assignee: str | None = None,
    labels: list | None = None,
) -> None:
    """Two-key cache: reachable from either call_id or linear_ticket_id.
    Upserts on whichever side already exists; updates state pointers on conflict."""
    now = _now()
    base = {
        "call_id": call_id,
        "linear_ticket_id": linear_ticket_id,
        "linear_ticket_url": linear_ticket_url,
        "current_state": current_state,
        "assignee": assignee,
        "labels": labels,
        "last_synced_at": now,
    }
    stmt = (
        insert(ResultTicketCache.__table__)
        .values(id=uuid.uuid4(), **base)
        .on_conflict_do_update(
            index_elements=["call_id"],
            set_={
                "linear_ticket_id": linear_ticket_id,
                "linear_ticket_url": linear_ticket_url,
                "current_state": current_state,
                "assignee": assignee,
                "labels": labels,
                "last_synced_at": now,
            },
        )
    )
    session.execute(stmt)


# --- Approval --------------------------------------------------------------

def insert_approval_trail(
    session: Session,
    *,
    linear_ticket_id: str,
    operator_user_id: str,
    channel: str,
    message_id: str,
    decision: str,
    thread_ts: str | None = None,
    reasoning: str | None = None,
) -> None:
    """ON CONFLICT (channel, message_id) DO NOTHING — append-only audit trail."""
    stmt = (
        insert(ResultApprovalTrail.__table__)
        .values(
            id=uuid.uuid4(),
            linear_ticket_id=linear_ticket_id,
            operator_user_id=operator_user_id,
            channel=channel,
            message_id=message_id,
            thread_ts=thread_ts,
            decision=decision,
            reasoning=reasoning,
            decided_at=_now(),
        )
        .on_conflict_do_nothing(index_elements=["channel", "message_id"])
    )
    session.execute(stmt)


def has_approval(session: Session, linear_ticket_id: str) -> bool:
    """Returns True if any approved entry exists for the ticket."""
    q = select(ResultApprovalTrail).where(
        ResultApprovalTrail.linear_ticket_id == linear_ticket_id,
        ResultApprovalTrail.decision == "approved",
    )
    return session.execute(q).first() is not None


# --- Code fix --------------------------------------------------------------

def upsert_code_fix_session(
    session: Session,
    *,
    linear_ticket_id: str,
    ruh_code_agent_session_id: str,
    transcript_path: str,
    logs_path: str | None = None,
    pr_url: str | None = None,
    exit_status: str = "running",
) -> None:
    """Insert at CLI launch; UPDATE pr_url and exit_status when CLI completes."""
    now = _now()
    stmt = (
        insert(ResultCodeFixSession.__table__)
        .values(
            id=uuid.uuid4(),
            linear_ticket_id=linear_ticket_id,
            ruh_code_agent_session_id=ruh_code_agent_session_id,
            transcript_path=transcript_path,
            logs_path=logs_path,
            pr_url=pr_url,
            exit_status=exit_status,
        )
        .on_conflict_do_update(
            index_elements=["linear_ticket_id", "ruh_code_agent_session_id"],
            set_={
                "logs_path": logs_path,
                "pr_url": pr_url,
                "exit_status": exit_status,
                "updated_at": now,
            },
        )
    )
    session.execute(stmt)


def upsert_code_fix_pr(
    session: Session,
    *,
    github_repo: str,
    pr_number: int,
    linear_ticket_id: str,
    branch: str,
    pr_url: str,
    commit_shas: list | None = None,
    check_status: str = "pending",
    merged_at: datetime | None = None,
) -> None:
    now = _now()
    stmt = (
        insert(ResultCodeFixPr.__table__)
        .values(
            id=uuid.uuid4(),
            github_repo=github_repo,
            pr_number=pr_number,
            linear_ticket_id=linear_ticket_id,
            branch=branch,
            pr_url=pr_url,
            commit_shas=commit_shas,
            check_status=check_status,
            merged_at=merged_at,
        )
        .on_conflict_do_update(
            index_elements=["github_repo", "pr_number"],
            set_={
                "check_status": check_status,
                "merged_at": merged_at,
                "commit_shas": commit_shas,
                "updated_at": now,
            },
        )
    )
    session.execute(stmt)


# --- CI --------------------------------------------------------------------

def insert_ci_run(
    session: Session,
    *,
    github_repo: str,
    check_suite_id: str,
    commit_sha: str,
    check_status: str,
    pr_number: int | None = None,
) -> None:
    stmt = (
        insert(ResultCiRun.__table__)
        .values(
            id=uuid.uuid4(),
            github_repo=github_repo,
            check_suite_id=check_suite_id,
            pr_number=pr_number,
            commit_sha=commit_sha,
            check_status=check_status,
        )
        .on_conflict_do_nothing(index_elements=["github_repo", "check_suite_id"])
    )
    session.execute(stmt)


# --- Callback --------------------------------------------------------------

def next_callback_attempt_number(session: Session, linear_ticket_id: str) -> int:
    from sqlalchemy import func
    q = select(func.coalesce(func.max(ResultCallbackRecord.attempt_number), 0)).where(
        ResultCallbackRecord.linear_ticket_id == linear_ticket_id
    )
    return int(session.execute(q).scalar_one()) + 1


def insert_callback_record(
    session: Session,
    *,
    linear_ticket_id: str,
    original_call_id: str,
    attempt_number: int,
    status: str,
    tts_message: str,
    openclaw_call_id: str | None = None,
) -> None:
    stmt = (
        insert(ResultCallbackRecord.__table__)
        .values(
            id=uuid.uuid4(),
            linear_ticket_id=linear_ticket_id,
            original_call_id=original_call_id,
            openclaw_call_id=openclaw_call_id,
            attempt_number=attempt_number,
            status=status,
            tts_message=tts_message,
        )
        .on_conflict_do_nothing(
            index_elements=["linear_ticket_id", "attempt_number"]
        )
    )
    session.execute(stmt)


# --- Event log -------------------------------------------------------------

def insert_event_log(
    session: Session,
    *,
    source: str,
    external_event_id: str,
    event_type: str,
    payload: dict,
    linear_ticket_id: str | None = None,
    call_id: str | None = None,
) -> None:
    """Idempotent on (source, external_event_id). source must be one of
    {linear, github, slack, call_service, openclaw}. linear_ticket_id may be
    None for early events that fire before the ticket exists."""
    if source not in {"linear", "github", "slack", "call_service", "openclaw"}:
        raise ValueError(f"invalid event source: {source!r}")
    stmt = (
        insert(ResultTicketEventLog.__table__)
        .values(
            id=uuid.uuid4(),
            linear_ticket_id=linear_ticket_id,
            call_id=call_id,
            event_type=event_type,
            source=source,
            external_event_id=external_event_id,
            payload=payload,
        )
        .on_conflict_do_nothing(index_elements=["source", "external_event_id"])
    )
    session.execute(stmt)
