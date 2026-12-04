"""Admin governance routes: sources, sync, add/remove skills, releases, tools, plugins, logs, security."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from marketplace.api.deps import get_request_id, require_capability, require_principal
from marketplace.audit import record_admin_audit
from marketplace.auth import AuthenticatedPrincipal
from marketplace.catalogue import (
    add_skill_from_directory,
    approve_and_publish_revision,
    clone_or_fetch_pinned_commit,
    reject_revision,
    remove_skill,
    revoke_revision,
    rollback_artifact,
    submit_revision,
    sync_skills_from_source,
)
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.enums import ExecutionMode, RiskLevel
from marketplace.domain.exceptions import DomainError, NotFoundError
from marketplace.infrastructure.db import get_db
from marketplace.infrastructure.models import (
    AccessRequest,
    AdminAuditEvent,
    Approval,
    Artifact,
    ArtifactRevision,
    CatalogueSource,
    McpExecutionEvent,
    OAuthClient,
    PluginConnection,
    PluginToolSnapshot,
    SecurityFinding,
    SecurityScan,
    Subject,
    SyncRun,
    ToolContract,
)
from marketplace.plugins import (
    approve_plugin_tool_snapshot,
    has_secret_configured,
    import_upstream_tool_snapshots,
    register_plugin_connector,
    store_secret_reference,
)
from marketplace.tools import run_tool_contract_self_test

router = APIRouter(prefix="/api/v1", tags=["admin-governance"])


class SourceSyncRequest(BaseModel):
    commit_sha: str | None = None
    use_local_clone: bool = True
    fetch_remote: bool = False
    auto_submit: bool = True


class AddSkillRequest(BaseModel):
    skill_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    display_name: str = Field(min_length=2, max_length=128)
    version: str = Field(min_length=1, max_length=32)
    category: str = "general"
    owner_team: str = "platform-qe"
    description: str = ""
    execution_mode: str = ExecutionMode.INSTRUCTION_ONLY.value
    risk_level: str = RiskLevel.LOW.value
    skill_md_content: str = Field(min_length=10)
    extra_files: dict[str, str] = Field(default_factory=dict)
    auto_submit: bool = True


class RemoveSkillRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    purge_draft: bool = False


class ReleaseDecisionRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    publish_immediately: bool = True


class RollbackRequest(BaseModel):
    target_revision_id: str
    reason: str = Field(min_length=3, max_length=1000)


class ArtifactSwitchRequest(BaseModel):
    global_enabled: bool | None = None
    global_mcp_enabled: bool | None = None
    global_download_enabled: bool | None = None
    reason: str = Field(min_length=3, max_length=1000)


class RegisterPluginRequest(BaseModel):
    plugin_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    display_name: str = Field(min_length=2, max_length=128)
    endpoint_url: str
    allowed_hosts: list[str] = Field(min_length=1)
    auth_profile_ref: str
    transport: str = "https-mcp"
    risk_level: str = "medium"
    data_classification: str = "confidential"
    resolve_dns: bool = True


class StoreSecretRequest(BaseModel):
    auth_profile_ref: str
    secret_value: str = Field(min_length=4)
    reason: str = Field(min_length=3, max_length=500)


class ImportPluginToolsRequest(BaseModel):
    tools: list[dict[str, Any]]


class ApprovePluginToolRequest(BaseModel):
    approved: bool
    reason: str = Field(min_length=3, max_length=500)


@router.get("/dashboard/summary")
def dashboard_summary(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    total_artifacts = db.scalar(select(func.count()).select_from(Artifact)) or 0
    published_skills = (
        db.scalar(
            select(func.count())
            .select_from(Artifact)
            .join(ArtifactRevision, Artifact.current_revision_id == ArtifactRevision.id)
            .where(Artifact.artifact_type == "skill", ArtifactRevision.lifecycle_state == "published")
        )
        or 0
    )
    published_tools = (
        db.scalar(
            select(func.count())
            .select_from(Artifact)
            .join(ArtifactRevision, Artifact.current_revision_id == ArtifactRevision.id)
            .where(Artifact.artifact_type == "tool", ArtifactRevision.lifecycle_state == "published")
        )
        or 0
    )
    active_users = db.scalar(select(func.count()).select_from(Subject).where(Subject.status == "active")) or 0
    pending_approvals = (
        db.scalar(select(func.count()).select_from(Approval).where(Approval.decision == "pending")) or 0
    )
    pending_access_requests = (
        db.scalar(select(func.count()).select_from(AccessRequest).where(AccessRequest.status == "pending")) or 0
    )
    total_executions = db.scalar(select(func.count()).select_from(McpExecutionEvent)) or 0
    denied_executions = (
        db.scalar(select(func.count()).select_from(McpExecutionEvent).where(McpExecutionEvent.policy_decision == "deny"))
        or 0
    )
    failed_scans = db.scalar(select(func.count()).select_from(SecurityScan).where(SecurityScan.result == "failed")) or 0

    return {
        "env": settings.env,
        "viewer": principal.subject.username,
        "kpis": {
            "total_artifacts": total_artifacts,
            "published_skills": published_skills,
            "published_tools": published_tools,
            "active_users": active_users,
            "pending_approvals": pending_approvals,
            "pending_access_requests": pending_access_requests,
            "total_executions": total_executions,
            "denied_executions": denied_executions,
            "failed_scans": failed_scans,
        },
    }


@router.get("/admin/sources")
def list_sources(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("catalogue.manage")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    sources = list(db.scalars(select(CatalogueSource)).all())
    runs = list(db.scalars(select(SyncRun).order_by(SyncRun.created_at.desc()).limit(20)).all())
    return {
        "default_source": {
            "repo": settings.source_repo,
            "repo_url": settings.source_repo_url,
            "pinned_commit": settings.source_pinned_commit,
            "local_clone_exists": (settings.skills_dir / "skill-catalog.json").is_file(),
        },
        "sources": [
            {
                "id": s.id,
                "name": s.name,
                "repo_slug": s.repo_slug,
                "pinned_commit": s.pinned_commit,
                "status": s.status,
                "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
            }
            for s in sources
        ],
        "sync_runs": [
            {
                "id": r.id,
                "commit_sha": r.commit_sha,
                "triggered_by": r.triggered_by,
                "status": r.status,
                "summary": json.loads(r.summary_json or "{}"),
                "created_at": r.created_at.isoformat(),
            }
            for r in runs
        ],
    }


@router.post("/admin/catalogue/sync")
def trigger_catalogue_sync(
    body: SourceSyncRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("catalogue.manage")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    rid = get_request_id(request)
    commit_sha = (body.commit_sha or settings.source_pinned_commit).strip()
    if body.fetch_remote or not (settings.skills_dir / "skill-catalog.json").is_file():
        commit_sha = clone_or_fetch_pinned_commit(
            repo_url=settings.source_repo_url,
            target_dir=settings.skills_dir,
            commit_sha=commit_sha,
        )

    summary = sync_skills_from_source(
        db,
        source_dir=settings.skills_dir,
        source_repo=settings.source_repo,
        repo_url=settings.source_repo_url,
        commit_sha=commit_sha,
        bundle_root=settings.bundle_dir,
        catalog_dir=settings.catalog_dir,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
        auto_submit=body.auto_submit,
    )
    db.commit()
    return {"commit_sha": commit_sha, "summary": summary}


@router.post("/admin/skills")
def add_skill_endpoint(
    body: AddSkillRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("catalogue.manage")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    """Easy governed skill addition: writes staged package, runs scan, stages immutable revision."""
    rid = get_request_id(request)
    with tempfile.TemporaryDirectory(prefix="mkt_add_skill_") as tmp:
        stage_dir = Path(tmp) / body.skill_id
        stage_dir.mkdir(parents=True, exist_ok=True)
        (stage_dir / "SKILL.md").write_text(body.skill_md_content, encoding="utf-8")
        for rel, content in body.extra_files.items():
            clean_rel = Path(rel)
            if clean_rel.is_absolute() or ".." in clean_rel.parts:
                raise DomainError(f"Unsafe extra file path: {rel!r}", code="invalid_path")
            target = (stage_dir / clean_rel).resolve()
            if not target.is_relative_to(stage_dir.resolve()):
                raise DomainError(f"Path traversal blocked: {rel!r}", code="invalid_path")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

        art, rev, scan = add_skill_from_directory(
            db,
            skill_id=body.skill_id,
            display_name=body.display_name,
            version=body.version,
            source_dir=stage_dir,
            bundle_root=settings.bundle_dir,
            catalog_dir=settings.catalog_dir,
            category=body.category,
            owner_team=body.owner_team,
            description=body.description,
            execution_mode=body.execution_mode,
            risk_level=body.risk_level,
            auto_submit_for_approval=body.auto_submit,
            actor_id=principal.subject.id,
            actor_role=principal.primary_role,
            request_id=rid,
        )
        db.commit()
        return {
            "artifact_id": art.id,
            "revision_id": rev.id,
            "version": rev.version,
            "revision_number": rev.revision_number,
            "lifecycle_state": rev.lifecycle_state,
            "scan_result": scan.result,
            "bundle_sha256": rev.bundle_sha256,
        }


@router.post("/admin/skills/{skill_id}/remove")
def remove_skill_endpoint(
    skill_id: str,
    body: RemoveSkillRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.revoke")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    rid = get_request_id(request)
    res = remove_skill(
        db,
        artifact_id=skill_id,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        reason=body.reason,
        request_id=rid,
        purge_draft=body.purge_draft,
        catalog_dir=settings.catalog_dir,
        bundle_root=settings.bundle_dir,
    )
    db.commit()
    return res


@router.get("/admin/releases")
def list_releases(
    state: str | None = Query(default=None),
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("releases.review")),
) -> dict[str, Any]:
    stmt = select(ArtifactRevision).order_by(ArtifactRevision.created_at.desc())
    if state:
        stmt = stmt.where(ArtifactRevision.lifecycle_state == state)
    revs = list(db.scalars(stmt).all())
    items = []
    for r in revs:
        art = db.get(Artifact, r.artifact_id)
        scan = db.scalar(
            select(SecurityScan).where(SecurityScan.revision_id == r.id).order_by(SecurityScan.created_at.desc())
        )
        approval = db.scalar(select(Approval).where(Approval.revision_id == r.id).order_by(Approval.created_at.desc()))
        items.append(
            {
                "id": r.id,
                "artifact_id": r.artifact_id,
                "artifact_type": art.artifact_type if art else "unknown",
                "display_name": art.display_name if art else r.artifact_id,
                "risk_level": art.risk_level if art else "low",
                "version": r.version,
                "revision_number": r.revision_number,
                "lifecycle_state": r.lifecycle_state,
                "source_commit": r.source_commit,
                "bundle_sha256": r.bundle_sha256,
                "manifest_digest": r.manifest_digest,
                "scan_result": scan.result if scan else "not_scanned",
                "findings_count": scan.findings_count if scan else 0,
                "submitted_by": r.submitted_by,
                "approved_by": r.approved_by,
                "approval_decision": approval.decision if approval else None,
                "require_second_approver": approval.require_second_approver if approval else False,
                "created_at": r.created_at.isoformat(),
                "published_at": r.published_at.isoformat() if r.published_at else None,
            }
        )
    return {"releases": items}


@router.post("/admin/releases/{revision_id}/submit")
def submit_release_endpoint(
    revision_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.submit")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    rev = submit_revision(
        db,
        revision_id=revision_id,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {"id": rev.id, "lifecycle_state": rev.lifecycle_state}


@router.post("/admin/releases/{revision_id}/approve")
def approve_release_endpoint(
    revision_id: str,
    body: ReleaseDecisionRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.approve")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    rev = approve_and_publish_revision(
        db,
        revision_id=revision_id,
        approver_id=principal.subject.id,
        approver_role=principal.primary_role,
        reason=body.reason,
        request_id=rid,
        publish_immediately=body.publish_immediately,
    )
    db.commit()
    return {"id": rev.id, "lifecycle_state": rev.lifecycle_state, "approved_by": rev.approved_by}


@router.post("/admin/releases/{revision_id}/reject")
def reject_release_endpoint(
    revision_id: str,
    body: ReleaseDecisionRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.review")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    rev = reject_revision(
        db,
        revision_id=revision_id,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"id": rev.id, "lifecycle_state": rev.lifecycle_state}


@router.post("/admin/releases/{revision_id}/revoke")
def revoke_release_endpoint(
    revision_id: str,
    body: ReleaseDecisionRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.revoke")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    rev = revoke_revision(
        db,
        revision_id=revision_id,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"id": rev.id, "lifecycle_state": rev.lifecycle_state}


@router.post("/admin/releases/{artifact_id}/rollback")
def rollback_endpoint(
    artifact_id: str,
    body: RollbackRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.rollback")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    art = rollback_artifact(
        db,
        artifact_id=artifact_id,
        target_revision_id=body.target_revision_id,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"artifact_id": art.id, "current_revision_id": art.current_revision_id}


@router.post("/admin/artifacts/{artifact_id}/switches")
def update_artifact_switches(
    artifact_id: str,
    body: ArtifactSwitchRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("security.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    art = db.get(Artifact, artifact_id)
    if art is None:
        raise NotFoundError("Artifact not found")
    before = {
        "global_enabled": art.global_enabled,
        "global_mcp_enabled": art.global_mcp_enabled,
        "global_download_enabled": art.global_download_enabled,
    }
    if body.global_enabled is not None:
        art.global_enabled = body.global_enabled
    if body.global_mcp_enabled is not None:
        art.global_mcp_enabled = body.global_mcp_enabled
    if body.global_download_enabled is not None:
        art.global_download_enabled = body.global_download_enabled
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="artifact.switches_updated",
        target_type="artifact",
        target_id=artifact_id,
        before_state=before,
        after_state={
            "global_enabled": art.global_enabled,
            "global_mcp_enabled": art.global_mcp_enabled,
            "global_download_enabled": art.global_download_enabled,
        },
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"artifact_id": art.id, "global_enabled": art.global_enabled, "global_mcp_enabled": art.global_mcp_enabled, "global_download_enabled": art.global_download_enabled}


@router.get("/admin/tools")
def list_tools_admin(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("tools.manage")),
) -> dict[str, Any]:
    contracts = list(db.scalars(select(ToolContract).order_by(ToolContract.artifact_id)).all())
    tools = []
    for c in contracts:
        art = db.get(Artifact, c.artifact_id)
        rev = db.get(ArtifactRevision, art.current_revision_id) if art and art.current_revision_id else None
        tools.append(
            {
                "id": c.artifact_id,
                "display_name": art.display_name if art else c.artifact_id,
                "server_id": c.server_id,
                "handler_ref": c.handler_ref,
                "side_effects": c.side_effects,
                "risk_level": art.risk_level if art else "low",
                "version": rev.version if rev else "1.0.0",
                "lifecycle_state": rev.lifecycle_state if rev else "draft",
                "timeout_seconds": c.timeout_seconds,
                "rate_limit_per_min": c.rate_limit_per_min,
                "last_contract_test_status": c.last_contract_test_status,
                "global_mcp_enabled": art.global_mcp_enabled if art else False,
            }
        )
    return {"tools": tools}


@router.post("/admin/tools/{tool_id}/test")
def test_tool_contract(
    tool_id: str,
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("tools.manage")),
) -> dict[str, Any]:
    res = run_tool_contract_self_test(db, tool_id=tool_id)
    db.commit()
    return res


@router.get("/admin/plugins")
def list_plugins_admin(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("plugins.manage")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    conns = list(db.scalars(select(PluginConnection).order_by(PluginConnection.artifact_id)).all())
    out = []
    for pc in conns:
        art = db.get(Artifact, pc.artifact_id)
        rev = db.get(ArtifactRevision, art.current_revision_id) if art and art.current_revision_id else None
        snaps = list(db.scalars(select(PluginToolSnapshot).where(PluginToolSnapshot.plugin_artifact_id == pc.artifact_id)).all())
        out.append(
            {
                "id": pc.artifact_id,
                "display_name": art.display_name if art else pc.artifact_id,
                "transport": pc.transport,
                "endpoint_url": pc.endpoint_url,
                "allowed_hosts": json.loads(pc.allowed_hosts_json or "[]"),
                "auth_profile_ref": pc.auth_profile_ref,
                "secret_configured": has_secret_configured(settings.secret_store_file, pc.auth_profile_ref),
                "health_status": pc.health_status,
                "lifecycle_state": rev.lifecycle_state if rev else "draft",
                "risk_level": art.risk_level if art else "medium",
                "snapshots": [
                    {
                        "id": s.id,
                        "upstream_tool_name": s.upstream_tool_name,
                        "normalized_tool_id": s.normalized_tool_id,
                        "approved": s.approved,
                        "schema_digest": s.schema_digest,
                    }
                    for s in snaps
                ],
            }
        )
    return {"plugins": out}


@router.post("/admin/plugins")
def register_plugin_endpoint(
    body: RegisterPluginRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("plugins.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    art, conn = register_plugin_connector(
        db,
        plugin_id=body.plugin_id,
        display_name=body.display_name,
        endpoint_url=body.endpoint_url,
        allowed_hosts=body.allowed_hosts,
        auth_profile_ref=body.auth_profile_ref,
        transport=body.transport,
        risk_level=body.risk_level,
        data_classification=body.data_classification,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
        resolve_dns=body.resolve_dns,
    )
    db.commit()
    return {"id": art.id, "endpoint_url": conn.endpoint_url, "health_status": conn.health_status}


@router.post("/admin/plugins/{plugin_id}/secrets")
def store_plugin_secret_endpoint(
    plugin_id: str,
    body: StoreSecretRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("security.manage")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    rid = get_request_id(request)
    res = store_secret_reference(
        secret_store_file=settings.secret_store_file,
        auth_profile_ref=body.auth_profile_ref,
        secret_value=body.secret_value,
    )
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="plugin.secret_rotated",
        target_type="plugin",
        target_id=plugin_id,
        after_state={"auth_profile_ref": body.auth_profile_ref, "rotated": True},
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return res


@router.post("/admin/plugins/{plugin_id}/tools/import")
def import_plugin_tools_endpoint(
    plugin_id: str,
    body: ImportPluginToolsRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("plugins.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    snaps = import_upstream_tool_snapshots(
        db,
        plugin_id=plugin_id,
        upstream_tools=body.tools,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {
        "imported": [
            {
                "id": s.id,
                "upstream_tool_name": s.upstream_tool_name,
                "normalized_tool_id": s.normalized_tool_id,
                "approved": s.approved,
            }
            for s in snaps
        ]
    }


@router.post("/admin/plugins/{plugin_id}/tools/{snapshot_id}/approve")
def approve_plugin_tool_endpoint(
    plugin_id: str,
    snapshot_id: str,
    body: ApprovePluginToolRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("releases.approve")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    snap = approve_plugin_tool_snapshot(
        db,
        plugin_id=plugin_id,
        snapshot_id=snapshot_id,
        approved=body.approved,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"id": snap.id, "normalized_tool_id": snap.normalized_tool_id, "approved": snap.approved}


@router.get("/admin/mcp/servers")
def list_mcp_servers(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    servers = list(db.scalars(select(Artifact).where(Artifact.artifact_type == "mcp_server")).all())
    return {
        "servers": [
            {
                "id": s.id,
                "display_name": s.display_name,
                "endpoint_url": settings.remote_mcp_url,
                "transport": "streamable-http",
                "global_enabled": s.global_enabled,
                "risk_level": s.risk_level,
            }
            for s in servers
        ]
    }


@router.get("/admin/mcp/clients")
def list_mcp_clients_admin(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
) -> dict[str, Any]:
    clients = list(db.scalars(select(OAuthClient).order_by(OAuthClient.created_at.desc())).all())
    return {
        "clients": [
            {
                "id": c.id,
                "client_id": c.client_id,
                "name": c.name,
                "subject_id": c.subject_id,
                "scopes": json.loads(c.allowed_scopes_json or "[]"),
                "status": c.status,
                "created_at": c.created_at.isoformat(),
            }
            for c in clients
        ]
    }


@router.get("/admin/logs/executions")
def list_execution_logs(
    limit: int = Query(default=50, ge=1, le=500),
    decision: str | None = Query(default=None),
    tool_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_principal),
) -> dict[str, Any]:
    stmt = select(McpExecutionEvent).order_by(McpExecutionEvent.started_at.desc()).limit(limit)
    if not principal.has_capability("executions.read"):
        stmt = stmt.where(McpExecutionEvent.subject_id == principal.subject.id)
    if decision:
        stmt = stmt.where(McpExecutionEvent.policy_decision == decision)
    if tool_id:
        stmt = stmt.where(McpExecutionEvent.tool_id == tool_id)
    events = list(db.scalars(stmt).all())
    return {
        "events": [
            {
                "event_id": e.event_id,
                "subject_id": e.subject_id,
                "client_id": e.client_id,
                "mcp_method": e.mcp_method,
                "artifact_type": e.artifact_type,
                "artifact_id": e.artifact_id,
                "tool_id": e.tool_id,
                "trace_id": e.trace_id,
                "request_id": e.request_id,
                "policy_decision": e.policy_decision,
                "policy_reason": e.policy_reason,
                "outcome": e.outcome,
                "error_code": e.error_code,
                "duration_ms": e.duration_ms,
                "output_bytes": e.output_bytes,
                "redacted_input_summary": e.redacted_input_summary,
                "started_at": e.started_at.isoformat(),
                "environment": e.environment,
            }
            for e in events
        ]
    }


@router.get("/admin/audit")
def list_admin_audit(
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("audit.read")),
) -> dict[str, Any]:
    rows = list(db.scalars(select(AdminAuditEvent).order_by(AdminAuditEvent.created_at.desc()).limit(limit)).all())
    return {
        "events": [
            {
                "event_id": e.event_id,
                "actor_id": e.actor_id,
                "actor_role": e.actor_role,
                "action": e.action,
                "target_type": e.target_type,
                "target_id": e.target_id,
                "before_state": json.loads(e.before_state_redacted or "{}"),
                "after_state": json.loads(e.after_state_redacted or "{}"),
                "reason": e.reason,
                "request_id": e.request_id,
                "created_at": e.created_at.isoformat(),
            }
            for e in rows
        ]
    }


@router.get("/admin/security/scans")
def list_security_scans(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("security.read")),
) -> dict[str, Any]:
    scans = list(db.scalars(select(SecurityScan).order_by(SecurityScan.created_at.desc()).limit(100)).all())
    out = []
    for s in scans:
        findings = list(db.scalars(select(SecurityFinding).where(SecurityFinding.scan_id == s.id)).all())
        out.append(
            {
                "id": s.id,
                "artifact_id": s.artifact_id,
                "revision_id": s.revision_id,
                "result": s.result,
                "findings_count": s.findings_count,
                "input_digest": s.input_digest,
                "created_at": s.created_at.isoformat(),
                "findings": [
                    {"severity": f.severity, "rule_id": f.rule_id, "file_path": f.file_path, "message": f.message}
                    for f in findings
                ],
            }
        )
    return {"scans": out}
