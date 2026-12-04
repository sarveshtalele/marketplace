"""FastAPI dependency injection, cookie+CSRF / bearer auth, and capability guards."""

from __future__ import annotations

import hmac
import uuid
from collections.abc import Callable

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from marketplace.auth import (
    AuthenticatedPrincipal,
    authenticate_bearer_token,
    authenticate_session_cookie,
    hash_secret,
)
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.exceptions import PolicyDeniedError
from marketplace.infrastructure.db import get_db

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if not rid:
        rid = request.headers.get("X-Request-Id") or str(uuid.uuid4())
        request.state.request_id = rid
    return rid


def get_optional_principal(
    request: Request,
    db: Session = Depends(get_db),
    settings: MarketplaceSettings = Depends(get_settings),
) -> AuthenticatedPrincipal | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header[7:].strip()
        principal = authenticate_bearer_token(db, raw_token)
        if principal is None:
            raise PolicyDeniedError("Invalid or revoked bearer token", reason_code="deny_unauthenticated")
        return principal

    raw_session = request.cookies.get(settings.session_cookie_name)
    if not raw_session:
        return None
    principal = authenticate_session_cookie(db, raw_session)
    if principal is None:
        return None

    if request.method in MUTATING_METHODS:
        csrf_header = request.headers.get("X-CSRF-Token", "")
        if not csrf_header or not principal.csrf_token_hash:
            raise PolicyDeniedError("Missing CSRF token for cookie-authenticated write", reason_code="csrf_missing")
        if not hmac.compare_digest(hash_secret(csrf_header), principal.csrf_token_hash):
            raise PolicyDeniedError("Invalid CSRF token", reason_code="csrf_invalid")

    return principal


def require_principal(
    principal: AuthenticatedPrincipal | None = Depends(get_optional_principal),
) -> AuthenticatedPrincipal:
    if principal is None:
        raise PolicyDeniedError("Authentication required", reason_code="deny_unauthenticated")
    return principal


def require_capability(capability: str) -> Callable[[AuthenticatedPrincipal], AuthenticatedPrincipal]:
    def _dep(principal: AuthenticatedPrincipal = Depends(require_principal)) -> AuthenticatedPrincipal:
        if not principal.has_capability(capability):
            raise PolicyDeniedError(
                f"Role '{','.join(principal.roles)}' lacks required capability '{capability}'",
                reason_code="deny_missing_capability",
            )
        return principal

    return _dep
