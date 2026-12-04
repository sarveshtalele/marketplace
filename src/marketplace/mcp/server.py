"""Streamable HTTP Remote MCP Service with central PDP enforcement and full execution audit."""

from __future__ import annotations

import argparse
import json
import time
import uuid
from pathlib import Path
from typing import Any

import mcp.types as types
import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken as McpSdkAccessToken
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.server import ServerRequestContext
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from marketplace.audit import record_mcp_execution
from marketplace.auth import AuthenticatedPrincipal, authenticate_bearer_token, ensure_seed_defaults
from marketplace.catalogue.hashing import list_bundle_files
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.enums import ActionName, ArtifactType
from marketplace.domain.exceptions import MarketplaceError, PolicyDeniedError
from marketplace.downloads import issue_download_ticket
from marketplace.infrastructure.db import DatabaseManager, get_db_manager, utcnow
from marketplace.infrastructure.models import (
    Artifact,
    ArtifactRevision,
    Entitlement,
    PluginToolSnapshot,
    ToolContract,
)
from marketplace.plugins import invoke_plugin_tool_proxy
from marketplace.policy import evaluate_policy
from marketplace.tools import execute_governed_tool

PLATFORM_TOOL_DEFS: list[dict[str, Any]] = [
    {
        "name": "marketplace.search",
        "description": "Search discoverable skills, tools, plugins, and MCP servers allowed by your policy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "artifact_type": {"type": "string", "enum": ["skill", "tool", "plugin", "mcp_server"]},
            },
        },
    },
    {
        "name": "marketplace.describe",
        "description": "Inspect metadata for a specific discoverable marketplace artifact.",
        "inputSchema": {
            "type": "object",
            "required": ["artifact_type", "artifact_id"],
            "properties": {
                "artifact_type": {"type": "string", "enum": ["skill", "tool", "plugin", "mcp_server"]},
                "artifact_id": {"type": "string"},
            },
        },
    },
    {
        "name": "marketplace.my_access",
        "description": "List your effective grants and denial reasons across marketplace artifacts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "skills.read_instructions",
        "description": "Read a granted skill's SKILL.md instructions.",
        "inputSchema": {
            "type": "object",
            "required": ["skill_id"],
            "properties": {"skill_id": {"type": "string"}},
        },
    },
    {
        "name": "skills.list_resources",
        "description": "List files inside a granted skill's immutable bundle.",
        "inputSchema": {
            "type": "object",
            "required": ["skill_id"],
            "properties": {"skill_id": {"type": "string"}},
        },
    },
    {
        "name": "skills.read_resource",
        "description": "Read a specific resource file inside a granted skill's immutable bundle.",
        "inputSchema": {
            "type": "object",
            "required": ["skill_id", "path"],
            "properties": {
                "skill_id": {"type": "string"},
                "path": {"type": "string"},
            },
        },
    },
    {
        "name": "skills.request_download",
        "description": "Create a short-lived single-use download ticket for local CLI installation (never writes local disk).",
        "inputSchema": {
            "type": "object",
            "required": ["skill_id"],
            "properties": {"skill_id": {"type": "string"}},
        },
    },
]

PLATFORM_TOOL_NAMES = {t["name"] for t in PLATFORM_TOOL_DEFS}


class MarketplaceTokenVerifier(TokenVerifier):
    """Verifies personal/OAuth bearer tokens against the marketplace DB."""

    def __init__(self, db_manager: DatabaseManager, expected_audience: str = "agent-skills-mcp") -> None:
        self.db_manager = db_manager
        self.expected_audience = expected_audience

    async def verify_token(self, token: str) -> McpSdkAccessToken | None:
        with self.db_manager.session_scope() as db:
            principal = authenticate_bearer_token(db, token, expected_audience=self.expected_audience)
            if principal is None:
                return None
            return McpSdkAccessToken(
                token=token,
                client_id=principal.client_id,
                scopes=principal.scopes,
                subject=principal.subject.id,
                resource=self.expected_audience,
                claims={"username": principal.subject.username, "roles": principal.roles},
            )


