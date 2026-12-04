"""Plugin / upstream connector governance, write-only secret refs, and tool snapshot import."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.audit import record_admin_audit
from marketplace.catalogue.hashing import manifest_digest
from marketplace.domain.enums import ArtifactType, ExecutionMode, LifecycleState
from marketplace.domain.exceptions import DomainError, NotFoundError, SecurityBlockedError
from marketplace.infrastructure.db import utcnow
from marketplace.infrastructure.models import (
    Artifact,
    ArtifactRelation,
    ArtifactRevision,
    PluginConnection,
    PluginToolSnapshot,
)
from marketplace.plugins.ssrf import validate_plugin_endpoint

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def store_secret_reference(
    *,
    secret_store_file: Path,
    auth_profile_ref: str,
    secret_value: str,
) -> dict[str, Any]:
    """Write-only local secret store. Never returns raw secret_value."""
    if not auth_profile_ref.startswith("secret://"):
        raise DomainError("auth_profile_ref must start with 'secret://'", code="invalid_secret_ref")
    if not secret_value:
        raise DomainError("Secret value cannot be empty", code="empty_secret")

    secret_store_file.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    if secret_store_file.exists():
        data = json.loads(secret_store_file.read_text(encoding="utf-8"))
    data[auth_profile_ref] = {
        "digest": hashlib.sha256(secret_value.encode("utf-8")).hexdigest(),
        "rotated_at": utcnow().isoformat(),
        "value": secret_value,
    }
    secret_store_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"auth_profile_ref": auth_profile_ref, "rotated": True, "configured": True}


def has_secret_configured(secret_store_file: Path, auth_profile_ref: str) -> bool:
    if not secret_store_file.exists():
        return False
    data = json.loads(secret_store_file.read_text(encoding="utf-8"))
    return auth_profile_ref in data


def register_plugin_connector(
    db: Session,
    *,
    plugin_id: str,
    display_name: str,
    endpoint_url: str,
    allowed_hosts: list[str],
    auth_profile_ref: str,
    transport: str = "https-mcp",
    auth_type: str = "oauth_client_credentials",
    risk_level: str = "medium",
    data_classification: str = "confidential",
    owner_team: str = "platform-qe",
    actor_id: str,
    actor_role: str,
    request_id: str,
    resolve_dns: bool = True,
) -> tuple[Artifact, PluginConnection]:
    if not SLUG_RE.match(plugin_id):
        raise DomainError(f"Invalid plugin_id '{plugin_id}'", code="invalid_slug")
    if not auth_profile_ref.startswith("secret://"):
        raise DomainError("auth_profile_ref must be a 'secret://...' reference, never a raw secret", code="invalid_secret_ref")

    validated_url = validate_plugin_endpoint(endpoint_url, allowed_hosts, resolve_dns=resolve_dns)

    artifact = db.get(Artifact, plugin_id)
    if artifact is None:
        artifact = Artifact(
            id=plugin_id,
            artifact_type=ArtifactType.PLUGIN.value,
            slug=plugin_id,
            display_name=display_name,
            category="connector",
            owner_team=owner_team,
            description=f"Governed connector for {allowed_hosts[0]}",
            risk_level=risk_level,
            data_classification=data_classification,
            execution_mode=ExecutionMode.UPSTREAM_MCP_DEPENDENCY.value,
        )
        db.add(artifact)
        db.flush()

    manifest = {
        "apiVersion": "marketplace.agent/v1",
        "kind": "Plugin",
        "metadata": {"id": plugin_id, "displayName": display_name, "owner": owner_team, "version": "1.0.0"},
        "spec": {
            "transport": transport,
            "endpoint": validated_url,
            "allowedHosts": allowed_hosts,
            "authProfileRef": auth_profile_ref,
            "exposedToolAllowlist": [],
            "dataClassification": data_classification,
            "risk": risk_level,
            "approvalRequired": True,
        },
    }
    rev_num = len(list(db.scalars(select(ArtifactRevision).where(ArtifactRevision.artifact_id == plugin_id)).all())) + 1
    rev = ArtifactRevision(
        artifact_id=plugin_id,
        version="1.0.0",
        revision_number=rev_num,
        lifecycle_state=LifecycleState.PENDING_APPROVAL.value,
        manifest_digest=manifest_digest(manifest),
        manifest_json=json.dumps(manifest, sort_keys=True),
        submitted_by=actor_id,
        release_notes=f"Registered plugin connector {plugin_id}",
    )
    db.add(rev)
    db.flush()
    if artifact.current_revision_id is None:
        artifact.current_revision_id = rev.id

    conn = db.scalar(select(PluginConnection).where(PluginConnection.artifact_id == plugin_id))
    if conn is None:
        conn = PluginConnection(
            artifact_id=plugin_id,
            revision_id=rev.id,
            transport=transport,
            endpoint_url=validated_url,
            allowed_hosts_json=json.dumps(allowed_hosts),
            auth_profile_ref=auth_profile_ref,
            auth_type=auth_type,
            health_status="validated",
            last_health_check_at=utcnow(),
        )
        db.add(conn)
    else:
        conn.revision_id = rev.id
        conn.endpoint_url = validated_url
        conn.allowed_hosts_json = json.dumps(allowed_hosts)
        conn.auth_profile_ref = auth_profile_ref
        conn.config_version += 1
        conn.health_status = "validated"
        conn.last_health_check_at = utcnow()

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="plugin.registered",
        target_type="plugin",
        target_id=plugin_id,
        after_state={
            "endpoint_url": validated_url,
            "allowed_hosts": allowed_hosts,
            "auth_profile_ref": auth_profile_ref,
        },
        reason=f"Registered/updated connector {plugin_id}",
        request_id=request_id,
    )
    db.flush()
    return artifact, conn


def import_upstream_tool_snapshots(
    db: Session,
    *,
    plugin_id: str,
    upstream_tools: list[dict[str, Any]],
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> list[PluginToolSnapshot]:
    """Import proposed upstream tools in unapproved state; requires explicit per-tool approval."""
    conn = db.scalar(select(PluginConnection).where(PluginConnection.artifact_id == plugin_id))
    if conn is None:
        raise NotFoundError(f"Plugin '{plugin_id}' not found")
    validate_plugin_endpoint(conn.endpoint_url, json.loads(conn.allowed_hosts_json), resolve_dns=False)

    snapshots: list[PluginToolSnapshot] = []
    for item in upstream_tools:
        upstream_name = str(item["name"]).strip()
        normalized_id = f"{plugin_id}.{upstream_name}".replace("-", "_")
        schema_obj = item.get("inputSchema") or {"type": "object", "properties": {}}
        schema_json = json.dumps(schema_obj, sort_keys=True)
        digest = hashlib.sha256(schema_json.encode("utf-8")).hexdigest()

        existing = db.scalar(
            select(PluginToolSnapshot).where(
                PluginToolSnapshot.plugin_artifact_id == plugin_id,
                PluginToolSnapshot.upstream_tool_name == upstream_name,
            )
        )
        if existing is None:
            snap = PluginToolSnapshot(
                plugin_artifact_id=plugin_id,
                upstream_tool_name=upstream_name,
                normalized_tool_id=normalized_id,
                description=str(item.get("description", "")),
                input_schema_json=schema_json,
                schema_digest=digest,
                approved=False,
            )
            db.add(snap)
            snapshots.append(snap)
        else:
            # If schema changed, require re-approval!
            if existing.schema_digest != digest:
                existing.approved = False
                existing.approved_by = None
                existing.approved_at = None
            existing.description = str(item.get("description", existing.description))
            existing.input_schema_json = schema_json
            existing.schema_digest = digest
            snapshots.append(existing)

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="plugin.tools_imported",
        target_type="plugin",
        target_id=plugin_id,
        after_state={"imported_count": len(snapshots)},
        reason=f"Imported {len(snapshots)} upstream tool snapshots (unapproved)",
        request_id=request_id,
    )
    db.flush()
    return snapshots


def approve_plugin_tool_snapshot(
    db: Session,
    *,
    plugin_id: str,
    snapshot_id: str,
    approved: bool,
    actor_id: str,
    actor_role: str,
    reason: str,
    request_id: str,
) -> PluginToolSnapshot:
    snap = db.get(PluginToolSnapshot, snapshot_id)
    if snap is None or snap.plugin_artifact_id != plugin_id:
        raise NotFoundError("Plugin tool snapshot not found")

    snap.approved = approved
    snap.approved_by = actor_id if approved else None
    snap.approved_at = utcnow() if approved else None

    if approved:
        # Also register a corresponding governed tool artifact linked to the parent plugin!
        tool_art = db.get(Artifact, snap.normalized_tool_id)
        if tool_art is None:
            tool_art = Artifact(
                id=snap.normalized_tool_id,
                artifact_type=ArtifactType.TOOL.value,
                slug=snap.normalized_tool_id,
                display_name=f"{plugin_id}: {snap.upstream_tool_name}",
                category="plugin-tool",
                owner_team="platform-qe",
                description=snap.description,
                risk_level="medium",
                data_classification="confidential",
                execution_mode=ExecutionMode.UPSTREAM_MCP_DEPENDENCY.value,
            )
            db.add(tool_art)
            db.flush()
            rev = ArtifactRevision(
                artifact_id=tool_art.id,
                version="1.0.0",
                revision_number=1,
                lifecycle_state=LifecycleState.PUBLISHED.value,
                manifest_digest=snap.schema_digest,
                manifest_json=snap.input_schema_json,
                approved_by=actor_id,
                published_by=actor_id,
                published_at=utcnow(),
                release_notes=f"Approved upstream plugin tool {snap.upstream_tool_name}",
            )
            db.add(rev)
            db.flush()
            tool_art.current_revision_id = rev.id
            db.add(
                ArtifactRelation(
                    parent_artifact_id=tool_art.id,
                    child_artifact_id=plugin_id,
                    relation_type="depends_on_plugin",
                )
            )

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="plugin.tool_snapshot_updated",
        target_type="plugin_tool_snapshot",
        target_id=snap.id,
        after_state={"normalized_tool_id": snap.normalized_tool_id, "approved": approved},
        reason=reason,
        request_id=request_id,
    )
    db.flush()
    return snap


def invoke_plugin_tool_proxy(
    db: Session,
    *,
    plugin_id: str,
    upstream_tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Validate connector SSRF rules, snapshot approval, and prevent secret leakage."""
    conn = db.scalar(select(PluginConnection).where(PluginConnection.artifact_id == plugin_id))
    if conn is None:
        raise NotFoundError(f"Plugin '{plugin_id}' not found")
    validate_plugin_endpoint(conn.endpoint_url, json.loads(conn.allowed_hosts_json), resolve_dns=False)

    snap = db.scalar(
        select(PluginToolSnapshot).where(
            PluginToolSnapshot.plugin_artifact_id == plugin_id,
            PluginToolSnapshot.upstream_tool_name == upstream_tool_name,
        )
    )
    if snap is None or not snap.approved:
        raise SecurityBlockedError(
            f"Upstream tool '{upstream_tool_name}' on plugin '{plugin_id}' is not approved for invocation"
        )

    # Return governed structured proxy envelope without ever returning credentials
    return {
        "plugin_id": plugin_id,
        "upstream_tool": upstream_tool_name,
        "endpoint_host": json.loads(conn.allowed_hosts_json)[0],
        "auth_profile_ref": conn.auth_profile_ref,
        "status": "dispatched_governed",
        "arguments_keys": sorted(arguments.keys()),
    }
