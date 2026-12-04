"""Central Policy Decision Point (PDP) and entitlement management."""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from marketplace.audit import record_admin_audit
from marketplace.auth.service import AuthenticatedPrincipal
from marketplace.domain.enums import (
    ALLOWED_ACTIONS_BY_RESOURCE,
    ActionName,
    ArtifactType,
    LifecycleState,
    PolicyDecisionCode,
    PolicyEffect,
    SubjectType,
)
from marketplace.domain.exceptions import DomainError, NotFoundError
from marketplace.domain.models import PolicyDecision, PolicyTraceStep
from marketplace.infrastructure.db import ensure_utc, utcnow
from marketplace.infrastructure.models import (
    Artifact,
    ArtifactRelation,
    ArtifactRevision,
    Entitlement,
    PlatformSetting,
)

ACTION_REQUIRED_SCOPE: dict[tuple[str, str], str] = {
    (ArtifactType.SKILL.value, ActionName.DISCOVER.value): "marketplace.read",
    (ArtifactType.SKILL.value, ActionName.READ.value): "skill.read",
    (ArtifactType.SKILL.value, ActionName.DOWNLOAD.value): "skill.download",
    (ArtifactType.SKILL.value, ActionName.INSTALL.value): "skill.download",
    (ArtifactType.SKILL.value, ActionName.UPDATE.value): "skill.download",
    (ArtifactType.TOOL.value, ActionName.DISCOVER.value): "marketplace.read",
    (ArtifactType.TOOL.value, ActionName.INVOKE.value): "tool.invoke",
    (ArtifactType.PLUGIN.value, ActionName.DISCOVER.value): "marketplace.read",
    (ArtifactType.PLUGIN.value, ActionName.CONNECT.value): "plugin.connect",
    (ArtifactType.PLUGIN.value, ActionName.INVOKE.value): "plugin.invoke",
    (ArtifactType.MCP_SERVER.value, ActionName.DISCOVER.value): "marketplace.read",
    (ArtifactType.MCP_SERVER.value, ActionName.CONNECT.value): "marketplace.read",
    (ArtifactType.MCP_SERVER.value, ActionName.HEALTH_READ.value): "marketplace.read",
}


def get_setting_bool(db: Session, key: str, default: bool = False) -> bool:
    row = db.get(PlatformSetting, key)
    if row is None:
        return default
    try:
        return bool(json.loads(row.value_json))
    except Exception:
        return default


def get_policy_version(db: Session) -> int:
    row = db.get(PlatformSetting, "policy_version")
    if row is None:
        return 1
    try:
        return int(json.loads(row.value_json))
    except Exception:
        return 1


def bump_policy_version(db: Session, *, actor_id: str) -> int:
    row = db.get(PlatformSetting, "policy_version")
    current = 1
    if row is not None:
        try:
            current = int(json.loads(row.value_json))
        except Exception:
            current = 1
        new_version = current + 1
        row.value_json = json.dumps(new_version)
        row.updated_by = actor_id
        row.updated_at = utcnow()
    else:
        new_version = 2
        db.add(PlatformSetting(key="policy_version", value_json=json.dumps(new_version), updated_by=actor_id))
    db.flush()
    return new_version


