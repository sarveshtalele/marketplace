"""Governed skill/artifact lifecycle, versioning, rollback, and easy add/remove operations."""

from __future__ import annotations

import difflib
import json
import re
import shutil
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.audit import record_admin_audit
from marketplace.catalogue.hashing import (
    copy_immutable_snapshot,
    list_bundle_files,
    manifest_digest,
)
from marketplace.catalogue.scanner import scan_skill_directory
from marketplace.domain.enums import ArtifactType, ExecutionMode, LifecycleState, RiskLevel
from marketplace.domain.exceptions import (
    ConflictError,
    DomainError,
    NotFoundError,
    SecurityBlockedError,
)
from marketplace.domain.models import assert_lifecycle_transition, requires_second_approver
from marketplace.infrastructure.db import utcnow
from marketplace.infrastructure.models import (
    Approval,
    Artifact,
    ArtifactRelation,
    ArtifactRevision,
    SecurityFinding,
    SecurityScan,
)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def add_skill_from_directory(
    db: Session,
    *,
    skill_id: str,
    display_name: str,
    version: str,
    source_dir: Path,
    bundle_root: Path,
    catalog_dir: Path | None = None,
    category: str = "general",
    owner_team: str = "platform-qe",
    description: str = "",
    execution_mode: str = ExecutionMode.INSTRUCTION_AND_LOCAL_ASSETS.value,
    risk_level: str = RiskLevel.LOW.value,
    data_classification: str = "internal",
    source_repo: str = "local-staged",
    source_commit: str = "local",
    expected_sha256: str | None = None,
    auto_submit_for_approval: bool = True,
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> tuple[Artifact, ArtifactRevision, SecurityScan]:
    """Add a new skill or new version of an existing skill with immutable snapshot + scan."""
    if not SLUG_RE.match(skill_id):
        raise DomainError(f"Invalid skill_id '{skill_id}'; must match ^[a-z0-9][a-z0-9-]{{1,63}}$", code="invalid_slug")

    scan_report = scan_skill_directory(source_dir, expected_sha256=expected_sha256)
    inferred_desc = description or scan_report.frontmatter.get("description", "")

    artifact = db.get(Artifact, skill_id)
    if artifact is None:
        artifact = Artifact(
            id=skill_id,
            artifact_type=ArtifactType.SKILL.value,
            slug=skill_id,
            display_name=display_name,
            category=category,
            owner_team=owner_team,
            description=inferred_desc,
            risk_level=risk_level,
            data_classification=data_classification,
            execution_mode=execution_mode,
        )
        db.add(artifact)
        db.flush()

    existing_revs = list(
        db.scalars(select(ArtifactRevision).where(ArtifactRevision.artifact_id == skill_id)).all()
    )
    next_rev_num = max((r.revision_number for r in existing_revs), default=0) + 1
    if any(r.version == version and r.bundle_sha256 == (scan_report.bundle_sha256 or "") for r in existing_revs):
        raise ConflictError(f"Skill '{skill_id}' version '{version}' with identical digest already exists")

    rel_bundle = f"{skill_id}/{version}-rev{next_rev_num}"
    dest_dir = bundle_root / rel_bundle
    if scan_report.bundle_sha256:
        copy_immutable_snapshot(source_dir, dest_dir)
    else:
        dest_dir.mkdir(parents=True, exist_ok=True)

    manifest_obj: dict[str, Any] = {
        "apiVersion": "marketplace.agent/v1",
        "kind": "Skill",
        "metadata": {
            "id": skill_id,
            "displayName": display_name,
            "category": category,
            "owner": owner_team,
            "version": version,
            "description": inferred_desc,
        },
        "spec": {
            "source": {
                "repository": source_repo,
                "path": skill_id,
                "commit": source_commit,
                "bundleSha256": scan_report.bundle_sha256 or "invalid",
            },
            "entrypoint": "SKILL.md",
            "execution": {"mode": execution_mode, "handlerRef": None},
            "dependencies": {"tools": [], "plugins": [], "servers": []},
            "governance": {
                "dataClassification": data_classification,
                "risk": risk_level,
                "reviewRequired": True,
            },
        },
    }

    initial_state = LifecycleState.QUARANTINED.value
    rev = ArtifactRevision(
        artifact_id=skill_id,
        version=version,
        revision_number=next_rev_num,
        lifecycle_state=initial_state,
        source_repo=source_repo,
        source_commit=source_commit,
        source_path=skill_id,
        bundle_sha256=scan_report.bundle_sha256 or "",
        manifest_digest=manifest_digest(manifest_obj),
        manifest_json=json.dumps(manifest_obj, sort_keys=True),
        bundle_rel_path=rel_bundle,
        submitted_by=actor_id,
        release_notes=f"Staged {skill_id}@{version} rev {next_rev_num}",
    )
    db.add(rev)
    db.flush()

    scan_row = SecurityScan(
        artifact_id=skill_id,
        revision_id=rev.id,
        input_digest=scan_report.bundle_sha256 or "invalid",
        result="passed" if scan_report.passed else "failed",
        findings_count=len(scan_report.findings),
    )
    db.add(scan_row)
    db.flush()

    for finding in scan_report.findings:
        db.add(
            SecurityFinding(
                scan_id=scan_row.id,
                severity=finding.severity,
                rule_id=finding.rule_id,
                file_path=finding.file_path,
                message=finding.message,
            )
        )

    if not scan_report.passed:
        rev.lifecycle_state = LifecycleState.REJECTED.value
    elif auto_submit_for_approval:
        rev.lifecycle_state = LifecycleState.PENDING_APPROVAL.value
        db.add(
            Approval(
                target_type="artifact_revision",
                target_id=skill_id,
                revision_id=rev.id,
                change_digest=rev.manifest_digest,
                requested_by=actor_id,
                require_second_approver=requires_second_approver(RiskLevel(risk_level)),
                decision="pending",
                reason=f"Submitted {skill_id}@{version} rev {next_rev_num}",
            )
        )

    if catalog_dir is not None and scan_report.passed:
        skills_cat = catalog_dir / "skills"
        skills_cat.mkdir(parents=True, exist_ok=True)
        yaml_file = skills_cat / f"{skill_id}.yaml"
        should_write = True
        if yaml_file.exists():
            try:
                existing_yaml = yaml.safe_load(yaml_file.read_text(encoding="utf-8")) or {}
                existing_sha = existing_yaml.get("spec", {}).get("source", {}).get("bundleSha256")
                if existing_sha == scan_report.bundle_sha256:
                    should_write = False
            except Exception:
                should_write = True
        if should_write:
            yaml_file.write_text(yaml.safe_dump(manifest_obj, sort_keys=False), encoding="utf-8")

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="skill.staged",
        target_type="artifact_revision",
        target_id=rev.id,
        after_state={
            "artifact_id": skill_id,
            "version": version,
            "revision_number": next_rev_num,
            "lifecycle_state": rev.lifecycle_state,
            "scan_result": scan_row.result,
            "bundle_sha256": rev.bundle_sha256,
        },
        reason=f"Added/staged skill {skill_id}@{version}",
        request_id=request_id,
    )
    db.flush()
    return artifact, rev, scan_row


