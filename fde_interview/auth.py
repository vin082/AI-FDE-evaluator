"""Authentication helpers for scoped candidate JWTs and IAP/OIDC internal staff access."""

from __future__ import annotations

import base64
import hmac
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from fastapi import Header, HTTPException, Query, status

from fde_interview import config


def create_candidate_token(session_id: str, candidate_id: str) -> tuple[str, str]:
    """Create a session-scoped JWT and return (token, jti)."""
    now = datetime.now(timezone.utc)
    jti = str(uuid4())
    payload = {
        "sub": candidate_id,
        "session_id": session_id,
        "jti": jti,
        "scope": "candidate:interview",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=config.CANDIDATE_TOKEN_TTL_HOURS)).timestamp()),
    }
    token = jwt.encode(payload, config.JWT_SECRET, algorithm=config.JWT_ALGORITHM)
    return token, jti


def verify_candidate_token(token: str, expected_session_id: str) -> dict:
    """Validate candidate JWT and verify it is scoped to expected_session_id."""
    try:
        payload = jwt.decode(token, config.JWT_SECRET, algorithms=[config.JWT_ALGORITHM])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired candidate token: {exc}",
        ) from exc

    if payload.get("scope") != "candidate:interview" or payload.get("session_id") != expected_session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Token is not authorized for this interview session.",
        )
    return payload


def extract_candidate_token(
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> str:
    """Support Bearer header or ?token= query parameter for SSE / magic links."""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    if token:
        return token.strip()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing candidate session token.",
    )


def verify_staff_identity(
    x_goog_authenticated_user_email: str | None = Header(default=None),
    x_staff_email: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> str:
    """Verify internal recruiter/hiring-manager identity via IAP, Secret Manager token, or dev bypass."""
    if x_goog_authenticated_user_email:
        raw_email = x_goog_authenticated_user_email
        if ":" in raw_email:
            raw_email = raw_email.split(":", 1)[1]
        email = raw_email.strip().lower()
        if config.ALLOWED_STAFF_EMAILS and email not in config.ALLOWED_STAFF_EMAILS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Staff user is not authorized for hiring console.",
            )
        return email

    if config.ADMIN_ACCESS_TOKEN:
        if x_admin_token and hmac.compare_digest(x_admin_token.strip(), config.ADMIN_ACCESS_TOKEN):
            return (x_staff_email or "admin@cloud-run").strip().lower()

        if authorization:
            scheme, _, value = authorization.partition(" ")
            scheme_l = scheme.lower()
            if scheme_l == "bearer" and hmac.compare_digest(value.strip(), config.ADMIN_ACCESS_TOKEN):
                return (x_staff_email or "admin@cloud-run").strip().lower()
            if scheme_l == "basic":
                try:
                    decoded = base64.b64decode(value.strip()).decode("utf-8")
                    username, _, password = decoded.partition(":")
                    if hmac.compare_digest(password.strip(), config.ADMIN_ACCESS_TOKEN):
                        return (username.strip() or "admin@cloud-run").lower()
                except Exception:
                    pass

        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin authentication required.",
            headers={"WWW-Authenticate": 'Basic realm="AI FDE Admin Console"'},
        )

    if config.ADMIN_BYPASS_DEV_AUTH:
        if x_staff_email:
            email = x_staff_email.strip().lower()
            if config.ALLOWED_STAFF_EMAILS and email not in config.ALLOWED_STAFF_EMAILS:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Staff user is not authorized for hiring console.",
                )
            return email
        return "dev-hiring-manager@company.local"

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing staff authentication.",
    )
