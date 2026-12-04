"""Marketplace discovery, artifact details, version diffing, entitlements, and downloads."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.api.deps import get_request_id, require_principal
from marketplace.audit import record_admin_audit
from marketplace.auth import AuthenticatedPrincipal
from marketplace.catalogue import diff_revisions, list_bundle_files
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.enums import ActionName, ArtifactType
from marketplace.domain.exceptions import NotFoundError, PolicyDeniedError
from marketplace.downloads import issue_download_ticket, redeem_download_ticket
from marketplace.infrastructure.db import get_db, utcnow
from marketplace.infrastructure.models import (
    AccessRequest,
    Artifact,
    ArtifactRelation,
    ArtifactRevision,
    Entitlement,
    PluginConnection,
    PluginToolSnapshot,
    SecurityFinding,
    SecurityScan,
    ToolContract,
)
from marketplace.policy import evaluate_policy

router = APIRouter(prefix="/api/v1", tags=["catalogue"])


class AccessRequestCreate(BaseModel):
    resource_type: str
    resource_id: str
    action: str
    environment: str = "local"
    reason: str = Field(min_length=5, max_length=1000)
    duration_hours: int = Field(default=168, ge=1, le=8760)


class TicketCreateRequest(BaseModel):
    skill_id: str


class TicketRedeemRequest(BaseModel):
    ticket: str


@router.get("/catalogue")
def list_catalogue(
    type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    category: str | None = Query(default=None),
    risk: str | None = Query(default=None),
    include_drafts: bool = Query(default=False),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    can_view_drafts = include_drafts and (
        principal.has_capability("catalogue.manage")
        or principal.has_capability("catalogue.read_metadata")
        or principal.has_capability("releases.review")
        or principal.has_capability("entitlements.manage")
    )

    stmt = select(Artifact).order_by(Artifact.artifact_type, Artifact.id)
    if type:
        stmt = stmt.where(Artifact.artifact_type == type)
    if category:
        stmt = stmt.where(Artifact.category == category)
    if risk:
        stmt = stmt.where(Artifact.risk_level == risk)

    items: list[dict[str, Any]] = []
    q_lower = q.strip().lower() if q else ""

    for art in db.scalars(stmt).all():
        if q_lower and (
            q_lower not in art.id.lower()
            and q_lower not in art.display_name.lower()
            and q_lower not in art.description.lower()
        ):
            continue

        rev = db.get(ArtifactRevision, art.current_revision_id) if art.current_revision_id else None
        discover_dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=art.artifact_type,
            resource_id=art.id,
            action=ActionName.DISCOVER,
            environment=settings.env,
            allow_unpublished_metadata=can_view_drafts,
        )
        if not discover_dec.allowed and not can_view_drafts:
            continue

        primary_action = (
            ActionName.INVOKE
            if art.artifact_type == ArtifactType.TOOL.value
            else ActionName.CONNECT
            if art.artifact_type in {ArtifactType.PLUGIN.value, ArtifactType.MCP_SERVER.value}
            else ActionName.READ
        )
        use_dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=art.artifact_type,
            resource_id=art.id,
            action=primary_action,
            environment=settings.env,
        )
        dl_dec = (
            evaluate_policy(
                db,
                principal=principal,
                resource_type=art.artifact_type,
                resource_id=art.id,
                action=ActionName.DOWNLOAD,
                environment=settings.env,
            )
            if art.artifact_type == ArtifactType.SKILL.value
            else None
        )

        items.append(
            {
                "id": art.id,
                "artifact_type": art.artifact_type,
                "display_name": art.display_name,
                "category": art.category,
                "owner_team": art.owner_team,
                "description": art.description,
                "risk_level": art.risk_level,
                "data_classification": art.data_classification,
                "execution_mode": art.execution_mode,
                "global_enabled": art.global_enabled,
                "global_mcp_enabled": art.global_mcp_enabled,
                "global_download_enabled": art.global_download_enabled,
                "current_revision": {
                    "id": rev.id,
                    "version": rev.version,
                    "revision_number": rev.revision_number,
                    "lifecycle_state": rev.lifecycle_state,
                    "source_commit": rev.source_commit,
                    "bundle_sha256": rev.bundle_sha256,
                }
                if rev
                else None,
                "access": {
                    "discover": discover_dec.allowed,
                    "use_or_invoke": use_dec.allowed,
                    "use_reason": use_dec.reason_code.value,
                    "download": dl_dec.allowed if dl_dec else False,
                    "download_reason": dl_dec.reason_code.value if dl_dec else None,
                },
            }
        )

    return {"items": items, "count": len(items)}


@router.get("/catalogue/{artifact_type}/{artifact_id}")
def get_artifact_detail(
    artifact_type: str,
    artifact_id: str,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    art = db.get(Artifact, artifact_id)
    if art is None or art.artifact_type != artifact_type:
        raise NotFoundError(f"{artifact_type} '{artifact_id}' not found")

    is_admin_viewer = (
        principal.has_capability("catalogue.manage")
        or principal.has_capability("catalogue.read_metadata")
        or principal.has_capability("releases.review")
        or principal.has_capability("entitlements.manage")
    )
    discover_dec = evaluate_policy(
        db,
        principal=principal,
        resource_type=artifact_type,
        resource_id=artifact_id,
        action=ActionName.DISCOVER,
        environment=settings.env,
        allow_unpublished_metadata=is_admin_viewer,
    )
    if not discover_dec.allowed and not is_admin_viewer:
        raise PolicyDeniedError(discover_dec.reason_detail, reason_code=discover_dec.reason_code.value)

    revisions = list(
        db.scalars(
            select(ArtifactRevision)
            .where(ArtifactRevision.artifact_id == artifact_id)
            .order_by(ArtifactRevision.revision_number.desc())
        ).all()
    )
    current_rev = db.get(ArtifactRevision, art.current_revision_id) if art.current_revision_id else None

    effective_actions: dict[str, Any] = {}
    check_actions = (
        [ActionName.DISCOVER, ActionName.READ, ActionName.DOWNLOAD, ActionName.INSTALL, ActionName.UPDATE]
        if artifact_type == "skill"
        else [ActionName.DISCOVER, ActionName.INVOKE]
        if artifact_type == "tool"
        else [ActionName.DISCOVER, ActionName.CONNECT, ActionName.INVOKE]
        if artifact_type == "plugin"
        else [ActionName.DISCOVER, ActionName.CONNECT, ActionName.HEALTH_READ]
    )
    for act in check_actions:
        dec = evaluate_policy(
            db,
            principal=principal,
            resource_type=artifact_type,
            resource_id=artifact_id,
            action=act,
            environment=settings.env,
        )
        effective_actions[act.value] = {
            "allowed": dec.allowed,
            "reason_code": dec.reason_code.value,
            "reason_detail": dec.reason_detail,
            "grant_source": dec.grant_source,
        }

    skill_md_content: str | None = None
    bundle_files: list[dict[str, Any]] = []
    can_read_pkg = effective_actions.get("read", {}).get("allowed") or is_admin_viewer
    if artifact_type == "skill" and current_rev and current_rev.bundle_rel_path and can_read_pkg:
        bdir = settings.bundle_dir / current_rev.bundle_rel_path
        bundle_files = list_bundle_files(bdir)
        md_path = bdir / "SKILL.md"
        if md_path.is_file():
            skill_md_content = md_path.read_text(encoding="utf-8", errors="replace")

    tool_contract_data = None
    if artifact_type == "tool":
        tc = db.scalar(select(ToolContract).where(ToolContract.artifact_id == artifact_id))
        if tc:
            tool_contract_data = {
                "server_id": tc.server_id,
                "handler_ref": tc.handler_ref,
                "side_effects": tc.side_effects,
                "timeout_seconds": tc.timeout_seconds,
                "max_output_bytes": tc.max_output_bytes,
                "rate_limit_per_min": tc.rate_limit_per_min,
                "idempotent": tc.idempotent,
                "last_contract_test_status": tc.last_contract_test_status,
                "input_schema": json.loads(tc.input_schema_json or "{}"),
                "output_schema": json.loads(tc.output_schema_json or "{}"),
            }

    plugin_data = None
    if artifact_type == "plugin":
        pc = db.scalar(select(PluginConnection).where(PluginConnection.artifact_id == artifact_id))
        if pc:
            snaps = list(
                db.scalars(select(PluginToolSnapshot).where(PluginToolSnapshot.plugin_artifact_id == artifact_id)).all()
            )
            plugin_data = {
                "transport": pc.transport,
                "endpoint_url": pc.endpoint_url,
                "allowed_hosts": json.loads(pc.allowed_hosts_json or "[]"),
                "auth_profile_ref": pc.auth_profile_ref,
                "auth_type": pc.auth_type,
                "config_version": pc.config_version,
                "health_status": pc.health_status,
                "upstream_tools": [
                    {
                        "id": s.id,
                        "upstream_tool_name": s.upstream_tool_name,
                        "normalized_tool_id": s.normalized_tool_id,
                        "description": s.description,
                        "approved": s.approved,
                        "schema_digest": s.schema_digest,
                    }
                    for s in snaps
                ],
            }

    scans = []
    if current_rev:
        for scan in db.scalars(
            select(SecurityScan).where(SecurityScan.revision_id == current_rev.id).order_by(SecurityScan.created_at.desc())
        ).all():
            findings = list(db.scalars(select(SecurityFinding).where(SecurityFinding.scan_id == scan.id)).all())
            scans.append(
                {
                    "id": scan.id,
                    "result": scan.result,
                    "findings_count": scan.findings_count,
                    "input_digest": scan.input_digest,
                    "created_at": scan.created_at.isoformat(),
                    "findings": [
                        {
                            "severity": f.severity,
                            "rule_id": f.rule_id,
                            "file_path": f.file_path,
                            "message": f.message,
                        }
                        for f in findings
                    ],
                }
            )

    relations = list(db.scalars(select(ArtifactRelation).where(ArtifactRelation.parent_artifact_id == artifact_id)).all())

    return {
        "artifact": {
            "id": art.id,
            "artifact_type": art.artifact_type,
            "display_name": art.display_name,
            "category": art.category,
            "owner_team": art.owner_team,
            "description": art.description,
            "risk_level": art.risk_level,
            "data_classification": art.data_classification,
            "execution_mode": art.execution_mode,
            "global_enabled": art.global_enabled,
            "global_mcp_enabled": art.global_mcp_enabled,
            "global_download_enabled": art.global_download_enabled,
            "current_revision_id": art.current_revision_id,
        },
        "revisions": [
            {
                "id": r.id,
                "version": r.version,
                "revision_number": r.revision_number,
                "lifecycle_state": r.lifecycle_state,
                "source_repo": r.source_repo,
                "source_commit": r.source_commit,
                "bundle_sha256": r.bundle_sha256,
                "manifest_digest": r.manifest_digest,
                "published_at": r.published_at.isoformat() if r.published_at else None,
                "created_at": r.created_at.isoformat(),
            }
            for r in revisions
        ],
        "effective_access": effective_actions,
        "skill_md": skill_md_content,
        "bundle_files": bundle_files,
        "tool_contract": tool_contract_data,
        "plugin_connection": plugin_data,
        "security_scans": scans,
        "dependencies": [{"target": rel.child_artifact_id, "relation": rel.relation_type} for rel in relations],
    }


@router.get("/catalogue/{artifact_id}/diff")
def get_revision_diff(
    artifact_id: str,
    base: str = Query(...),
    target: str = Query(...),
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    return diff_revisions(db, base_revision_id=base, target_revision_id=target, bundle_root=settings.bundle_dir)


@router.get("/me/entitlements")
def get_my_entitlements(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rows = list(db.scalars(select(Entitlement).where(Entitlement.revoked_at.is_(None))).all())
    mine = [
        {
            "id": e.id,
            "subject_type": e.subject_type,
            "subject_id": e.subject_id,
            "resource_type": e.resource_type,
            "resource_id": e.resource_id,
            "action": e.action,
            "effect": e.effect,
            "environment": e.environment,
            "valid_until": e.valid_until.isoformat() if e.valid_until else None,
            "reason": e.reason,
            "created_at": e.created_at.isoformat(),
        }
        for e in rows
        if (
            (e.subject_type == "user" and e.subject_id == principal.subject.id)
            or (e.subject_type == "group" and e.subject_id in principal.group_ids)
            or (e.subject_type == "role" and e.subject_id in principal.roles)
        )
    ]
    return {"entitlements": mine}


@router.get("/access-requests")
def list_access_requests(
    all: bool = Query(default=False),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    stmt = select(AccessRequest).order_by(AccessRequest.created_at.desc())
    if not (all and principal.has_capability("entitlements.manage")):
        stmt = stmt.where(AccessRequest.requester_id == principal.subject.id)
    rows = list(db.scalars(stmt).all())
    return {
        "requests": [
            {
                "id": r.id,
                "requester_id": r.requester_id,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "action": r.action,
                "environment": r.environment,
                "reason": r.reason,
                "duration_hours": r.duration_hours,
                "status": r.status,
                "review_reason": r.review_reason,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/access-requests")
def create_access_request(
    body: AccessRequestCreate,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    rid = get_request_id(request)
    req = AccessRequest(
        requester_id=principal.subject.id,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        action=body.action,
        environment=body.environment,
        reason=body.reason,
        duration_hours=body.duration_hours,
        status="pending",
    )
    db.add(req)
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="access_request.created",
        target_type="access_request",
        target_id=req.id,
        after_state={"resource_type": body.resource_type, "resource_id": body.resource_id, "action": body.action},
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"id": req.id, "status": req.status}


@router.post("/access-requests/{req_id}/cancel")
def cancel_access_request(
    req_id: str,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    req = db.get(AccessRequest, req_id)
    if req is None or req.requester_id != principal.subject.id:
        raise NotFoundError("Access request not found")
    if req.status == "pending":
        req.status = "cancelled"
        req.reviewed_at = utcnow()
        db.commit()
    return {"id": req.id, "status": req.status}


@router.post("/downloads/tickets")
def create_download_ticket(
    body: TicketCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    rid = get_request_id(request)
    raw_ticket, ticket_row, rev = issue_download_ticket(
        db,
        principal=principal,
        skill_id=body.skill_id,
        ttl_seconds=settings.download_ticket_ttl_seconds,
        environment=settings.env,
        request_id=rid,
    )
    db.commit()
    return {
        "ticket": raw_ticket,
        "skill_id": body.skill_id,
        "version": rev.version,
        "bundle_sha256": rev.bundle_sha256,
        "expires_at": ticket_row.expires_at.isoformat(),
    }


@router.post("/downloads/redeem")
def redeem_ticket_endpoint(
    body: TicketRedeemRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: MarketplaceSettings = Depends(get_settings),
) -> Response:
    rid = get_request_id(request)
    zip_bytes, meta = redeem_download_ticket(
        db,
        raw_ticket=body.ticket,
        bundle_root=settings.bundle_dir,
        environment=settings.env,
        request_id=rid,
    )
    db.commit()
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{meta["skill_id"]}-{meta["version"]}.zip"',
            "X-Skill-Id": str(meta["skill_id"]),
            "X-Skill-Version": str(meta["version"]),
            "X-Bundle-Sha256": str(meta["bundle_sha256"]),
        },
    )
