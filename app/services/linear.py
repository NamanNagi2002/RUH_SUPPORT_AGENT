"""Minimal Linear client used at boot + by skills. Only the calls we need."""
from __future__ import annotations

from typing import Any

import httpx
import structlog

from app.core.config import LinearStateIds, get_settings

log = structlog.get_logger()

LINEAR_API = "https://api.linear.app/graphql"


def _client() -> httpx.AsyncClient:
    s = get_settings()
    return httpx.AsyncClient(
        base_url="https://api.linear.app",
        headers={"Authorization": s.LINEAR_API_KEY, "Content-Type": "application/json"},
        timeout=httpx.Timeout(20.0, connect=10.0),
    )


async def _gql(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    async with _client() as cx:
        r = await cx.post("/graphql", json={"query": query, "variables": variables or {}})
        r.raise_for_status()
        data = r.json()
        if "errors" in data:
            raise RuntimeError(f"Linear GraphQL errors: {data['errors']}")
        return data["data"]


async def resolve_state_ids() -> None:
    """Boot-time: resolve the four required state UUIDs for LINEAR_TEAM_ID.
    Fails fast if any state name is missing from the team workflow."""
    s = get_settings()
    query = """
    query($teamId: String!) {
      team(id: $teamId) {
        id
        key
        name
        states { nodes { id name } }
      }
    }
    """
    data = await _gql(query, {"teamId": s.LINEAR_TEAM_ID})
    team = data.get("team")
    if not team:
        raise RuntimeError(f"Linear team {s.LINEAR_TEAM_ID!r} not found.")
    if team["key"] != s.LINEAR_TEAM_KEY:
        raise RuntimeError(
            f"LINEAR_TEAM_KEY mismatch: env={s.LINEAR_TEAM_KEY!r} actual={team['key']!r}"
        )

    by_name = {n["name"]: n["id"] for n in team["states"]["nodes"]}
    required = {
        "triage": s.LINEAR_STATE_TRIAGE_NAME,
        "in_progress": s.LINEAR_STATE_IN_PROGRESS_NAME,
        "ready_for_review": s.LINEAR_STATE_READY_FOR_REVIEW_NAME,
        "done": s.LINEAR_STATE_DONE_NAME,
    }
    missing = [name for name in required.values() if name not in by_name]
    if missing:
        raise RuntimeError(
            f"Linear team {team['key']!r} workflow is missing required states: {missing}. "
            f"Available: {list(by_name)}"
        )

    LinearStateIds.triage = by_name[required["triage"]]
    LinearStateIds.in_progress = by_name[required["in_progress"]]
    LinearStateIds.ready_for_review = by_name[required["ready_for_review"]]
    LinearStateIds.done = by_name[required["done"]]
    log.info(
        "linear.states_resolved",
        team=team["key"],
        triage=LinearStateIds.triage,
        in_progress=LinearStateIds.in_progress,
        ready_for_review=LinearStateIds.ready_for_review,
        done=LinearStateIds.done,
    )


async def create_ticket(*, title: str, description: str) -> dict[str, str]:
    """Creates a Triage-state ticket. Returns {id, identifier, url}."""
    s = get_settings()
    mutation = """
    mutation($input: IssueCreateInput!) {
      issueCreate(input: $input) {
        success
        issue { id identifier url }
      }
    }
    """
    data = await _gql(
        mutation,
        {
            "input": {
                "teamId": s.LINEAR_TEAM_ID,
                "stateId": LinearStateIds.triage,
                "title": title,
                "description": description,
            }
        },
    )
    out = data["issueCreate"]
    if not out["success"]:
        raise RuntimeError(f"Linear issueCreate failed: {data}")
    return out["issue"]


async def transition_state(*, ticket_id: str, state_id: str) -> None:
    mutation = """
    mutation($id: String!, $stateId: String!) {
      issueUpdate(id: $id, input: { stateId: $stateId }) { success }
    }
    """
    await _gql(mutation, {"id": ticket_id, "stateId": state_id})


async def comment(ticket_id: str, body: str) -> None:
    mutation = """
    mutation($input: CommentCreateInput!) {
      commentCreate(input: $input) { success }
    }
    """
    await _gql(mutation, {"input": {"issueId": ticket_id, "body": body}})