def submit_revision(
    db: Session,
    *,
    revision_id: str,
    actor_id: str,
    actor_role: str,
    request_id: str,
    reason: str = "Submit revision for release approval",
) -> ArtifactRevision:
    rev = db.get(ArtifactRevision, revision_id)
    if rev is None:
        raise NotFoundError(f"Revision '{revision_id}' not found")
    artifact = db.get(Artifact, rev.artifact_id)
    if artifact is None:
        raise NotFoundError("Parent artifact not found")
    current = LifecycleState(rev.lifecycle_state)
    # Allow progressing draft/quarantined/validating/security_review -> pending_approval
    if current in {LifecycleState.DRAFT, LifecycleState.QUARANTINED, LifecycleState.VALIDATING, LifecycleState.SECURITY_REVIEW}:
        rev.lifecycle_state = LifecycleState.PENDING_APPROVAL.value
    else:
        assert_lifecycle_transition(current, LifecycleState.PENDING_APPROVAL)
        rev.lifecycle_state = LifecycleState.PENDING_APPROVAL.value
    rev.submitted_by = actor_id

    existing_approval = db.scalar(
        select(Approval).where(Approval.revision_id == rev.id, Approval.decision == "pending")
    )
    if existing_approval is None:
        db.add(
            Approval(
                target_type="artifact_revision",
                target_id=artifact.id,
                revision_id=rev.id,
                change_digest=rev.manifest_digest,
                requested_by=actor_id,
                require_second_approver=requires_second_approver(RiskLevel(artifact.risk_level)),
                decision="pending",
                reason=reason,
            )
        )
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="release.submitted",
        target_type="artifact_revision",
        target_id=rev.id,
        before_state={"lifecycle_state": current.value},
        after_state={"lifecycle_state": rev.lifecycle_state},
        reason=reason,
        request_id=request_id,
    )
    db.flush()
    return rev


