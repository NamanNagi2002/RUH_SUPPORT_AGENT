#!/usr/bin/env bash
set -euo pipefail
# Local dev runner. Assumes Postgres is reachable and .env is populated.
cd "$(dirname "$0")"
poetry install --no-root
poetry run alembic upgrade head
poetry run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
