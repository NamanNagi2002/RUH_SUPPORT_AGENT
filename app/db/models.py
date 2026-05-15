"""SQLAlchemy models for the 8 result tables defined in the TRD."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def _pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _ts_created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def _ts_updated() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ResultCallRecord(Base):
    __tablename__ = "result_call_record"

    id: Mapped[uuid.UUID] = _pk()
    call_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    caller_phone_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    caller_phone_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    easyringer_number: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    recording_url: Mapped[str] = mapped_column(Text, nullable=False)
    transcript_url: Mapped[str] = mapped_column(Text, nullable=False)
    full_transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    issue_summary: Mapped[str] = mapped_column(Text, nullable=False)
    severity_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    suspected_component: Mapped[str] = mapped_column(String(128), nullable=False, default="unknown")
    created_at: Mapped[datetime] = _ts_created()


class ResultTicketCache(Base):
    __tablename__ = "result_ticket_cache"

    id: Mapped[uuid.UUID] = _pk()
    call_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    linear_ticket_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    linear_ticket_url: Mapped[str] = mapped_column(Text, nullable=False)
    current_state: Mapped[str] = mapped_column(String(64), nullable=False)
    assignee: Mapped[str | None] = mapped_column(String(255), nullable=True)
    labels: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    last_synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = _ts_created()
    updated_at: Mapped[datetime] = _ts_updated()


class ResultApprovalTrail(Base):
    __tablename__ = "result_approval_trail"
    __table_args__ = (UniqueConstraint("channel", "message_id", name="uq_approval_channel_msg"),)

    id: Mapped[uuid.UUID] = _pk()
    linear_ticket_id: Mapped[str] = mapped_column(String(255), nullable=False)
    operator_user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    channel: Mapped[str] = mapped_column(String(255), nullable=False)
    message_id: Mapped[str] = mapped_column(String(255), nullable=False)
    thread_ts: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ResultCodeFixSession(Base):
    __tablename__ = "result_code_fix_session"
    __table_args__ = (
        UniqueConstraint(
            "linear_ticket_id", "ruh_code_agent_session_id", name="uq_codefix_ticket_session"
        ),
    )

    id: Mapped[uuid.UUID] = _pk()
    linear_ticket_id: Mapped[str] = mapped_column(String(255), nullable=False)
    ruh_code_agent_session_id: Mapped[str] = mapped_column(String(255), nullable=False)
    transcript_path: Mapped[str] = mapped_column(Text, nullable=False)
    logs_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    pr_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    exit_status: Mapped[str] = mapped_column(String(32), nullable=False, default="running")
    created_at: Mapped[datetime] = _ts_created()
    updated_at: Mapped[datetime] = _ts_updated()


class ResultCodeFixPr(Base):
    __tablename__ = "result_code_fix_pr"
    __table_args__ = (UniqueConstraint("github_repo", "pr_number", name="uq_codefixpr_repo_pr"),)

    id: Mapped[uuid.UUID] = _pk()
    github_repo: Mapped[str] = mapped_column(String(255), nullable=False)
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    linear_ticket_id: Mapped[str] = mapped_column(String(255), nullable=False)
    branch: Mapped[str] = mapped_column(String(255), nullable=False)
    pr_url: Mapped[str] = mapped_column(Text, nullable=False)
    commit_shas: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    check_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts_created()
    updated_at: Mapped[datetime] = _ts_updated()


class ResultCiRun(Base):
    __tablename__ = "result_ci_run"
    __table_args__ = (UniqueConstraint("github_repo", "check_suite_id", name="uq_cirun_repo_suite"),)

    id: Mapped[uuid.UUID] = _pk()
    github_repo: Mapped[str] = mapped_column(String(255), nullable=False)
    check_suite_id: Mapped[str] = mapped_column(String(255), nullable=False)
    pr_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    check_status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = _ts_created()
    updated_at: Mapped[datetime] = _ts_updated()


class ResultCallbackRecord(Base):
    __tablename__ = "result_callback_record"
    __table_args__ = (
        UniqueConstraint("linear_ticket_id", "attempt_number", name="uq_callback_ticket_attempt"),
    )

    id: Mapped[uuid.UUID] = _pk()
    linear_ticket_id: Mapped[str] = mapped_column(String(255), nullable=False)
    original_call_id: Mapped[str] = mapped_column(String(255), nullable=False)
    openclaw_call_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    tts_message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = _ts_created()
    updated_at: Mapped[datetime] = _ts_updated()


class ResultTicketEventLog(Base):
    """Per-ticket spine. linear_ticket_id is nullable because early events (e.g. call ingested)
    fire before the Linear ticket exists. (source, external_event_id) is the dedup key."""

    __tablename__ = "result_ticket_event_log"
    __table_args__ = (
        UniqueConstraint("source", "external_event_id", name="uq_eventlog_source_eventid"),
        Index("ix_eventlog_ticket", "linear_ticket_id"),
        Index("ix_eventlog_call", "call_id"),
    )

    id: Mapped[uuid.UUID] = _pk()
    linear_ticket_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    call_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = _ts_created()
