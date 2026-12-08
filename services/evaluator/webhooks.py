"""HMAC-SHA256 signed ATS webhook dispatch and replay-safe verification."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import httpx

from fde_interview import config
from fde_interview.models import Scorecard


def sign_webhook_payload(secret: str, timestamp: str, body_bytes: bytes) -> str:
    """Compute replay-safe HMAC-SHA256 signature over '<timestamp>.<body>'."""
    signed_content = f"{timestamp}.".encode("utf-8") + body_bytes
    digest = hmac.new(secret.encode("utf-8"), signed_content, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    secret: str,
    timestamp: str,
    body_bytes: bytes,
    signature_header: str,
    max_age_seconds: int = 300,
    now_epoch: int | None = None,
) -> bool:
    """Verify HMAC signature and reject stale timestamps to prevent replay attacks."""
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    current = now_epoch if now_epoch is not None else int(time.time())
    if abs(current - ts) > max_age_seconds:
        return False
    expected = sign_webhook_payload(secret, timestamp, body_bytes)
    return hmac.compare_digest(expected, signature_header.strip())


def build_ats_scorecard_payload(scorecard: Scorecard, external_ats_id: str = "") -> dict[str, Any]:
    return {
        "event": "interview.scored",
        "session_id": scorecard.session_id,
        "candidate_id": scorecard.candidate_id,
        "external_ats_id": external_ats_id,
        "rubric_version": scorecard.rubric_version,
        "model_version": scorecard.model_version,
        "overall_score": scorecard.overall_score,
        "recommendation": scorecard.recommendation.value,
        "integrity_advisories": scorecard.integrity_advisories,
        "competencies": [
            {
                "name": c.competency_name.value,
                "rating": c.rating,
                "confidence": c.confidence,
            }
            for c in scorecard.competencies
        ],
    }


async def dispatch_ats_scorecard_webhook(
    scorecard: Scorecard,
    external_ats_id: str = "",
) -> dict[str, Any]:
    """Send HMAC-signed scorecard event to ATS_WEBHOOK_URL if configured (fail-safe)."""
    if not config.ATS_WEBHOOK_URL:
        return {"dispatched": False, "reason": "ATS_WEBHOOK_URL not configured"}

    payload = build_ats_scorecard_payload(scorecard, external_ats_id=external_ats_id)
    body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ts = str(int(time.time()))
    headers = {
        "Content-Type": "application/json",
        "X-FDE-Event": "interview.scored",
        "X-FDE-Timestamp": ts,
    }
    if config.ATS_WEBHOOK_HMAC_SECRET:
        headers["X-FDE-Signature-256"] = sign_webhook_payload(
            config.ATS_WEBHOOK_HMAC_SECRET, ts, body_bytes
        )

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(config.ATS_WEBHOOK_URL, content=body_bytes, headers=headers)
        return {"dispatched": resp.status_code < 400, "status_code": resp.status_code}
    except Exception as exc:
        return {"dispatched": False, "error": str(exc)}
