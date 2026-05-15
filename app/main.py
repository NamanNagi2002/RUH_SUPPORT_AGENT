"""FastAPI entrypoint. Webhook routes are stubs in Phase 1; filled in Phase 2-4."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import json

import structlog
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request, Response, status
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from app.core.config import get_settings
from app.core.otel import install_tracing
from app.services.linear import resolve_state_ids
from app.services.storage import ensure_bucket
from app.skills.approve_and_fix import handle_thread_message
from app.skills.callback import handle_linear_done
from app.skills.github_ci import handle_check_suite_completed, handle_pull_request_opened
from app.skills.ingest_call import ingest_call
from app.utils.security import (
    verify_call_service_signature,
    verify_github_signature,
    verify_linear_signature,
    verify_slack_signature,
)


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ]
    )


log = structlog.get_logger()


@asynccontextmanager
async def lifespan(_: FastAPI):
    _configure_logging()
    settings = get_settings()
    log.info("boot.start", env=settings.ENVIRONMENT, public_url=settings.AGENT_PUBLIC_URL)
    install_tracing()
    ensure_bucket()
    await resolve_state_ids()
    log.info("boot.ready")
    yield
    log.info("shutdown")


app = FastAPI(title="Ruh Support Agent", lifespan=lifespan)
FastAPIInstrumentor.instrument_app(app)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
async def readyz() -> dict[str, str]:
    from app.core.config import LinearStateIds
    if not LinearStateIds.all_resolved():
        return Response(content='{"status":"not_ready"}', status_code=503, media_type="application/json")  # type: ignore[return-value]
    return {"status": "ready"}


# ---- Webhook routes ----
# All implementations land in Phase 2-4. They are wired now so the gateway
# / load balancer can probe them and so reverse proxies can be configured.

@app.post("/webhooks/call-service")
async def call_service_webhook(
    request: Request,
    x_ruh_signature: str | None = Header(default=None, alias="X-Ruh-Signature"),
) -> Response:
    raw = await request.body()
    settings = get_settings()
    if not verify_call_service_signature(
        webhook_secret=settings.CALL_SERVICE_WEBHOOK_SECRET,
        raw_body=raw,
        provided_signature=x_ruh_signature,
    ):
        log.warning("call_service.webhook.bad_signature")
        raise HTTPException(status_code=401, detail="invalid signature")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"invalid json: {e}")

    try:
        result = await ingest_call(payload)
    except ValueError as e:
        # Malformed payload — call-service should not retry.
        log.warning("call_service.webhook.bad_payload", error=str(e))
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        # Transient downstream failure (Linear/Slack/DB). 5xx → call-service retries.
        log.exception("call_service.webhook.failed", error=str(e))
        raise HTTPException(status_code=502, detail="downstream failure")

    return Response(
        content=json.dumps({"status": "ok", **result}),
        media_type="application/json",
        status_code=status.HTTP_200_OK,
    )


@app.post("/webhooks/linear")
async def linear_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    linear_signature: str | None = Header(default=None, alias="Linear-Signature"),
    linear_delivery: str | None = Header(default=None, alias="Linear-Delivery"),
) -> Response:
    raw = await request.body()
    settings = get_settings()
    if not verify_linear_signature(
        webhook_secret=settings.LINEAR_WEBHOOK_SECRET,
        raw_body=raw,
        provided_signature=linear_signature,
    ):
        log.warning("linear.webhook.bad_signature")
        raise HTTPException(status_code=401, detail="invalid signature")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"invalid json: {e}")

    # Linear emits many event types; we only care about Issue updates that
    # transition state. The skill checks the new state and short-circuits
    # for anything other than the configured Done name.
    event_type = payload.get("type") or payload.get("action") or ""
    action = payload.get("action") or ""
    if (event_type == "Issue" or "Issue" in event_type) and action in {"update", "updated"}:
        background_tasks.add_task(handle_linear_done, payload=payload, delivery_id=linear_delivery or "")
    else:
        log.info("linear.webhook.ignored", event_type=event_type, action=action)

    return Response(content="{}", media_type="application/json", status_code=status.HTTP_200_OK)


@app.post("/webhooks/github")
async def github_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_github_event: str | None = Header(default=None, alias="X-GitHub-Event"),
    x_github_delivery: str | None = Header(default=None, alias="X-GitHub-Delivery"),
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
) -> Response:
    raw = await request.body()
    settings = get_settings()
    if not verify_github_signature(
        webhook_secret=settings.GITHUB_WEBHOOK_SECRET,
        raw_body=raw,
        provided_signature=x_hub_signature_256,
    ):
        log.warning("github.webhook.bad_signature", event=x_github_event)
        raise HTTPException(status_code=401, detail="invalid signature")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"invalid json: {e}")

    delivery = x_github_delivery or ""

    if x_github_event == "pull_request" and payload.get("action") == "opened":
        background_tasks.add_task(handle_pull_request_opened, payload=payload, delivery_id=delivery)
    elif x_github_event == "check_suite" and payload.get("action") == "completed":
        background_tasks.add_task(handle_check_suite_completed, payload=payload, delivery_id=delivery)
    else:
        log.info("github.webhook.ignored", gh_event=x_github_event, action=payload.get("action"))

    return Response(content="{}", media_type="application/json", status_code=status.HTTP_200_OK)


@app.post("/slack/events")
async def slack_events(
    request: Request,
    background_tasks: BackgroundTasks,
    x_slack_signature: str | None = Header(default=None, alias="X-Slack-Signature"),
    x_slack_request_timestamp: str | None = Header(default=None, alias="X-Slack-Request-Timestamp"),
) -> Response:
    raw = await request.body()
    settings = get_settings()
    if not verify_slack_signature(
        signing_secret=settings.SLACK_SIGNING_SECRET,
        timestamp=x_slack_request_timestamp or "",
        raw_body=raw,
        provided_signature=x_slack_signature or "",
    ):
        log.warning("slack.events.bad_signature")
        raise HTTPException(status_code=401, detail="invalid signature")

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"invalid json: {e}")

    # Slack URL verification handshake — must echo the challenge.
    if payload.get("type") == "url_verification":
        return Response(
            content=json.dumps({"challenge": payload.get("challenge", "")}),
            media_type="application/json",
            status_code=status.HTTP_200_OK,
        )

    if payload.get("type") == "event_callback":
        event = payload.get("event", {})
        outer_event_id = payload.get("event_id", "")
        log.info(
            "slack.event.received",
            event_type=event.get("type"),
            subtype=event.get("subtype"),
            event_id=outer_event_id,
        )

        # Dispatch thread-reply messages to the approval flow as a background task.
        # ruh-code-agent can take many minutes; Slack retries after 3s if we block.
        is_message = event.get("type") == "message"
        has_thread = bool(event.get("thread_ts"))
        is_bot = bool(event.get("bot_id")) or event.get("subtype") == "bot_message"
        if is_message and has_thread and not is_bot:
            background_tasks.add_task(handle_thread_message, event, outer_event_id)

    return Response(content="{}", media_type="application/json", status_code=status.HTTP_200_OK)


@app.post("/slack/interactivity")
async def slack_interactivity(request: Request) -> Response:
    return Response(status_code=status.HTTP_501_NOT_IMPLEMENTED)
