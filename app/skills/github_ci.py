"""GitHub webhook handlers — pull_request.opened and check_suite.completed.

Allowlist enforcement: any event for a repo not in GITHUB_REPO_ALLOWLIST is
ignored without DB writes (per PRD requirement).

These run as FastAPI BackgroundTasks. Slack/Linear updates outside the
critical 3-second ack window."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import structlog
from sqlalchemy import select

from app.core.config import LinearStateIds, get_settings
from app.core.db import session_scope
from app.db import data_writer as dw
from app.db.models import ResultCodeFixSession, ResultTicketCache
from app.services import linear, slack

log = structlog.get_logger()

# Linear ticket keys appear in PR titles/bodies like "TEC-10", "RUH-42", etc.
_TICKET_KEY_RE = re.compile(r"\b([A-Z]{2,6}-\d+)\b")


def _allowed_repo(full_name: str) -> bool:
    return full_name.strip() == get_settings().GITHUB_REPO_ALLOWLIST.strip()


def _extract_ticket_key(*candidates: str | None) -> str | None:
    for s in candidates:
        if not s:
            continue
        m = _TICKET_KEY_RE.search(s)
        if m:
            return m.group(1)
    return None


def _lookup_ticket_from_url(pr_url: str) -> tuple[str, str, str] | None:
    """If the PR was opened by ruh-code-agent, result_code_fix_session may
    have been updated with pr_url. Walk back to ticket_cache from there.
    Returns (linear_ticket_id, ticket_url, ticket_key) or None."""
    if not pr_url:
        return None
    with session_scope() as s:
        sess = s.execute(
            select(ResultCodeFixSession).where(ResultCodeFixSession.pr_url == pr_url)
        ).scalar_one_or_none()
        if not sess:
            return None
        cache = s.execute(
            select(ResultTicketCache).where(
                ResultTicketCache.linear_ticket_id == sess.linear_ticket_id
            )
        ).scalar_one_or_none()
        if not cache:
            return None
        key = "unknown"
        parts = cache.linear_ticket_url.split("/issue/")
        if len(parts) == 2:
            key = parts[1].split("/", 1)[0]
        return cache.linear_ticket_id, cache.linear_ticket_url, key


def _lookup_ticket_by_key(ticket_key: str) -> tuple[str, str, str] | None:
    with session_scope() as s:
        rows = s.execute(select(ResultTicketCache)).scalars().all()
        for row in rows:
            url_parts = row.linear_ticket_url.split("/issue/")
            if len(url_parts) == 2 and url_parts[1].split("/", 1)[0] == ticket_key:
                return row.linear_ticket_id, row.linear_ticket_url, ticket_key
    return None


def _resolve_thread(ticket_id: str) -> tuple[str, str] | None:
    """Find the Slack thread (channel, ts) where this ticket's card was posted."""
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
            return None
        return evt.payload.get("channel"), evt.payload.get("ts")


async def handle_pull_request_opened(
    *, payload: dict[str, Any], delivery_id: str
) -> None:
    """payload is the full GitHub `pull_request` webhook body."""
    repo_full = (payload.get("repository") or {}).get("full_name", "")
    if not _allowed_repo(repo_full):
        log.info("github.pr.ignored", repo=repo_full, reason="not in allowlist")
        return

    pr = payload.get("pull_request") or {}
    pr_number = int(pr.get("number") or 0)
    pr_url = pr.get("html_url") or ""
    pr_title = pr.get("title") or ""
    pr_body = pr.get("body") or ""
    branch = (pr.get("head") or {}).get("ref") or ""
    commit_sha = (pr.get("head") or {}).get("sha") or ""

    lookup = _lookup_ticket_from_url(pr_url)
    if lookup is None:
        ticket_key = _extract_ticket_key(pr_title, pr_body, branch)
        if ticket_key:
            lookup = _lookup_ticket_by_key(ticket_key)

    if lookup is None:
        log.info(
            "github.pr.unlinked",
            pr_url=pr_url,
            reason="no ticket mapping found; skipping cross-system update",
        )
        return

    linear_ticket_id, ticket_url, ticket_key = lookup

    with session_scope() as s:
        dw.upsert_code_fix_pr(
            s,
            github_repo=repo_full,
            pr_number=pr_number,
            linear_ticket_id=linear_ticket_id,
            branch=branch,
            pr_url=pr_url,
            commit_shas=[commit_sha] if commit_sha else None,
            check_status="pending",
        )
        dw.insert_event_log(
            s,
            source="github",
            external_event_id=delivery_id or f"pr_opened:{repo_full}:{pr_number}",
            event_type="pull_request_opened",
            payload={
                "repo": repo_full,
                "pr_number": pr_number,
                "pr_url": pr_url,
                "commit_sha": commit_sha,
            },
            linear_ticket_id=linear_ticket_id,
        )

    try:
        await linear.comment(
            linear_ticket_id,
            f"🔧 PR opened by ruh-code-agent: [{repo_full}#{pr_number}]({pr_url})\n"
            f"Branch: `{branch}` • Commit: `{commit_sha[:7] if commit_sha else 'unknown'}`",
        )
    except Exception as e:
        log.warning("github.pr.linear_comment_failed", error=str(e))

    thread = _resolve_thread(linear_ticket_id)
    if thread:
        channel, ts = thread
        if channel and ts:
            try:
                await slack.post_thread_reply(
                    channel=channel,
                    thread_ts=ts,
                    text=f":octopus: PR for *{ticket_key}* is up: <{pr_url}|{repo_full}#{pr_number}>",
                )
            except Exception as e:
                log.warning("github.pr.slack_post_failed", error=str(e))

    log.info("github.pr.recorded", ticket=ticket_key, repo=repo_full, pr=pr_number)


