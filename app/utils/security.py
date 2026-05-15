"""HMAC verification for inbound webhooks. Each source has its own scheme."""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Final

# Slack: signature over "v0:{ts}:{raw_body}" with the signing secret.
SLACK_VERSION: Final = "v0"
SLACK_MAX_AGE_S: Final = 60 * 5  # reject older requests to prevent replay


def verify_slack_signature(
    *,
    signing_secret: str,
    timestamp: str,
    raw_body: bytes,
    provided_signature: str,
) -> bool:
    if not signing_secret or not timestamp or not provided_signature:
        return False
    try:
        if abs(time.time() - int(timestamp)) > SLACK_MAX_AGE_S:
            return False
    except ValueError:
        return False
    basestring = f"{SLACK_VERSION}:{timestamp}:".encode() + raw_body
    digest = hmac.new(signing_secret.encode(), basestring, hashlib.sha256).hexdigest()
    expected = f"{SLACK_VERSION}={digest}"
    return hmac.compare_digest(expected, provided_signature)


def verify_github_signature(
    *,
    webhook_secret: str,
    raw_body: bytes,
    provided_signature: str | None,
) -> bool:
    """GitHub: X-Hub-Signature-256 header, sha256= prefix."""
    if not webhook_secret or not provided_signature:
        return False
    if not provided_signature.startswith("sha256="):
        return False
    digest = hmac.new(webhook_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    expected = f"sha256={digest}"
    return hmac.compare_digest(expected, provided_signature)


def verify_linear_signature(
    *,
    webhook_secret: str,
    raw_body: bytes,
    provided_signature: str | None,
) -> bool:
    """Linear: Linear-Signature header, sha256 hex of raw body (no prefix)."""
    if not webhook_secret or not provided_signature:
        return False
    digest = hmac.new(webhook_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, provided_signature)


def verify_call_service_signature(
    *,
    webhook_secret: str,
    raw_body: bytes,
    provided_signature: str | None,
) -> bool:
    """call-service convention: sha256 HMAC hex of raw body in X-Ruh-Signature."""
    if not webhook_secret or not provided_signature:
        return False
    digest = hmac.new(webhook_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, provided_signature)
