"""Subprocess wrapper for the `ruh-code-agent` CLI.

The CLI's stdout protocol (per TRD): newline-separated `key=value` pairs.
Recognized keys: `pr_url`, `session_log_path`, `outcome`, `error`.

Three exit states the orchestrator must distinguish:
- SUCCESS:        exit 0 AND stdout contains `pr_url=...`
- NOT_ACTIONABLE: exit 0 AND stdout contains `outcome=not_actionable` (no PR opened)
- FAILURE:        any non-zero exit OR exit 0 without either marker

A separate write-scoped GitHub credential is passed via env (RUH_CODE_AGENT_GITHUB_WRITE_TOKEN
as GITHUB_TOKEN). The orchestration agent's own GitHub App credentials are NOT exposed
to the subprocess."""
from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from enum import Enum

import structlog

from app.core.config import get_settings

log = structlog.get_logger()


class Outcome(str, Enum):
    SUCCESS = "success"
    NOT_ACTIONABLE = "not_actionable"
    FAILURE = "failure"


@dataclass(frozen=True)
class CodeFixResult:
    outcome: Outcome
    session_id: str
    exit_code: int
    pr_url: str | None
    session_log_path: str | None
    error: str | None
    stdout: str
    stderr: str


def _parse_kv_lines(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip()
    return out


async def invoke_ruh_code_agent(
    *,
    linear_ticket_id: str,
    ticket_key: str,
    transcript_path: str,
    timeout_seconds: int = 900,
) -> CodeFixResult:
    """Spawn the CLI. Returns a CodeFixResult; never raises (errors are captured as FAILURE)."""
    settings = get_settings()
    session_id = f"rcs-{uuid.uuid4().hex[:12]}"

    env = {
        **os.environ,
        "GITHUB_TOKEN": settings.RUH_CODE_AGENT_GITHUB_WRITE_TOKEN,
        "GITHUB_REPO": settings.GITHUB_REPO_ALLOWLIST,
        "RUH_TICKET_KEY": ticket_key,
        "RUH_TICKET_ID": linear_ticket_id,
        "RUH_SESSION_ID": session_id,
    }

    log.info("code_fix.spawn", ticket=ticket_key, session=session_id, bin=settings.RUH_CODE_AGENT_BIN)

    try:
        proc = await asyncio.create_subprocess_exec(
            settings.RUH_CODE_AGENT_BIN,
            "--ticket", linear_ticket_id,
            "--ticket-key", ticket_key,
            "--transcript", transcript_path,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return CodeFixResult(
            outcome=Outcome.FAILURE,
            session_id=session_id,
            exit_code=-1,
            pr_url=None,
            session_log_path=None,
            error=f"ruh-code-agent binary not found at {settings.RUH_CODE_AGENT_BIN}",
            stdout="",
            stderr="",
        )
    except PermissionError:
        return CodeFixResult(
            outcome=Outcome.FAILURE,
            session_id=session_id,
            exit_code=-1,
            pr_url=None,
            session_log_path=None,
            error=f"ruh-code-agent binary at {settings.RUH_CODE_AGENT_BIN} is not executable (chmod +x)",
            stdout="",
            stderr="",
        )

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_seconds
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return CodeFixResult(
            outcome=Outcome.FAILURE,
            session_id=session_id,
            exit_code=-1,
            pr_url=None,
            session_log_path=None,
            error=f"ruh-code-agent timed out after {timeout_seconds}s",
            stdout="",
            stderr="",
        )

    stdout = stdout_b.decode(errors="replace")
    stderr = stderr_b.decode(errors="replace")
    kv = _parse_kv_lines(stdout)
    pr_url = kv.get("pr_url")
    log_path = kv.get("session_log_path")
    outcome_marker = kv.get("outcome")
    error_marker = kv.get("error")

    if proc.returncode != 0:
        outcome = Outcome.FAILURE
        error = error_marker or f"ruh-code-agent exited {proc.returncode}"
    elif pr_url:
        outcome = Outcome.SUCCESS
        error = None
    elif outcome_marker == "not_actionable":
        outcome = Outcome.NOT_ACTIONABLE
        error = None
    else:
        outcome = Outcome.FAILURE
        error = "ruh-code-agent exited 0 but produced neither pr_url nor outcome=not_actionable"

    log.info(
        "code_fix.done",
        ticket=ticket_key,
        session=session_id,
        outcome=outcome.value,
        exit_code=proc.returncode,
        pr_url=pr_url,
    )

    return CodeFixResult(
        outcome=outcome,
        session_id=session_id,
        exit_code=proc.returncode or 0,
        pr_url=pr_url,
        session_log_path=log_path,
        error=error,
        stdout=stdout,
        stderr=stderr,
    )