def evaluate_policy(
    db: Session,
    *,
    principal: AuthenticatedPrincipal | None,
    resource_type: str,
    resource_id: str,
    action: ActionName | str,
    environment: str = "local",
    allow_unpublished_metadata: bool = False,
    _visited: set[tuple[str, str]] | None = None,
) -> PolicyDecision:
    """Evaluate access for any API, MCP, or download request. Default deny."""
    now = utcnow()
    action_enum = action if isinstance(action, ActionName) else ActionName(action)
    policy_version = get_policy_version(db)
    trace: list[PolicyTraceStep] = []

    def deny(code: PolicyDecisionCode, detail: str, source: str = "none") -> PolicyDecision:
        trace.append(PolicyTraceStep(step=code.value, outcome="deny", detail=detail))
        return PolicyDecision(
            allowed=False,
            reason_code=code,
            reason_detail=detail,
            policy_version=policy_version,
            evaluated_at=now,
            grant_source=source,
            trace=trace,
        )

    # Step 1: Subject authentication
    if principal is None:
        return deny(PolicyDecisionCode.DENY_UNAUTHENTICATED, "No authenticated principal present")
    trace.append(PolicyTraceStep(step="subject_auth", outcome="pass", detail=f"Subject {principal.subject.username}"))

    # Step 2: Subject status
    if principal.subject.status != "active":
        return deny(PolicyDecisionCode.DENY_SUBJECT_DISABLED, f"Subject status is '{principal.subject.status}'")
    trace.append(PolicyTraceStep(step="subject_active", outcome="pass", detail="Subject account is active"))

    # Step 3: Token scope validation (when bearer-authenticated)
    required_scope = ACTION_REQUIRED_SCOPE.get((resource_type, action_enum.value))
    if required_scope and not principal.has_scope(required_scope):
        return deny(
            PolicyDecisionCode.DENY_INVALID_SCOPE,
            f"Token lacks required scope '{required_scope}' for {resource_type}:{action_enum.value}",
        )
    if required_scope:
        trace.append(PolicyTraceStep(step="token_scope", outcome="pass", detail=f"Scope '{required_scope}' satisfied"))

    # Step 4: Global kill switches (cannot be bypassed by any role)
    if get_setting_bool(db, "global_kill_switch", False):
        return deny(PolicyDecisionCode.DENY_GLOBAL_KILL_SWITCH, "Global emergency kill switch is active", "kill_switch")
    if action_enum in {ActionName.INVOKE, ActionName.CONNECT} and get_setting_bool(db, "global_mcp_kill_switch", False):
        return deny(PolicyDecisionCode.DENY_GLOBAL_KILL_SWITCH, "Global MCP kill switch is active", "kill_switch")
    if action_enum in {ActionName.DOWNLOAD, ActionName.INSTALL, ActionName.UPDATE} and get_setting_bool(
        db, "global_download_kill_switch", False
    ):
        return deny(PolicyDecisionCode.DENY_GLOBAL_KILL_SWITCH, "Global download kill switch is active", "kill_switch")
    trace.append(PolicyTraceStep(step="global_kill_switch", outcome="pass", detail="No global kill switch active"))

    # Step 5: Artifact existence and artifact-level switches
    artifact = db.get(Artifact, resource_id)
    if artifact is None or artifact.artifact_type != resource_type:
        return deny(PolicyDecisionCode.DENY_ARTIFACT_NOT_FOUND, f"{resource_type} '{resource_id}' does not exist")

    if not artifact.global_enabled and action_enum != ActionName.ADMINISTER:
        return deny(PolicyDecisionCode.DENY_ARTIFACT_DISABLED, f"Artifact '{resource_id}' is globally disabled", "kill_switch")
    if action_enum in {ActionName.INVOKE, ActionName.CONNECT} and not artifact.global_mcp_enabled:
        return deny(
            PolicyDecisionCode.DENY_ARTIFACT_DISABLED,
            f"MCP execution/connection disabled for '{resource_id}'",
            "kill_switch",
        )
    if action_enum in {ActionName.DOWNLOAD, ActionName.INSTALL, ActionName.UPDATE} and not artifact.global_download_enabled:
        return deny(
            PolicyDecisionCode.DENY_ARTIFACT_DISABLED,
            f"Download disabled for '{resource_id}'",
            "kill_switch",
        )

    # Step 6: Revision publication state
    revision = db.get(ArtifactRevision, artifact.current_revision_id) if artifact.current_revision_id else None
    if revision is None:
        if not (allow_unpublished_metadata and action_enum == ActionName.DISCOVER):
            return deny(PolicyDecisionCode.DENY_ARTIFACT_NOT_PUBLISHED, f"'{resource_id}' has no active revision")
    else:
        if revision.lifecycle_state == LifecycleState.REVOKED.value:
            return deny(PolicyDecisionCode.DENY_ARTIFACT_REVOKED, f"Revision {revision.version} of '{resource_id}' is revoked")
        if revision.lifecycle_state != LifecycleState.PUBLISHED.value:
            if not (allow_unpublished_metadata and action_enum == ActionName.DISCOVER):
                return deny(
                    PolicyDecisionCode.DENY_ARTIFACT_NOT_PUBLISHED,
                    f"Revision {revision.version} is '{revision.lifecycle_state}', not published",
                )
    trace.append(PolicyTraceStep(step="artifact_state", outcome="pass", detail="Artifact is active and published"))

    # Step 7: Parent chain / required dependencies for execution/connection
    visited = set(_visited or set())
    visited.add((resource_type, resource_id))
    if action_enum in {ActionName.INVOKE, ActionName.CONNECT, ActionName.READ}:
        relations = list(
            db.scalars(select(ArtifactRelation).where(ArtifactRelation.parent_artifact_id == resource_id)).all()
        )
        for rel in relations:
            child = db.get(Artifact, rel.child_artifact_id)
            if child is None:
                return deny(PolicyDecisionCode.DENY_PARENT_DENIED, f"Missing required dependency '{rel.child_artifact_id}'")
            if (child.artifact_type, child.id) in visited:
                continue
            dep_action = (
                ActionName.CONNECT
                if child.artifact_type in {ArtifactType.MCP_SERVER.value, ArtifactType.PLUGIN.value}
                else ActionName.INVOKE
                if child.artifact_type == ArtifactType.TOOL.value
                else ActionName.READ
            )
            if rel.relation_type in {"hosted_by_server", "depends_on_plugin", "depends_on_tool"}:
                child_decision = evaluate_policy(
                    db,
                    principal=principal,
                    resource_type=child.artifact_type,
                    resource_id=child.id,
                    action=dep_action,
                    environment=environment,
                    _visited=visited,
                )
                if not child_decision.allowed:
                    return deny(
                        PolicyDecisionCode.DENY_PARENT_DENIED,
                        f"Required dependency '{child.id}' ({dep_action.value}) denied: {child_decision.reason_code.value}",
                    )
        if relations:
            trace.append(PolicyTraceStep(step="dependency_chain", outcome="pass", detail="Parent/dependency checks passed"))

    # Step 8: Resolve entitlements (user, groups, roles)
    subject_filters = [
        (Entitlement.subject_type == SubjectType.USER.value) & (Entitlement.subject_id == principal.subject.id),
    ]
    if principal.group_ids:
        subject_filters.append(
            (Entitlement.subject_type == SubjectType.GROUP.value) & (Entitlement.subject_id.in_(principal.group_ids))
        )
    if principal.roles:
        subject_filters.append(
            (Entitlement.subject_type == SubjectType.ROLE.value) & (Entitlement.subject_id.in_(principal.roles))
        )

    candidates = list(
        db.scalars(
            select(Entitlement).where(
                Entitlement.revoked_at.is_(None),
                Entitlement.resource_type == resource_type,
                Entitlement.resource_id.in_([resource_id, "*"]),
                Entitlement.action.in_([action_enum.value, "*"]),
                or_(*subject_filters),
            )
        ).all()
    )

    active_allows: list[Entitlement] = []
    active_denies: list[Entitlement] = []
    saw_expired = False
    saw_env_mismatch = False

    for ent in candidates:
        if ent.environment not in {"*", environment}:
            saw_env_mismatch = True
            continue
        valid_from = ensure_utc(ent.valid_from)
        valid_until = ensure_utc(ent.valid_until)
        if valid_from is not None and now < valid_from:
            continue
        if valid_until is not None and now >= valid_until:
            saw_expired = True
            continue
        if ent.effect == PolicyEffect.DENY.value:
            active_denies.append(ent)
        elif ent.effect == PolicyEffect.ALLOW.value:
            active_allows.append(ent)

    # Step 9: Explicit deny takes precedence over allow
    if active_denies:
        first_deny = active_denies[0]
        return deny(
            PolicyDecisionCode.DENY_EXPLICIT_DENY,
            f"Explicit deny ({first_deny.subject_type}:{first_deny.subject_id}): {first_deny.reason}",
            source=first_deny.subject_type,
        )

    # Step 10: Matching allow (break-glass -> direct user -> group -> role)
    if active_allows:
        priority_rank = {
            (True, SubjectType.USER.value): 0,
            (False, SubjectType.USER.value): 1,
            (False, SubjectType.GROUP.value): 2,
            (False, SubjectType.ROLE.value): 3,
        }
        active_allows.sort(key=lambda e: priority_rank.get((e.is_break_glass, e.subject_type), 9))
        winning = active_allows[0]
        if winning.is_break_glass:
            code = PolicyDecisionCode.ALLOW_BREAK_GLASS
            src = "break_glass"
        elif winning.subject_type == SubjectType.USER.value:
            code = PolicyDecisionCode.ALLOW_DIRECT_GRANT
            src = "direct"
        elif winning.subject_type == SubjectType.GROUP.value:
            code = PolicyDecisionCode.ALLOW_GROUP_GRANT
            src = "group"
        else:
            code = PolicyDecisionCode.ALLOW_ROLE_PERMISSION
            src = "role"
        trace.append(PolicyTraceStep(step="entitlement_match", outcome="allow", detail=f"Matched {src} grant {winning.id}"))
        return PolicyDecision(
            allowed=True,
            reason_code=code,
            reason_detail=f"Allowed via {src} grant: {winning.reason}",
            policy_version=policy_version,
            evaluated_at=now,
            matched_grant_id=winning.id,
            grant_source=src,
            trace=trace,
        )

    if saw_expired:
        return deny(PolicyDecisionCode.DENY_GRANT_EXPIRED, "Matching entitlement grant has expired")
    if saw_env_mismatch:
        return deny(PolicyDecisionCode.DENY_ENVIRONMENT_MISMATCH, f"No grant applies to environment '{environment}'")
    return deny(PolicyDecisionCode.DENY_DEFAULT_NO_GRANT, f"No matching entitlement for {resource_type}:{resource_id}:{action_enum.value}")