def approve_and_publish_revision(
    db: Session,
    *,
    revision_id: str,
    approver_id: str,
    approver_role: str,
    reason: str,
    request_id: str,
    publish_immediately: bool = True,
    allow_self_approval_low_risk: bool = True,
) -> ArtifactRevision:
    if not reason.strip():
        raise DomainError("Approval reason is required", code="reason_required")
    rev = db.get(ArtifactRevision, revision_id)
    if rev is None:
        raise NotFoundError(f"Revision '{revision_id}' not found")
    artifact = db.get(Artifact, rev.artifact_id)
    if artifact is None:
        raise NotFoundError("Artifact not found")

    if rev.lifecycle_state != LifecycleState.PENDING_APPROVAL.value:
        raise DomainError(f"Revision must be in pending_approval (currently '{rev.lifecycle_state}')")

    # Check latest security scan did not fail
    latest_scan = db.scalar(
        select(SecurityScan)
        .where(SecurityScan.revision_id == rev.id)
        .order_by(SecurityScan.created_at.desc())
    )
    if latest_scan is not None and latest_scan.result == "failed":
        raise SecurityBlockedError("Cannot approve a revision that failed security scanning")

    is_high_risk = requires_second_approver(RiskLevel(artifact.risk_level))
    if rev.submitted_by and rev.submitted_by == approver_id:
        if is_high_risk or not allow_self_approval_low_risk:
            raise DomainError(
                "Separation of duties: submitter cannot approve their own high-risk or restricted release",
                code="self_approval_forbidden",
            )

    approval = db.scalar(select(Approval).where(Approval.revision_id == rev.id, Approval.decision == "pending"))
    if approval is None:
        approval = Approval(
            target_type="artifact_revision",
            target_id=artifact.id,
            revision_id=rev.id,
            change_digest=rev.manifest_digest,
            requested_by=rev.submitted_by or approver_id,
            require_second_approver=is_high_risk,
            decision="pending",
            reason=reason,
        )
        db.add(approval)
        db.flush()

    if approval.require_second_approver and approval.approver_id is None:
        approval.approver_id = approver_id
        approval.reason = reason
        rev.approved_by = approver_id
        record_admin_audit(
            db,
            actor_id=approver_id,
            actor_role=approver_role,
            action="release.first_approval",
            target_type="artifact_revision",
            target_id=rev.id,
            after_state={"approver_id": approver_id, "awaiting_second_approver": True},
            reason=reason,
            approval_id=approval.id,
            request_id=request_id,
        )
        db.flush()
        return rev

    if approval.require_second_approver and approval.approver_id == approver_id:
        raise DomainError("Second approver must be distinct from the first approver", code="duplicate_approver")

    if approval.require_second_approver:
        approval.second_approver_id = approver_id
    else:
        approval.approver_id = approver_id
    approval.decision = "approved"
    approval.decided_at = utcnow()
    approval.reason = reason
    rev.approved_by = approver_id

    if publish_immediately:
        # Deprecate previous published revision for clean version history
        if artifact.current_revision_id and artifact.current_revision_id != rev.id:
            prev = db.get(ArtifactRevision, artifact.current_revision_id)
            if prev is not None and prev.lifecycle_state == LifecycleState.PUBLISHED.value:
                prev.lifecycle_state = LifecycleState.DEPRECATED.value
        rev.lifecycle_state = LifecycleState.PUBLISHED.value
        rev.published_by = approver_id
        rev.published_at = utcnow()
        artifact.current_revision_id = rev.id
        artifact.global_enabled = True

    record_admin_audit(
        db,
        actor_id=approver_id,
        actor_role=approver_role,
        action="release.published" if publish_immediately else "release.approved",
        target_type="artifact_revision",
        target_id=rev.id,
        after_state={
            "artifact_id": artifact.id,
            "version": rev.version,
            "revision_number": rev.revision_number,
            "lifecycle_state": rev.lifecycle_state,
        },
        reason=reason,
        approval_id=approval.id,
        request_id=request_id,
        outbox_event_type="catalogue.published" if publish_immediately else None,
        outbox_payload={"artifact_id": artifact.id, "revision_id": rev.id},
    )
    db.flush()
    return rev


