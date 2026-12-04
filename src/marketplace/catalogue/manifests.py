"""Catalogue YAML manifest loading, schema validation, and DB synchronization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.catalogue.hashing import manifest_digest
from marketplace.domain.enums import ArtifactType, ExecutionMode, LifecycleState
from marketplace.domain.exceptions import ValidationError
from marketplace.infrastructure.db import utcnow
from marketplace.infrastructure.models import (
    Artifact,
    ArtifactRelation,
    ArtifactRevision,
    PluginConnection,
    ToolContract,
)

KIND_TO_SCHEMA = {
    "Skill": ("skill", "skill.schema.json"),
    "Tool": ("tool", "tool.schema.json"),
    "Plugin": ("plugin", "plugin.schema.json"),
    "McpServer": ("mcp_server", "server.schema.json"),
}


def validate_manifest_dict(data: dict[str, Any], schemas_dir: Path) -> str:
    kind = data.get("kind")
    if kind not in KIND_TO_SCHEMA:
        raise ValidationError(f"Unsupported manifest kind: {kind!r}")
    artifact_type, schema_file = KIND_TO_SCHEMA[kind]
    schema_path = schemas_dir / "artefacts" / schema_file
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=data, schema=schema)
    except jsonschema.ValidationError as exc:
        raise ValidationError(f"Manifest validation failed for kind={kind}: {exc.message}") from exc
    return artifact_type


def load_catalog_manifests(catalog_dir: Path, schemas_dir: Path) -> list[tuple[Path, str, dict[str, Any]]]:
    results: list[tuple[Path, str, dict[str, Any]]] = []
    if not catalog_dir.exists():
        return results
    for folder in ("servers", "plugins", "tools", "skills"):
        sub = catalog_dir / folder
        if not sub.exists():
            continue
        for yaml_path in sorted(sub.glob("*.yaml")):
            raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValidationError(f"Invalid YAML object in {yaml_path}")
            artifact_type = validate_manifest_dict(raw, schemas_dir)
            results.append((yaml_path, artifact_type, raw))
    return results


def sync_catalog_manifests_to_db(
    db: Session,
    *,
    catalog_dir: Path,
    schemas_dir: Path,
    auto_publish_builtin_infra: bool = False,
) -> dict[str, int]:
    """Load validated YAML descriptors into DB as draft (or published if explicitly enabled)."""
    manifests = load_catalog_manifests(catalog_dir, schemas_dir)
    created = 0
    updated = 0

    for _path, artifact_type, data in manifests:
        meta = data["metadata"]
        spec = data["spec"]
        artifact_id = meta["id"]
        version = str(meta.get("version", "1.0.0"))
        digest = manifest_digest(data)

        artifact = db.get(Artifact, artifact_id)
        if artifact is None:
            exec_mode = (
                spec.get("execution", {}).get("mode", ExecutionMode.INSTRUCTION_ONLY.value)
                if artifact_type == ArtifactType.SKILL.value
                else ExecutionMode.APPROVED_REMOTE_HANDLER.value
                if artifact_type == ArtifactType.TOOL.value
                else ExecutionMode.UPSTREAM_MCP_DEPENDENCY.value
            )
            artifact = Artifact(
                id=artifact_id,
                artifact_type=artifact_type,
                slug=artifact_id,
                display_name=meta["displayName"],
                category=meta.get("category", artifact_type),
                owner_team=meta.get("owner", "platform-qe"),
                description=meta.get("description", ""),
                risk_level=spec.get("governance", {}).get("risk", spec.get("risk", "low")),
                data_classification=spec.get("governance", {}).get(
                    "dataClassification", spec.get("dataClassification", "internal")
                ),
                execution_mode=exec_mode,
            )
            db.add(artifact)
            db.flush()
            created += 1
        else:
            artifact.display_name = meta["displayName"]
            artifact.description = meta.get("description", artifact.description)
            artifact.owner_team = meta.get("owner", artifact.owner_team)
            updated += 1

        existing_rev = db.scalar(
            select(ArtifactRevision).where(
                ArtifactRevision.artifact_id == artifact_id,
                ArtifactRevision.manifest_digest == digest,
            )
        )
        if existing_rev is None:
            rev_count = len(
                list(db.scalars(select(ArtifactRevision).where(ArtifactRevision.artifact_id == artifact_id)).all())
            )
            state = (
                LifecycleState.PUBLISHED.value
                if auto_publish_builtin_infra and artifact_type in {ArtifactType.MCP_SERVER.value, ArtifactType.TOOL.value}
                else LifecycleState.DRAFT.value
            )
            source = spec.get("source", {})
            rev = ArtifactRevision(
                artifact_id=artifact_id,
                version=version,
                revision_number=rev_count + 1,
                lifecycle_state=state,
                source_repo=source.get("repository", ""),
                source_commit=source.get("commit", ""),
                source_path=source.get("path", ""),
                bundle_sha256=source.get("bundleSha256", ""),
                manifest_digest=digest,
                manifest_json=json.dumps(data, sort_keys=True),
                published_at=utcnow() if state == LifecycleState.PUBLISHED.value else None,
                published_by="system-seed" if state == LifecycleState.PUBLISHED.value else None,
                release_notes=f"Manifest sync for {artifact_id}@{version}",
            )
            db.add(rev)
            db.flush()
            if artifact.current_revision_id is None or state == LifecycleState.PUBLISHED.value:
                artifact.current_revision_id = rev.id
            active_rev_id = rev.id
        else:
            active_rev_id = existing_rev.id

        # Upsert typed metadata tables
        if artifact_type == ArtifactType.TOOL.value:
            in_schema_path = schemas_dir.parent / spec["inputSchema"]
            out_schema_path = schemas_dir.parent / spec["outputSchema"]
            in_schema = in_schema_path.read_text(encoding="utf-8") if in_schema_path.exists() else "{}"
            out_schema = out_schema_path.read_text(encoding="utf-8") if out_schema_path.exists() else "{}"
            contract = db.scalar(select(ToolContract).where(ToolContract.artifact_id == artifact_id))
            if contract is None:
                db.add(
                    ToolContract(
                        artifact_id=artifact_id,
                        revision_id=active_rev_id,
                        server_id=spec["serverRef"],
                        handler_ref=spec["handlerRef"],
                        input_schema_json=in_schema,
                        output_schema_json=out_schema,
                        side_effects=spec["sideEffects"],
                        timeout_seconds=int(spec["timeoutSeconds"]),
                        max_output_bytes=int(spec["maxOutputBytes"]),
                        rate_limit_per_min=int(spec.get("rateLimitPerMin", 60)),
                        idempotent=bool(spec.get("idempotent", True)),
                        approval_required=spec.get("approval", "none") != "none",
                    )
                )
            else:
                contract.revision_id = active_rev_id
                contract.handler_ref = spec["handlerRef"]
                contract.input_schema_json = in_schema
                contract.output_schema_json = out_schema

            # Ensure hosted_by_server relation
            if db.get(Artifact, spec["serverRef"]) is not None:
                rel_exists = db.scalar(
                    select(ArtifactRelation).where(
                        ArtifactRelation.parent_artifact_id == artifact_id,
                        ArtifactRelation.child_artifact_id == spec["serverRef"],
                        ArtifactRelation.relation_type == "hosted_by_server",
                    )
                )
                if rel_exists is None:
                    db.add(
                        ArtifactRelation(
                            parent_artifact_id=artifact_id,
                            child_artifact_id=spec["serverRef"],
                            relation_type="hosted_by_server",
                        )
                    )

        elif artifact_type == ArtifactType.PLUGIN.value:
            conn = db.scalar(select(PluginConnection).where(PluginConnection.artifact_id == artifact_id))
            if conn is None:
                db.add(
                    PluginConnection(
                        artifact_id=artifact_id,
                        revision_id=active_rev_id,
                        transport=spec["transport"],
                        endpoint_url=spec["endpoint"],
                        allowed_hosts_json=json.dumps(spec["allowedHosts"]),
                        auth_profile_ref=spec["authProfileRef"],
                        auth_type="oauth_client_credentials",
                    )
                )

    db.flush()
    return {"manifests": len(manifests), "created": created, "updated": updated}