def grant_entitlement(
    db: Session,
    *,
    subject_type: str,
    subject_id: str,
    resource_type: str,
    resource_id: str,
    action: str,
    effect: str = "allow",
    environment: str = "*",
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
    reason: str,
    approval_id: str | None = None,
    is_break_glass: bool = False,
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> Entitlement:
    if not reason.strip():
        raise DomainError("A reason is required for policy/entitlement mutations", code="reason_required")
    allowed_actions = ALLOWED_ACTIONS_BY_RESOURCE.get(resource_type)
    if allowed_actions is None:
        raise DomainError(f"Unsupported resource_type '{resource_type}'", code="invalid_resource_type")
    if action != "*" and ActionName(action) not in allowed_actions:
        raise DomainError(f"Action '{action}' is invalid for '{resource_type}'", code="invalid_action")
    if effect not in {PolicyEffect.ALLOW.value, PolicyEffect.DENY.value}:
        raise DomainError(f"Invalid policy effect '{effect}'", code="invalid_effect")
    if is_break_glass and valid_until is None:
        raise DomainError("Break-glass entitlements must have an expiration time", code="break_glass_requires_expiry")

    ent = Entitlement(
        subject_type=subject_type,
        subject_id=subject_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        effect=effect,
        valid_from=valid_from,
        valid_until=valid_until,
        environment=environment,
        granted_by=actor_id,
        reason=reason.strip(),
        approval_id=approval_id,
        is_break_glass=is_break_glass,
    )
    db.add(ent)
    db.flush()
    new_ver = bump_policy_version(db, actor_id=actor_id)
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="entitlement.granted",
        target_type="entitlement",
        target_id=ent.id,
        after_state={
            "subject_type": subject_type,
            "subject_id": subject_id,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "action": action,
            "effect": effect,
            "environment": environment,
            "policy_version": new_ver,
        },
        reason=reason,
        approval_id=approval_id,
        request_id=request_id,
        outbox_event_type="policy.invalidated",
        outbox_payload={"policy_version": new_ver, "resource_type": resource_type, "resource_id": resource_id},
    )
    db.flush()
    return ent


