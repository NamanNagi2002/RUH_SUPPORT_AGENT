"""Runtime configuration. Env values are loaded once at boot and validated."""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: Literal["dev", "staging", "prod"] = "dev"
    AGENT_PUBLIC_URL: str

    DATABASE_URL: str
    S3_ENDPOINT: str
    S3_ACCESS_KEY_ID: str
    S3_SECRET_ACCESS_KEY: str
    S3_BUCKET: str

    OTEL_EXPORTER_OTLP_ENDPOINT: str
    OTEL_EXPORTER_OTLP_HEADERS: str = ""

    OPENCLAW_GATEWAY_URL: str
    OPENCLAW_GATEWAY_TOKEN: str

    TWILIO_ACCOUNT_SID: str
    TWILIO_AUTH_TOKEN: str
    TWILIO_FROM_NUMBER: str

    LINEAR_API_KEY: str
    LINEAR_WEBHOOK_SECRET: str
    LINEAR_TEAM_ID: str
    LINEAR_TEAM_KEY: str
    LINEAR_TEAM_NAME: str
    LINEAR_STATE_TRIAGE_NAME: str = "Triage"
    LINEAR_STATE_IN_PROGRESS_NAME: str = "In Progress"
    LINEAR_STATE_READY_FOR_REVIEW_NAME: str = "Ready for Review"
    LINEAR_STATE_DONE_NAME: str = "Done"

    SLACK_BOT_TOKEN: str
    SLACK_SIGNING_SECRET: str
    SLACK_OPERATOR_CHANNEL_ID: str
    SLACK_OPERATOR_CHANNEL_NAME: str = "ruh-support-ops"

    GITHUB_APP_ID: str
    GITHUB_APP_INSTALLATION_ID: str
    GITHUB_APP_PRIVATE_KEY_PATH: str
    GITHUB_WEBHOOK_SECRET: str
    GITHUB_REPO_ALLOWLIST: str = Field(..., description="Comma-separated owner/repo entries. v1 = exactly one.")
    RUH_CODE_AGENT_GITHUB_WRITE_TOKEN: str
    RUH_CODE_AGENT_BIN: str

    CALL_SERVICE_WEBHOOK_SECRET: str
    PHONE_ENCRYPTION_KEY: str = Field(..., description="32-byte key, base64-encoded.")

    CALLBACK_DAILY_MINUTE_CAP: int = 60
    CALLBACK_DAILY_BUDGET_USD: float = 10.0
    CALLBACK_MAX_ATTEMPTS: int = 3
    CALLBACK_MIN_INTERVAL_SECONDS: int = 3600
    CALLBACK_TTS_TEMPLATE: str = (
        "Hi, this is Ruh Support calling about ticket {ticket_key}. "
        "Your reported issue has been resolved and the fix is now live. "
        "Thank you for reporting it. Goodbye."
    )

    @field_validator("GITHUB_REPO_ALLOWLIST")
    @classmethod
    def _validate_allowlist(cls, v: str) -> str:
        entries = [e.strip() for e in v.split(",") if e.strip()]
        if len(entries) != 1:
            raise ValueError(f"v1 requires exactly one repo in GITHUB_REPO_ALLOWLIST; got {len(entries)}.")
        owner_repo = entries[0]
        if owner_repo.count("/") != 1 or not all(owner_repo.split("/")):
            raise ValueError(f"GITHUB_REPO_ALLOWLIST entry must be owner/repo; got {owner_repo!r}.")
        return owner_repo

    @property
    def github_repo(self) -> str:
        return self.GITHUB_REPO_ALLOWLIST


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]


# Linear workflow state IDs resolved at boot. Populated by resolve_linear_states().
class LinearStateIds:
    triage: str = ""
    in_progress: str = ""
    ready_for_review: str = ""
    done: str = ""

    @classmethod
    def all_resolved(cls) -> bool:
        return all([cls.triage, cls.in_progress, cls.ready_for_review, cls.done])