def reject_revision(
    db: Session,
    *,
    revision_id: str,
    actor_id: str,
    actor_role: str,
    reason: str,
    request_id: str,
) -> ArtifactRevision:
    if not reason.strip():
        raise DomainError("Rejection reason is required", code="reason_required")
    rev = db.get(ArtifactRevision, revision_id)
    if rev is None:
        raise NotFoundError("Revision not found")
    before_state = rev.lifecycle_state
    assert_lifecycle_transition(LifecycleState(before_state), LifecycleState.REJECTED)
    rev.lifecycle_state = LifecycleState.REJECTED.value
    rev.revoked_reason = reason

    approval = db.scalar(select(Approval).where(Approval.revision_id == rev.id, Approval.decision == "pending"))
    if approval is not None:
        approval.decision = "rejected"
        approval.approver_id = actor_id
        approval.decided_at = utcnow()
        approval.reason = reason

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="release.rejected",
        target_type="artifact_revision",
        target_id=rev.id,
        before_state={"lifecycle_state": before_state},
        after_state={"lifecycle_state": rev.lifecycle_state},
        reason=reason,
        request_id=request_id,
    )
    db.flush()
    return rev


def revoke_revision(
    db: Session,
    *,
    revision_id: str,
    actor_id: str,
    actor_role: str,
    reason: str,
    request_id: str,
) -> ArtifactRevision:
    if not reason.strip():
        raise DomainError("Revocation reason is required", code="reason_required")
    rev = db.get(ArtifactRevision, revision_id)
    if rev is None:
        raise NotFoundError("Revision not found")
    before_state = rev.lifecycle_state
    assert_lifecycle_transition(LifecycleState(before_state), LifecycleState.REVOKED)
    rev.lifecycle_state = LifecycleState.REVOKED.value
    rev.revoked_by = actor_id
    rev.revoked_reason = reason

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="release.revoked",
        target_type="artifact_revision",
        target_id=rev.id,
        before_state={"lifecycle_state": before_state},
        after_state={"lifecycle_state": rev.lifecycle_state},
        reason=reason,
        request_id=request_id,
        outbox_event_type="policy.invalidated",
        outbox_payload={"artifact_id": rev.artifact_id, "revision_id": rev.id},
    )
    db.flush()
    return rev


