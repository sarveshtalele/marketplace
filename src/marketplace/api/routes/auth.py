"""Auth, first-run bootstrap, personal tokens, OAuth clients, and MCP connection info routes."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.api.deps import get_optional_principal, get_request_id, require_principal
from marketplace.audit import record_admin_audit
from marketplace.auth import (
    ALL_SCOPES,
    AuthenticatedPrincipal,
    bootstrap_first_owner,
    create_access_token,
    create_web_session,
    is_setup_complete,
    register_oauth_client,
    revoke_web_session,
)
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.exceptions import NotFoundError, PolicyDeniedError
from marketplace.infrastructure.db import get_db, utcnow
from marketplace.infrastructure.models import AccessToken, OAuthClient

router = APIRouter(prefix="/api/v1", tags=["auth"])


class BootstrapRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=5, max_length=255)
    display_name: str = Field(min_length=2, max_length=128)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str


class CreateTokenRequest(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    scopes: list[str] = Field(default_factory=lambda: ["marketplace.read", "skill.read", "skill.download", "tool.invoke"])
    ttl_days: int = Field(default=30, ge=1, le=365)
    client_id: str | None = None


class CreateClientRequest(BaseModel):
    name: str = Field(min_length=2, max_length=128)
    scopes: list[str] = Field(default_factory=lambda: ["marketplace.read", "skill.read", "tool.invoke"])
    redirect_uris: list[str] = Field(default_factory=list)


def _set_auth_cookies(response: Response, *, raw_session: str, raw_csrf: str, settings: MarketplaceSettings) -> None:
    max_age = settings.session_ttl_hours * 3600
    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_session,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=max_age,
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=raw_csrf,
        httponly=False,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=max_age,
        path="/",
    )


def _principal_dict(p: AuthenticatedPrincipal) -> dict[str, Any]:
    return {
        "id": p.subject.id,
        "username": p.subject.username,
        "email": p.subject.email,
        "display_name": p.subject.display_name,
        "roles": p.roles,
        "group_ids": p.group_ids,
        "tenant_id": p.tenant_id,
        "status": p.subject.status,
    }


@router.get("/setup/status")
def setup_status(db: Session = Depends(get_db), settings: MarketplaceSettings = Depends(get_settings)) -> dict[str, Any]:
    return {
        "setup_complete": is_setup_complete(db),
        "auth_mode": settings.auth_mode,
        "env": settings.env,
    }


@router.post("/setup/bootstrap")
def setup_bootstrap(
    body: BootstrapRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    rid = get_request_id(request)
    owner = bootstrap_first_owner(
        db,
        username=body.username,
        email=body.email,
        display_name=body.display_name,
        password=body.password,
        request_id=rid,
    )
    raw_session, raw_csrf, principal = create_web_session(
        db,
        username=owner.username,
        password=body.password,
        user_agent=request.headers.get("User-Agent", ""),
        settings=settings,
    )
    db.commit()
    _set_auth_cookies(response, raw_session=raw_session, raw_csrf=raw_csrf, settings=settings)
    return {"user": _principal_dict(principal), "csrf_token": raw_csrf}


@router.post("/auth/login")
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    raw_session, raw_csrf, principal = create_web_session(
        db,
        username=body.username,
        password=body.password,
        user_agent=request.headers.get("User-Agent", ""),
        settings=settings,
    )
    db.commit()
    _set_auth_cookies(response, raw_session=raw_session, raw_csrf=raw_csrf, settings=settings)
    return {"user": _principal_dict(principal), "csrf_token": raw_csrf}


@router.post("/auth/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: MarketplaceSettings = Depends(get_settings),
    principal: AuthenticatedPrincipal | None = Depends(get_optional_principal),
) -> dict[str, Any]:
    raw_session = request.cookies.get(settings.session_cookie_name)
    revoke_web_session(db, raw_session)
    db.commit()
    response.delete_cookie(settings.session_cookie_name, path="/")
    response.delete_cookie(settings.csrf_cookie_name, path="/")
    return {"logged_out": True, "username": principal.subject.username if principal else None}


@router.get("/me")
def get_me(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    return {
        "user": _principal_dict(principal),
        "csrf_token": request.cookies.get(settings.csrf_cookie_name),
        "env": settings.env,
    }


@router.get("/tokens")
def list_my_tokens(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rows = list(
        db.scalars(
            select(AccessToken)
            .where(AccessToken.subject_id == principal.subject.id)
            .order_by(AccessToken.issued_at.desc())
        ).all()
    )
    return {
        "available_scopes": list(ALL_SCOPES),
        "tokens": [
            {
                "id": t.id,
                "jti": t.jti,
                "name": t.name,
                "client_id": t.client_id,
                "scopes": json.loads(t.scopes_json or "[]"),
                "audience": t.audience,
                "issued_at": t.issued_at.isoformat(),
                "expires_at": t.expires_at.isoformat(),
                "revoked_at": t.revoked_at.isoformat() if t.revoked_at else None,
                "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
            }
            for t in rows
        ],
    }


@router.post("/tokens")
def issue_my_token(
    body: CreateTokenRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rid = get_request_id(request)
    # Only admins may request marketplace.admin scope on a token
    if "marketplace.admin" in body.scopes and not principal.has_capability("entitlements.manage"):
        raise PolicyDeniedError("Only administrators can mint marketplace.admin scoped tokens", reason_code="deny_invalid_scope")
    raw_token, row = create_access_token(
        db,
        subject_id=principal.subject.id,
        name=body.name,
        scopes=body.scopes,
        ttl_days=body.ttl_days,
        client_id=body.client_id,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {
        "id": row.id,
        "jti": row.jti,
        "name": row.name,
        "token": raw_token,
        "note": "Save this token now. It will never be displayed again.",
        "expires_at": row.expires_at.isoformat(),
    }


@router.post("/tokens/{token_id}/revoke")
def revoke_my_token(
    token_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rid = get_request_id(request)
    row = db.get(AccessToken, token_id)
    if row is None:
        raise NotFoundError("Token not found")
    if row.subject_id != principal.subject.id and not principal.has_capability("users.manage"):
        raise PolicyDeniedError("Cannot revoke another user's token")
    row.revoked_at = utcnow()
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="token.revoked",
        target_type="access_token",
        target_id=row.jti,
        reason="Token revoked",
        request_id=rid,
    )
    db.commit()
    return {"revoked": True, "id": row.id}


@router.get("/oauth/clients")
def list_my_clients(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rows = list(
        db.scalars(select(OAuthClient).where(OAuthClient.subject_id == principal.subject.id)).all()
    )
    return {
        "clients": [
            {
                "id": c.id,
                "client_id": c.client_id,
                "name": c.name,
                "scopes": json.loads(c.allowed_scopes_json or "[]"),
                "status": c.status,
                "created_at": c.created_at.isoformat(),
            }
            for c in rows
        ]
    }


@router.post("/oauth/clients")
def create_my_client(
    body: CreateClientRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rid = get_request_id(request)
    client = register_oauth_client(
        db,
        subject_id=principal.subject.id,
        name=body.name,
        scopes=body.scopes,
        redirect_uris=body.redirect_uris,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {
        "id": client.id,
        "client_id": client.client_id,
        "name": client.name,
        "scopes": json.loads(client.allowed_scopes_json or "[]"),
    }


@router.get("/mcp/connection-info")
def mcp_connection_info(
    principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    url = settings.remote_mcp_url
    return {
        "endpoint_url": url,
        "transport": "streamable-http",
        "protocol_target": "2026-07-28",
        "auth_mode": settings.auth_mode,
        "protected_resource_metadata_url": url.replace("/mcp", "/.well-known/oauth-protected-resource"),
        "subject": principal.subject.username,
        "client_configs": {
            "claude_code": {
                "mcpServers": {
                    "agent-skills-marketplace": {
                        "type": "http",
                        "url": url,
                        "headers": {"Authorization": "Bearer <YOUR_MKT_TOKEN>"},
                    }
                }
            },
            "vscode_copilot": {
                "servers": {
                    "agent-skills-marketplace": {
                        "type": "http",
                        "url": url,
                        "headers": {"Authorization": "Bearer ${input:marketplace_token}"},
                    }
                }
            },
            "claude_desktop": {
                "mcpServers": {
                    "agent-skills-marketplace": {
                        "command": "npx",
                        "args": ["-y", "mcp-remote", url, "--header", "Authorization:Bearer <YOUR_MKT_TOKEN>"],
                    }
                }
            },
        },
        "local_installer_command": f"uv run agent-skills install --api-url {settings.public_base_url} --ticket <ONE_TIME_TICKET> --dest ~/.claude/skills",
    }
