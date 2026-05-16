# ruh-support-agent

Event-driven support workflow: customer phone call → Linear ticket → Slack approval → `ruh-code-agent` → GitHub PR + CI → outbound callback.

This is the **runtime service**. The OpenClaw `.openclaw/` bundle in `test-ruh/ruh-support-agent` is metadata-only; this service implements the actual handlers, persistence, and callback dispatch per the TRD.

## Architecture

Standalone FastAPI service that:
- Receives inbound webhooks from `call-service`, Linear, GitHub, and Slack
- Persists all state to Postgres (8 result tables; see `app/db/models.py`)
- Stores audio + transcripts in S3/MinIO
- Spawns `ruh-code-agent` as a subprocess for approved fixes
- Calls `voicecall.initiate` on the OpenClaw gateway over websocket for callbacks
- Exports OTLP traces to SigNoz

Sibling services: `call-service`, `voice-api-gateway`, `livekit-worker-service`, `voice-scheduler-service`.

## Local dev

```
cp .env.example .env
# fill in secrets
./run_local.sh
```

Postgres + MinIO via docker-compose (TODO).

## Layout

```
app/
  core/      config, db engine, OTEL setup
  db/        SQLAlchemy models, Alembic migrations, data_writer
  services/  Linear, Slack, GitHub, OpenClaw, S3 clients
  skills/    per-workflow handlers (ingest, approval, code-fix, ci, callback, failure)
  utils/     HMAC verification, phone encryption
  main.py    FastAPI entrypoint
```

## Webhook routes

| Route | Source | HMAC env var |
|---|---|---|
| `POST /webhooks/call-service` | call-service | `CALL_SERVICE_WEBHOOK_SECRET` |
| `POST /webhooks/linear`       | Linear       | `LINEAR_WEBHOOK_SECRET` |
| `POST /webhooks/github`       | GitHub       | `GITHUB_WEBHOOK_SECRET` |
| `POST /slack/events`          | Slack        | `SLACK_SIGNING_SECRET` |
| `POST /slack/interactivity`   | Slack        | `SLACK_SIGNING_SECRET` |
| `GET /healthz` `GET /readyz`  | k8s probes   | — |

## Status

- Phase 1: foundation (this commit) — scaffolding, schema, config, security/crypto helpers, FastAPI skeleton.
- Phase 2: inbound flow (next).
- Phase 3: approval + code-fix.
- Phase 4: GitHub CI + callback.

See [PRD](../ruh-support-agent-spec/PRD.md) and [TRD](../ruh-support-agent-spec/TRD.md) for the canonical specification.

## Webhook verification
This line was added by the TEC-10 smoke PR to exercise the github_ci skill.