def rollback_artifact(
    db: Session,
    *,
    artifact_id: str,
    target_revision_id: str,
    actor_id: str,
    actor_role: str,
    reason: str,
    request_id: str,
) -> Artifact:
    """Roll back active artifact pointer to a prior immutable revision."""
    if not reason.strip():
        raise DomainError("Rollback reason is required", code="reason_required")
    artifact = db.get(Artifact, artifact_id)
    if artifact is None:
        raise NotFoundError(f"Artifact '{artifact_id}' not found")
    target = db.get(ArtifactRevision, target_revision_id)
    if target is None or target.artifact_id != artifact_id:
        raise NotFoundError(f"Target revision '{target_revision_id}' not found for '{artifact_id}'")
    if target.lifecycle_state == LifecycleState.REVOKED.value:
        raise DomainError("Cannot roll back to a revoked revision", code="cannot_rollback_to_revoked")
    if target.lifecycle_state not in {LifecycleState.PUBLISHED.value, LifecycleState.DEPRECATED.value}:
        raise DomainError("Target revision must have been previously published", code="invalid_rollback_target")

    prev_rev_id = artifact.current_revision_id
    if prev_rev_id and prev_rev_id != target.id:
        prev_rev = db.get(ArtifactRevision, prev_rev_id)
        if prev_rev and prev_rev.lifecycle_state == LifecycleState.PUBLISHED.value:
            prev_rev.lifecycle_state = LifecycleState.DEPRECATED.value

    target.lifecycle_state = LifecycleState.PUBLISHED.value
    artifact.current_revision_id = target.id
    artifact.global_enabled = True

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="release.rollback",
        target_type="artifact",
        target_id=artifact_id,
        before_state={"current_revision_id": prev_rev_id},
        after_state={"current_revision_id": target.id, "version": target.version, "revision_number": target.revision_number},
        reason=reason,
        request_id=request_id,
        outbox_event_type="catalogue.rollback",
        outbox_payload={"artifact_id": artifact_id, "revision_id": target.id},
    )
    db.flush()
    return artifact


def remove_skill(
    db: Session,
    *,
    artifact_id: str,
    actor_id: str,
    actor_role: str,
    reason: str,
    request_id: str,
    purge_draft: bool = False,
    catalog_dir: Path | None = None,
    bundle_root: Path | None = None,
) -> dict[str, Any]:
    """Governed removal of a skill: revokes & disables published skills, or purges unpublished drafts."""
    if not reason.strip():
        raise DomainError("A reason is required to remove a skill", code="reason_required")
    artifact = db.get(Artifact, artifact_id)
    if artifact is None:
        raise NotFoundError(f"Artifact '{artifact_id}' not found")

    revs = list(db.scalars(select(ArtifactRevision).where(ArtifactRevision.artifact_id == artifact_id)).all())
    has_published_history = any(
        r.lifecycle_state in {LifecycleState.PUBLISHED.value, LifecycleState.DEPRECATED.value} for r in revs
    )

    if purge_draft and not has_published_history:
        for r in revs:
            if bundle_root and r.bundle_rel_path:
                shutil.rmtree(bundle_root / r.bundle_rel_path, ignore_errors=True)
        if catalog_dir:
            yaml_path = catalog_dir / "skills" / f"{artifact_id}.yaml"
            if yaml_path.exists():
                yaml_path.unlink()
        db.delete(artifact)
        record_admin_audit(
            db,
            actor_id=actor_id,
            actor_role=actor_role,
            action="skill.purged",
            target_type="artifact",
            target_id=artifact_id,
            before_state={"artifact_id": artifact_id},
            after_state={"purged": True},
            reason=reason,
            request_id=request_id,
        )
        db.flush()
        return {"artifact_id": artifact_id, "mode": "purged"}

    artifact.global_enabled = False
    artifact.global_mcp_enabled = False
    artifact.global_download_enabled = False
    for r in revs:
        if r.lifecycle_state in {LifecycleState.PUBLISHED.value, LifecycleState.PENDING_APPROVAL.value, LifecycleState.QUARANTINED.value}:
            r.lifecycle_state = LifecycleState.REVOKED.value
            r.revoked_by = actor_id
            r.revoked_reason = reason

    if catalog_dir:
        yaml_path = catalog_dir / "skills" / f"{artifact_id}.yaml"
        if yaml_path.exists():
            yaml_path.unlink()

    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="skill.removed",
        target_type="artifact",
        target_id=artifact_id,
        before_state={"global_enabled": True},
        after_state={"global_enabled": False, "all_active_revisions": "revoked"},
        reason=reason,
        request_id=request_id,
        outbox_event_type="policy.invalidated",
        outbox_payload={"artifact_id": artifact_id, "action": "removed"},
    )
    db.flush()
    return {"artifact_id": artifact_id, "mode": "revoked_and_disabled"}


