"""S3/MinIO client. Uploads transcripts and (eventually) recordings to our bucket.

For v1, we only upload the raw transcript JSON. Audio recordings keep their
call-service URL — re-uploading audio during a webhook handler is too slow.
A background sweeper can re-host recordings later if compliance requires it."""
from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

import boto3
from botocore.client import Config

from app.core.config import get_settings


def _s3_configured() -> bool:
    """Treat the .env.example 'placeholder' values as 'not wired yet'."""
    s = get_settings()
    return s.S3_ACCESS_KEY_ID != "placeholder" and s.S3_BUCKET != "placeholder"


@lru_cache
def _s3():
    s = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=s.S3_ENDPOINT,
        aws_access_key_id=s.S3_ACCESS_KEY_ID,
        aws_secret_access_key=s.S3_SECRET_ACCESS_KEY,
        config=Config(
            signature_version="s3v4",
            connect_timeout=3,
            read_timeout=5,
            retries={"max_attempts": 1},
        ),
        region_name="us-east-1",
    )


def put_transcript(call_id: str, transcript: dict[str, Any]) -> str:
    """Stores transcript JSON; returns the s3:// URI written.
    Synthesizes a URI without uploading when S3 isn't configured (dev placeholder)."""
    s = get_settings()
    key = f"transcripts/{call_id}.json"
    if not _s3_configured():
        return f"s3://{s.S3_BUCKET}/{key}"
    body = json.dumps(transcript, ensure_ascii=False).encode("utf-8")
    _s3().put_object(
        Bucket=s.S3_BUCKET,
        Key=key,
        Body=body,
        ContentType="application/json",
    )
    return f"s3://{s.S3_BUCKET}/{key}"


def ensure_bucket() -> None:
    """Best-effort bucket creation for local MinIO. Skips entirely when S3
    is set to placeholder values so boot doesn't hang on a dead endpoint."""
    if not _s3_configured():
        return
    s = get_settings()
    try:
        _s3().head_bucket(Bucket=s.S3_BUCKET)
    except Exception:
        try:
            _s3().create_bucket(Bucket=s.S3_BUCKET)
        except Exception:
            pass