async def handle_check_suite_completed(
    *, payload: dict[str, Any], delivery_id: str
) -> None:
    """payload is the full GitHub `check_suite` webhook body."""
    repo_full = (payload.get("repository") or {}).get("full_name", "")
    if not _allowed_repo(repo_full):
        log.info("github.ci.ignored", repo=repo_full, reason="not in allowlist")
        return

    cs = payload.get("check_suite") or {}
    check_suite_id = str(cs.get("id") or "")
    conclusion = cs.get("conclusion") or ""  # "success", "failure", "cancelled", …
    head_sha = cs.get("head_sha") or ""
    pull_requests = cs.get("pull_requests") or []
    pr_number = int(pull_requests[0].get("number")) if pull_requests else None

    # Find the linked ticket via the PR row we wrote in handle_pull_request_opened.
    linear_ticket_id: str | None = None
    ticket_url = ""
    ticket_key = "unknown"
    if pr_number is not None:
        with session_scope() as s:
            from app.db.models import ResultCodeFixPr
            row = s.execute(
                select(ResultCodeFixPr).where(
                    ResultCodeFixPr.github_repo == repo_full,
                    ResultCodeFixPr.pr_number == pr_number,
                )
            ).scalar_one_or_none()
            if row:
                linear_ticket_id = row.linear_ticket_id
                cache = s.execute(
                    select(ResultTicketCache).where(
                        ResultTicketCache.linear_ticket_id == linear_ticket_id
                    )
                ).scalar_one_or_none()
                if cache:
                    ticket_url = cache.linear_ticket_url
                    parts = ticket_url.split("/issue/")
                    if len(parts) == 2:
                        ticket_key = parts[1].split("/", 1)[0]

    with session_scope() as s:
        dw.insert_ci_run(
            s,
            github_repo=repo_full,
            check_suite_id=check_suite_id,
            pr_number=pr_number,
            commit_sha=head_sha,
            check_status=conclusion or "unknown",
        )
        dw.insert_event_log(
            s,
            source="github",
            external_event_id=delivery_id or f"cs_done:{repo_full}:{check_suite_id}",
            event_type=f"check_suite_{conclusion or 'unknown'}",
            payload={
                "repo": repo_full,
                "check_suite_id": check_suite_id,
                "conclusion": conclusion,
                "head_sha": head_sha,
                "pr_number": pr_number,
            },
            linear_ticket_id=linear_ticket_id,
        )

        # Update the PR row's check_status if we know the PR.
        if linear_ticket_id is not None and pr_number is not None:
            row = s.execute(
                select(ResultCodeFixPr).where(
                    ResultCodeFixPr.github_repo == repo_full,
                    ResultCodeFixPr.pr_number == pr_number,
                )
            ).scalar_one_or_none()
            if row:
                merged_at = None
                if conclusion == "success" and pull_requests and pull_requests[0].get("merged_at"):
                    try:
                        merged_at = datetime.fromisoformat(
                            pull_requests[0]["merged_at"].replace("Z", "+00:00")
                        )
                    except Exception:
                        merged_at = None
                dw.upsert_code_fix_pr(
                    s,
                    github_repo=repo_full,
                    pr_number=pr_number,
                    linear_ticket_id=linear_ticket_id,
                    branch=row.branch,
                    pr_url=row.pr_url,
                    commit_shas=row.commit_shas,
                    check_status=conclusion or "unknown",
                    merged_at=merged_at,
                )

    if linear_ticket_id is None:
        log.info("github.ci.unlinked", repo=repo_full, check_suite=check_suite_id, conclusion=conclusion)
        return

    thread = _resolve_thread(linear_ticket_id)
    channel, ts = (thread or (None, None))

    if conclusion == "success":
        try:
            await linear.transition_state(
                ticket_id=linear_ticket_id, state_id=LinearStateIds.ready_for_review
            )
        except Exception as e:
            log.exception("github.ci.linear_transition_failed", error=str(e))
        with session_scope() as s:
            cache = s.execute(
                select(ResultTicketCache).where(
                    ResultTicketCache.linear_ticket_id == linear_ticket_id
                )
            ).scalar_one_or_none()
            if cache:
                dw.upsert_ticket_cache(
                    s,
                    call_id=cache.call_id,
                    linear_ticket_id=linear_ticket_id,
                    linear_ticket_url=cache.linear_ticket_url,
                    current_state=get_settings().LINEAR_STATE_READY_FOR_REVIEW_NAME,
                )
        if channel and ts:
            try:
                await slack.post_thread_reply(
                    channel=channel,
                    thread_ts=ts,
                    text=f":white_check_mark: CI green for *{ticket_key}* — Linear moved to *Ready for Review*.",
                )
            except Exception as e:
                log.warning("github.ci.slack_post_failed", error=str(e))
        log.info("github.ci.green", ticket=ticket_key)
    elif conclusion in {"failure", "cancelled", "timed_out", "action_required"}:
        # Pause the workflow — no Linear transition, no callback.
        if channel and ts:
            try:
                await slack.post_thread_reply(
                    channel=channel,
                    thread_ts=ts,
                    text=(
                        f":x: CI *{conclusion}* on *{ticket_key}* (suite `{check_suite_id}`). "
                        f"Workflow paused. No callback will be placed until this is resolved."
                    ),
                )
            except Exception as e:
                log.warning("github.ci.slack_post_failed", error=str(e))
        log.info("github.ci.red", ticket=ticket_key, conclusion=conclusion)
    else:
        # neutral, skipped, stale, etc. — no action
        log.info("github.ci.noop", ticket=ticket_key, conclusion=conclusion)