def diff_revisions(
    db: Session,
    *,
    base_revision_id: str,
    target_revision_id: str,
    bundle_root: Path,
) -> dict[str, Any]:
    rev_a = db.get(ArtifactRevision, base_revision_id)
    rev_b = db.get(ArtifactRevision, target_revision_id)
    if rev_a is None or rev_b is None:
        raise NotFoundError("One or both revisions not found")

    files_a = {f["path"]: f["size_bytes"] for f in list_bundle_files(bundle_root / rev_a.bundle_rel_path)} if rev_a.bundle_rel_path else {}
    files_b = {f["path"]: f["size_bytes"] for f in list_bundle_files(bundle_root / rev_b.bundle_rel_path)} if rev_b.bundle_rel_path else {}

    added = sorted(set(files_b) - set(files_a))
    removed = sorted(set(files_a) - set(files_b))
    changed = sorted(p for p in (set(files_a) & set(files_b)) if files_a[p] != files_b[p])

    skill_md_diff = ""
    md_a = bundle_root / rev_a.bundle_rel_path / "SKILL.md" if rev_a.bundle_rel_path else None
    md_b = bundle_root / rev_b.bundle_rel_path / "SKILL.md" if rev_b.bundle_rel_path else None
    if md_a and md_b and md_a.is_file() and md_b.is_file():
        lines_a = md_a.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        lines_b = md_b.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        skill_md_diff = "".join(
            difflib.unified_diff(
                lines_a,
                lines_b,
                fromfile=f"{rev_a.version}-rev{rev_a.revision_number}/SKILL.md",
                tofile=f"{rev_b.version}-rev{rev_b.revision_number}/SKILL.md",
            )
        )

    return {
        "base_revision": {"id": rev_a.id, "version": rev_a.version, "revision_number": rev_a.revision_number, "bundle_sha256": rev_a.bundle_sha256},
        "target_revision": {"id": rev_b.id, "version": rev_b.version, "revision_number": rev_b.revision_number, "bundle_sha256": rev_b.bundle_sha256},
        "added_files": added,
        "removed_files": removed,
        "changed_files": changed,
        "skill_md_diff": skill_md_diff,
    }


def link_artifact_dependency(
    db: Session,
    *,
    parent_artifact_id: str,
    child_artifact_id: str,
    relation_type: str,
) -> ArtifactRelation:
    existing = db.scalar(
        select(ArtifactRelation).where(
            ArtifactRelation.parent_artifact_id == parent_artifact_id,
            ArtifactRelation.child_artifact_id == child_artifact_id,
            ArtifactRelation.relation_type == relation_type,
        )
    )
    if existing:
        return existing
    rel = ArtifactRelation(
        parent_artifact_id=parent_artifact_id,
        child_artifact_id=child_artifact_id,
        relation_type=relation_type,
    )
    db.add(rel)
    db.flush()
    return rel