def revoke_entitlement(
    db: Session,
    *,
    entitlement_id: str,
    reason: str,
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> Entitlement:
    if not reason.strip():
        raise DomainError("A reason is required to revoke an entitlement", code="reason_required")
    ent = db.get(Entitlement, entitlement_id)
    if ent is None:
        raise NotFoundError(f"Entitlement '{entitlement_id}' not found")
    if ent.revoked_at is not None:
        return ent
    ent.revoked_at = utcnow()
    new_ver = bump_policy_version(db, actor_id=actor_id)
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="entitlement.revoked",
        target_type="entitlement",
        target_id=ent.id,
        before_state={"revoked_at": None, "effect": ent.effect},
        after_state={"revoked_at": ent.revoked_at.isoformat(), "policy_version": new_ver},
        reason=reason,
        request_id=request_id,
        outbox_event_type="policy.invalidated",
        outbox_payload={"policy_version": new_ver, "entitlement_id": ent.id},
    )
    db.flush()
    return ent


def set_kill_switch(
    db: Session,
    *,
    key: str,
    enabled: bool,
    reason: str,
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> None:
    if key not in {"global_kill_switch", "global_mcp_kill_switch", "global_download_kill_switch"}:
        raise DomainError(f"Unknown kill switch '{key}'", code="invalid_setting")
    if not reason.strip():
        raise DomainError("A reason is required to toggle a kill switch", code="reason_required")
    row = db.get(PlatformSetting, key)
    before = json.loads(row.value_json) if row else False
    if row is None:
        row = PlatformSetting(key=key, value_json=json.dumps(enabled), updated_by=actor_id)
        db.add(row)
    else:
        row.value_json = json.dumps(enabled)
        row.updated_by = actor_id
        row.updated_at = utcnow()
    new_ver = bump_policy_version(db, actor_id=actor_id)
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="policy.kill_switch_updated",
        target_type="platform_setting",
        target_id=key,
        before_state={"enabled": before},
        after_state={"enabled": enabled, "policy_version": new_ver},
        reason=reason,
        request_id=request_id,
        outbox_event_type="policy.invalidated",
        outbox_payload={"policy_version": new_ver, "kill_switch": key, "enabled": enabled},
    )
    db.flush()
