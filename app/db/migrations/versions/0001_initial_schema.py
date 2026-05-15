"""Initial schema: 8 result tables per TRD.

Revision ID: 0001
Revises:
Create Date: 2026-05-14
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "result_call_record",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("call_id", sa.String(255), nullable=False, unique=True),
        sa.Column("caller_phone_encrypted", sa.Text, nullable=False),
        sa.Column("caller_phone_last4", sa.String(4), nullable=False),
        sa.Column("easyringer_number", sa.String(64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_seconds", sa.Integer, nullable=False),
        sa.Column("recording_url", sa.Text, nullable=False),
        sa.Column("transcript_url", sa.Text, nullable=False),
        sa.Column("full_transcript", sa.Text, nullable=True),
        sa.Column("issue_summary", sa.Text, nullable=False),
        sa.Column("severity_hint", sa.String(32), nullable=False, server_default="unknown"),
        sa.Column("suspected_component", sa.String(128), nullable=False, server_default="unknown"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "result_ticket_cache",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("call_id", sa.String(255), nullable=False, unique=True),
        sa.Column("linear_ticket_id", sa.String(255), nullable=False, unique=True),
        sa.Column("linear_ticket_url", sa.Text, nullable=False),
        sa.Column("current_state", sa.String(64), nullable=False),
        sa.Column("assignee", sa.String(255), nullable=True),
        sa.Column("labels", JSONB, nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    op.create_table(
        "result_approval_trail",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("linear_ticket_id", sa.String(255), nullable=False),
        sa.Column("operator_user_id", sa.String(255), nullable=False),
        sa.Column("channel", sa.String(255), nullable=False),
        sa.Column("message_id", sa.String(255), nullable=False),
        sa.Column("thread_ts", sa.String(255), nullable=True),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("reasoning", sa.Text, nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("channel", "message_id", name="uq_approval_channel_msg"),
    )

    op.create_table(
        "result_code_fix_session",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("linear_ticket_id", sa.String(255), nullable=False),
        sa.Column("ruh_code_agent_session_id", sa.String(255), nullable=False),
        sa.Column("transcript_path", sa.Text, nullable=False),
        sa.Column("logs_path", sa.Text, nullable=True),
        sa.Column("pr_url", sa.Text, nullable=True),
        sa.Column("exit_status", sa.String(32), nullable=False, server_default="running"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("linear_ticket_id", "ruh_code_agent_session_id", name="uq_codefix_ticket_session"),
    )

    op.create_table(
        "result_code_fix_pr",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("github_repo", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=False),
        sa.Column("linear_ticket_id", sa.String(255), nullable=False),
        sa.Column("branch", sa.String(255), nullable=False),
        sa.Column("pr_url", sa.Text, nullable=False),
        sa.Column("commit_shas", JSONB, nullable=True),
        sa.Column("check_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("github_repo", "pr_number", name="uq_codefixpr_repo_pr"),
    )

    op.create_table(
        "result_ci_run",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("github_repo", sa.String(255), nullable=False),
        sa.Column("check_suite_id", sa.String(255), nullable=False),
        sa.Column("pr_number", sa.Integer, nullable=True),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("check_status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("github_repo", "check_suite_id", name="uq_cirun_repo_suite"),
    )

    op.create_table(
        "result_callback_record",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("linear_ticket_id", sa.String(255), nullable=False),
        sa.Column("original_call_id", sa.String(255), nullable=False),
        sa.Column("openclaw_call_id", sa.String(255), nullable=True),
        sa.Column("attempt_number", sa.Integer, nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("tts_message", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("linear_ticket_id", "attempt_number", name="uq_callback_ticket_attempt"),
    )

    op.create_table(
        "result_ticket_event_log",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("linear_ticket_id", sa.String(255), nullable=True),
        sa.Column("call_id", sa.String(255), nullable=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("external_event_id", sa.String(255), nullable=False),
        sa.Column("payload", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source", "external_event_id", name="uq_eventlog_source_eventid"),
    )
    op.create_index("ix_eventlog_ticket", "result_ticket_event_log", ["linear_ticket_id"])
    op.create_index("ix_eventlog_call", "result_ticket_event_log", ["call_id"])


def downgrade() -> None:
    op.drop_index("ix_eventlog_call", table_name="result_ticket_event_log")
    op.drop_index("ix_eventlog_ticket", table_name="result_ticket_event_log")
    op.drop_table("result_ticket_event_log")
    op.drop_table("result_callback_record")
    op.drop_table("result_ci_run")
    op.drop_table("result_code_fix_pr")
    op.drop_table("result_code_fix_session")
    op.drop_table("result_approval_trail")
    op.drop_table("result_ticket_cache")
    op.drop_table("result_call_record")