class RejectQueryTokenMiddleware(BaseHTTPMiddleware):
    """Per Section 6.4: bearer tokens must use Authorization header, never query parameters."""

    async def dispatch(self, request: Request, call_next: Any) -> Any:
        if "token" in request.query_params or "access_token" in request.query_params:
            return JSONResponse(
                {"error": "invalid_request", "detail": "Tokens in query parameters are forbidden; use Authorization header"},
                status_code=401,
            )
        return await call_next(request)


def _resolve_principal(db: Session, settings: MarketplaceSettings) -> AuthenticatedPrincipal | None:
    sdk_token = get_access_token()
    if sdk_token is None:
        return None
    return authenticate_bearer_token(db, sdk_token.token, expected_audience="agent-skills-mcp")


def _safe_bundle_file(bundle_dir: Path, rel_path: str) -> Path:
    root = bundle_dir.resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.is_symlink():
        raise PolicyDeniedError("Requested resource path is invalid or outside bundle", reason_code="invalid_resource_path")
    return target


def execute_mcp_tool_call(
    db: Session,
    *,
    principal: AuthenticatedPrincipal | None,
    tool_name: str,
    arguments: dict[str, Any],
    settings: MarketplaceSettings,
    trace_id: str | None = None,
    request_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Core MCP tool invocation pipeline (used by Streamable HTTP Server and direct contract tests)."""
    started_at = utcnow()
    t0 = time.monotonic()
    tid = trace_id or str(uuid.uuid4())
    rid = request_id or str(uuid.uuid4())
    subject_id = principal.subject.id if principal else "anonymous"
    client_id = principal.client_id if principal else "unknown"

    def log_and_return(
        *,
        payload: dict[str, Any],
        is_error: bool,
        decision: str,
        reason: str,
        outcome: str,
        error_code: str = "",
        artifact_type: str = "",
        artifact_id: str = "",
        revision_id: str = "",
    ) -> tuple[dict[str, Any], bool]:
        duration_ms = int((time.monotonic() - t0) * 1000)
        encoded = json.dumps(payload, default=str).encode("utf-8")
        record_mcp_execution(
            db,
            subject_id=subject_id,
            client_id=client_id,
            mcp_method="tools/call",
            artifact_type=artifact_type,
            artifact_id=artifact_id,
            artifact_revision_id=revision_id,
            tool_id=tool_name,
            trace_id=tid,
            request_id=rid,
            policy_decision=decision,
            policy_reason=reason,
            outcome=outcome,
            error_code=error_code,
            started_at=started_at,
            duration_ms=duration_ms,
            input_payload=arguments,
            output_bytes=len(encoded),
            artifact_pointer=f"{artifact_type}:{artifact_id}" if artifact_id else "",
            environment=settings.env,
        )
        db.flush()
        return payload, is_error

    if principal is None:
        return log_and_return(
            payload={"error": "unauthenticated", "reason_code": "deny_unauthenticated"},
            is_error=True,
            decision="deny",
            reason="deny_unauthenticated",
            outcome="denied",
            error_code="deny_unauthenticated",
        )

    # 1. Platform tools
    if tool_name == "marketplace.search":
        q = str(arguments.get("query") or "").strip().lower()
        atype = arguments.get("artifact_type")
        stmt = select(Artifact)
        if atype:
            stmt = stmt.where(Artifact.artifact_type == atype)
        items: list[dict[str, Any]] = []
        for art in db.scalars(stmt.order_by(Artifact.id)).all():
            dec = evaluate_policy(
                db,
                principal=principal,
                resource_type=art.artifact_type,
                resource_id=art.id,
                action=ActionName.DISCOVER,
                environment=settings.env,
            )
            if not dec.allowed:
                continue
            if q and q not in art.id.lower() and q not in art.display_name.lower() and q not in art.description.lower():
                continue
            rev = db.get(ArtifactRevision, art.current_revision_id) if art.current_revision_id else None
            items.append(
                {
                    "id": art.id,
                    "type": art.artifact_type,
                    "display_name": art.display_name,
                    "version": rev.version if rev else None,
                    "execution_mode": art.execution_mode,
                    "risk": art.risk_level,
                }
            )
        return log_and_return(
            payload={"items": items, "count": len(items), "trace_id": tid},
            is_error=False,
            decision="allow",
            reason="allow_platform_search",
            outcome="success",
        )

    if tool_name == "marketplace.describe":
        atype = str(arguments.get("artifact_type") or "")
        aid = str(arguments.get("artifact_id") or "")
        dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=atype,
            resource_id=aid,
            action=ActionName.DISCOVER,
            environment=settings.env,
        )
        if not dec.allowed:
            return log_and_return(
                payload={"error": "access_denied", "reason_code": dec.reason_code.value, "detail": dec.reason_detail},
                is_error=True,
                decision="deny",
                reason=dec.reason_code.value,
                outcome="denied",
                error_code=dec.reason_code.value,
                artifact_type=atype,
                artifact_id=aid,
            )
        desc_art = db.get(Artifact, aid)
        rev = db.get(ArtifactRevision, desc_art.current_revision_id) if desc_art and desc_art.current_revision_id else None
        return log_and_return(
            payload={
                "id": desc_art.id if desc_art else aid,
                "type": atype,
                "display_name": desc_art.display_name if desc_art else aid,
                "description": desc_art.description if desc_art else "",
                "version": rev.version if rev else None,
                "bundle_sha256": rev.bundle_sha256 if rev else None,
                "execution_mode": desc_art.execution_mode if desc_art else None,
                "risk": desc_art.risk_level if desc_art else None,
                "trace_id": tid,
            },
            is_error=False,
            decision="allow",
            reason=dec.reason_code.value,
            outcome="success",
            artifact_type=atype,
            artifact_id=aid,
            revision_id=rev.id if rev else "",
        )

    if tool_name == "marketplace.my_access":
        grants = list(db.scalars(select(Entitlement).where(Entitlement.revoked_at.is_(None))).all())
        visible = []
        for g in grants:
            if (
                (g.subject_type == "user" and g.subject_id == principal.subject.id)
                or (g.subject_type == "group" and g.subject_id in principal.group_ids)
                or (g.subject_type == "role" and g.subject_id in principal.roles)
            ):
                visible.append(
                    {
                        "resource_type": g.resource_type,
                        "resource_id": g.resource_id,
                        "action": g.action,
                        "effect": g.effect,
                        "source": g.subject_type,
                        "environment": g.environment,
                    }
                )
        return log_and_return(
            payload={"subject": principal.subject.username, "roles": principal.roles, "grants": visible, "trace_id": tid},
            is_error=False,
            decision="allow",
            reason="allow_self_inspection",
            outcome="success",
        )

    if tool_name in {"skills.read_instructions", "skills.list_resources", "skills.read_resource"}:
        skill_id = str(arguments.get("skill_id") or "")
        dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=ArtifactType.SKILL.value,
            resource_id=skill_id,
            action=ActionName.READ,
            environment=settings.env,
        )
        if not dec.allowed:
            return log_and_return(
                payload={"error": "access_denied", "reason_code": dec.reason_code.value, "detail": dec.reason_detail},
                is_error=True,
                decision="deny",
                reason=dec.reason_code.value,
                outcome="denied",
                error_code=dec.reason_code.value,
                artifact_type="skill",
                artifact_id=skill_id,
            )
        skill_art = db.get(Artifact, skill_id)
        rev = db.get(ArtifactRevision, skill_art.current_revision_id) if skill_art and skill_art.current_revision_id else None
        if rev is None or not rev.bundle_rel_path:
            return log_and_return(
                payload={"error": "not_found", "detail": f"No published bundle for skill '{skill_id}'"},
                is_error=True,
                decision="allow",
                reason=dec.reason_code.value,
                outcome="error",
                error_code="bundle_missing",
                artifact_type="skill",
                artifact_id=skill_id,
            )
        bundle_dir = settings.bundle_dir / rev.bundle_rel_path
        if tool_name == "skills.read_instructions":
            skill_md = _safe_bundle_file(bundle_dir, "SKILL.md")
            return log_and_return(
                payload={"skill_id": skill_id, "version": rev.version, "content": skill_md.read_text(encoding="utf-8")},
                is_error=False,
                decision="allow",
                reason=dec.reason_code.value,
                outcome="success",
                artifact_type="skill",
                artifact_id=skill_id,
                revision_id=rev.id,
            )
        if tool_name == "skills.list_resources":
            files = list_bundle_files(bundle_dir)
            return log_and_return(
                payload={"skill_id": skill_id, "version": rev.version, "files": files},
                is_error=False,
                decision="allow",
                reason=dec.reason_code.value,
                outcome="success",
                artifact_type="skill",
                artifact_id=skill_id,
                revision_id=rev.id,
            )
        rel_path = str(arguments.get("path") or "")
        try:
            target = _safe_bundle_file(bundle_dir, rel_path)
            content = target.read_text(encoding="utf-8", errors="replace")
        except MarketplaceError as exc:
            return log_and_return(
                payload={"error": exc.code, "detail": str(exc)},
                is_error=True,
                decision="deny",
                reason=exc.code,
                outcome="denied",
                error_code=exc.code,
                artifact_type="skill",
                artifact_id=skill_id,
                revision_id=rev.id,
            )
        return log_and_return(
            payload={"skill_id": skill_id, "path": rel_path, "content": content},
            is_error=False,
            decision="allow",
            reason=dec.reason_code.value,
            outcome="success",
            artifact_type="skill",
            artifact_id=skill_id,
            revision_id=rev.id,
        )

    if tool_name == "skills.request_download":
        skill_id = str(arguments.get("skill_id") or "")
        try:
            raw_ticket, ticket_row, rev = issue_download_ticket(
                db,
                principal=principal,
                skill_id=skill_id,
                ttl_seconds=settings.download_ticket_ttl_seconds,
                environment=settings.env,
                request_id=rid,
            )
        except PolicyDeniedError as exc:
            return log_and_return(
                payload={"error": "access_denied", "reason_code": exc.reason_code, "detail": str(exc)},
                is_error=True,
                decision="deny",
                reason=exc.reason_code,
                outcome="denied",
                error_code=exc.reason_code,
                artifact_type="skill",
                artifact_id=skill_id,
            )
        return log_and_return(
            payload={
                "skill_id": skill_id,
                "version": rev.version,
                "bundle_sha256": rev.bundle_sha256,
                "ticket": raw_ticket,
                "expires_at": ticket_row.expires_at.isoformat(),
                "install_command": f"agent-skills install --ticket {raw_ticket} --dest ~/.claude/skills",
            },
            is_error=False,
            decision="allow",
            reason="allow_download_ticket",
            outcome="success",
            artifact_type="skill",
            artifact_id=skill_id,
            revision_id=rev.id,
        )

    # 2. Governed Tool Contract OR Approved Plugin Tool Snapshot — ALWAYS re-evaluate PDP!
    dec = evaluate_policy(
        db,
        principal=principal,
        resource_type=ArtifactType.TOOL.value,
        resource_id=tool_name,
        action=ActionName.INVOKE,
        environment=settings.env,
    )
    if not dec.allowed:
        return log_and_return(
            payload={"error": "access_denied", "reason_code": dec.reason_code.value, "detail": dec.reason_detail},
            is_error=True,
            decision="deny",
            reason=dec.reason_code.value,
            outcome="denied",
            error_code=dec.reason_code.value,
            artifact_type="tool",
            artifact_id=tool_name,
        )

    tool_art = db.get(Artifact, tool_name)
    rev_id = tool_art.current_revision_id or "" if tool_art else ""
    try:
        contract = db.scalar(select(ToolContract).where(ToolContract.artifact_id == tool_name))
        if contract is not None:
            result, _out_bytes = execute_governed_tool(
                db,
                tool_id=tool_name,
                arguments=arguments,
                subject_id=principal.subject.id,
            )
        else:
            snap = db.scalar(select(PluginToolSnapshot).where(PluginToolSnapshot.normalized_tool_id == tool_name))
            if snap is None:
                raise PolicyDeniedError(f"Tool '{tool_name}' has no executable handler", reason_code="deny_artifact_not_found")
            result = invoke_plugin_tool_proxy(
                db,
                plugin_id=snap.plugin_artifact_id,
                upstream_tool_name=snap.upstream_tool_name,
                arguments=arguments,
            )
        return log_and_return(
            payload=result,
            is_error=False,
            decision="allow",
            reason=dec.reason_code.value,
            outcome="success",
            artifact_type="tool",
            artifact_id=tool_name,
            revision_id=rev_id,
        )
    except MarketplaceError as exc:
        return log_and_return(
            payload={"error": exc.code, "detail": str(exc)},
            is_error=True,
            decision="allow",
            reason=dec.reason_code.value,
            outcome="error",
            error_code=exc.code,
            artifact_type="tool",
            artifact_id=tool_name,
            revision_id=rev_id,
        )


def list_visible_tools_for_principal(
    db: Session,
    *,
    principal: AuthenticatedPrincipal | None,
    environment: str = "local",
) -> list[types.Tool]:
    if principal is None:
        return []
    tools: list[types.Tool] = [
        types.Tool(
            name=t["name"],
            description=t["description"],
            input_schema=t["inputSchema"],
        )
        for t in PLATFORM_TOOL_DEFS
    ]

    contracts = list(db.scalars(select(ToolContract).order_by(ToolContract.artifact_id)).all())
    for contract in contracts:
        art = db.get(Artifact, contract.artifact_id)
        if art is None:
            continue
        dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=ArtifactType.TOOL.value,
            resource_id=art.id,
            action=ActionName.INVOKE,
            environment=environment,
        )
        if not dec.allowed:
            continue
        tools.append(
            types.Tool(
                name=art.id,
                description=art.description or art.display_name,
                input_schema=json.loads(contract.input_schema_json or '{"type": "object"}'),
            )
        )

    snapshots = list(
        db.scalars(select(PluginToolSnapshot).where(PluginToolSnapshot.approved.is_(True))).all()
    )
    for snap in snapshots:
        dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=ArtifactType.TOOL.value,
            resource_id=snap.normalized_tool_id,
            action=ActionName.INVOKE,
            environment=environment,
        )
        if not dec.allowed:
            continue
        tools.append(
            types.Tool(
                name=snap.normalized_tool_id,
                description=snap.description or snap.upstream_tool_name,
                input_schema=json.loads(snap.input_schema_json or '{"type": "object"}'),
            )
        )
    return tools


def build_mcp_server(settings: MarketplaceSettings | None = None, db_manager: DatabaseManager | None = None) -> Server:
    cfg = settings or get_settings()
    dbm = db_manager or get_db_manager()

    async def on_list_tools(
        _ctx: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        with dbm.session_scope() as db:
            principal = _resolve_principal(db, cfg)
            tools = list_visible_tools_for_principal(db, principal=principal, environment=cfg.env)
            return types.ListToolsResult(tools=tools)

    async def on_call_tool(
        _ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        with dbm.session_scope() as db:
            principal = _resolve_principal(db, cfg)
            payload, is_error = execute_mcp_tool_call(
                db,
                principal=principal,
                tool_name=params.name,
                arguments=dict(params.arguments or {}),
                settings=cfg,
            )
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=json.dumps(payload, indent=2, default=str))],
                structured_content=payload,
                is_error=is_error,
            )

    async def on_list_resources(
        _ctx: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListResourcesResult:
        resources: list[types.Resource] = []
        with dbm.session_scope() as db:
            principal = _resolve_principal(db, cfg)
            if principal is None:
                return types.ListResourcesResult(resources=[])
            skills = list(db.scalars(select(Artifact).where(Artifact.artifact_type == "skill")).all())
            for skill in skills:
                dec = evaluate_policy(
                    db,
                    principal=principal,
                    resource_type=ArtifactType.SKILL.value,
                    resource_id=skill.id,
                    action=ActionName.READ,
                    environment=cfg.env,
                )
                if not dec.allowed:
                    continue
                resources.append(
                    types.Resource(
                        name=skill.id,
                        title=skill.display_name,
                        uri=f"skill://{skill.id}/SKILL.md",
                        description=skill.description,
                        mime_type="text/markdown",
                    )
                )
        return types.ListResourcesResult(resources=resources)

    async def on_read_resource(
        _ctx: ServerRequestContext[Any], params: types.ReadResourceRequestParams
    ) -> types.ReadResourceResult:
        uri_str = str(params.uri)
        if not uri_str.startswith("skill://"):
            raise PolicyDeniedError("Unsupported resource URI scheme", reason_code="invalid_resource_uri")
        rest = uri_str.removeprefix("skill://")
        parts = rest.split("/", 1)
        skill_id = parts[0]
        rel_path = parts[1] if len(parts) > 1 else "SKILL.md"
        with dbm.session_scope() as db:
            principal = _resolve_principal(db, cfg)
            payload, is_error = execute_mcp_tool_call(
                db,
                principal=principal,
                tool_name="skills.read_resource",
                arguments={"skill_id": skill_id, "path": rel_path},
                settings=cfg,
            )
            if is_error:
                raise PolicyDeniedError(str(payload.get("detail") or payload), reason_code=str(payload.get("reason_code", "deny_default_no_grant")))
            return types.ReadResourceResult(
                contents=[
                    types.TextResourceContents(uri=uri_str, mime_type="text/markdown", text=str(payload["content"]))
                ]
            )

    return Server(
        "agent-skills-mcp",
        version="0.1.0",
        instructions="Governed Agent Skills Marketplace Remote MCP Server",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        on_list_resources=on_list_resources,
        on_read_resource=on_read_resource,
    )


def build_mcp_asgi_app(
    settings: MarketplaceSettings | None = None,
    db_manager: DatabaseManager | None = None,
    *,
    stateless_http: bool = True,
) -> Any:
    cfg = settings or get_settings()
    dbm = db_manager or get_db_manager()
    dbm.create_all()
    with dbm.session_scope() as db:
        ensure_seed_defaults(db)

    server = build_mcp_server(cfg, dbm)
    verifier = MarketplaceTokenVerifier(dbm)

    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok", "service": "remote-mcp", "env": cfg.env})

    async def readyz(_request: Request) -> JSONResponse:
        ready = dbm.check_ready()
        return JSONResponse({"status": "ready" if ready else "degraded", "database": ready})

    auth_settings = AuthSettings(
        issuer_url=AnyHttpUrl(cfg.public_base_url),
        resource_server_url=AnyHttpUrl(cfg.remote_mcp_url),
        required_scopes=["marketplace.read"],
        validate_token_resource=False,
    )
    security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=cfg.allowed_hosts_list,
    )
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=stateless_http,
        transport_security=security,
        auth=auth_settings,
        token_verifier=verifier,
        custom_starlette_routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Route("/readyz", readyz, methods=["GET"]),
        ],
    )
    app.add_middleware(RejectQueryTokenMiddleware)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Governed Remote MCP Server")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    cfg = get_settings()
    host = args.host or cfg.remote_mcp_host
    port = args.port or cfg.remote_mcp_port
    uvicorn.run(build_mcp_asgi_app(cfg), host=host, port=port)


if __name__ == "__main__":
    main()
