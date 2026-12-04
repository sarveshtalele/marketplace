"""Admin routes for users, groups, entitlements, policy simulation, and kill switches."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from marketplace.api.deps import get_request_id, require_capability
from marketplace.audit import record_admin_audit
from marketplace.auth import AuthenticatedPrincipal, build_principal, hash_password
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.enums import ActionName, RoleName
from marketplace.domain.exceptions import ConflictError, DomainError, NotFoundError
from marketplace.infrastructure.db import get_db, utcnow
from marketplace.infrastructure.models import (
    AccessRequest,
    AccessToken,
    Entitlement,
    Group,
    GroupMember,
    Membership,
    PlatformSetting,
    Subject,
    WebSession,
)
from marketplace.policy import (
    evaluate_policy,
    grant_entitlement,
    revoke_entitlement,
    set_kill_switch,
)

router = APIRouter(prefix="/api/v1/admin", tags=["admin-identity"])


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    email: str = Field(min_length=5, max_length=255)
    display_name: str = Field(min_length=2, max_length=128)
    password: str = Field(min_length=8, max_length=128)
    role_name: str = RoleName.DEVELOPER.value
    team: str = "engineering"
    subject_type: str = "human"


class UpdateUserRequest(BaseModel):
    status: str | None = None
    role_name: str | None = None
    reason: str = Field(min_length=3, max_length=500)


class CreateGroupRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=128)
    description: str = ""


class GroupMemberRequest(BaseModel):
    subject_id: str


class CreateEntitlementRequest(BaseModel):
    subject_type: str
    subject_id: str
    resource_type: str
    resource_id: str
    action: str
    effect: str = "allow"
    environment: str = "*"
    valid_until: datetime | None = None
    reason: str = Field(min_length=3, max_length=1000)
    is_break_glass: bool = False


class RevokeEntitlementRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class PolicySimulateRequest(BaseModel):
    subject_id: str
    resource_type: str
    resource_id: str
    action: str
    environment: str = "local"


class KillSwitchRequest(BaseModel):
    key: str
    enabled: bool
    reason: str = Field(min_length=3, max_length=1000)


class DecideAccessRequest(BaseModel):
    decision: str  # approved | denied
    reason: str = Field(min_length=3, max_length=1000)


@router.get("/users")
def list_users(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
) -> dict[str, Any]:
    users = list(db.scalars(select(Subject).order_by(Subject.created_at)).all())
    result = []
    for u in users:
        roles = list(db.scalars(select(Membership.role_name).where(Membership.subject_id == u.id)).all())
        grp_ids = list(db.scalars(select(GroupMember.group_id).where(GroupMember.subject_id == u.id)).all())
        result.append(
            {
                "id": u.id,
                "username": u.username,
                "email": u.email,
                "display_name": u.display_name,
                "subject_type": u.subject_type,
                "status": u.status,
                "roles": roles,
                "group_ids": grp_ids,
                "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
                "created_at": u.created_at.isoformat(),
            }
        )
    return {"users": result, "roles_available": [r.value for r in RoleName]}


@router.post("/users")
def create_user(
    body: CreateUserRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("users.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    if db.scalar(select(Subject).where(Subject.username == body.username.strip())) is not None:
        raise ConflictError(f"Username '{body.username}' already exists")
    if db.scalar(select(Subject).where(Subject.email == body.email.strip().lower())) is not None:
        raise ConflictError(f"Email '{body.email}' already exists")
    RoleName(body.role_name)

    user = Subject(
        username=body.username.strip(),
        email=body.email.strip().lower(),
        display_name=body.display_name.strip(),
        password_hash=hash_password(body.password),
        issuer="local",
        subject_type=body.subject_type,
        status="active",
    )
    db.add(user)
    db.flush()
    db.add(Membership(tenant_id="default", subject_id=user.id, role_name=body.role_name, team=body.team))
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="user.created",
        target_type="subject",
        target_id=user.id,
        after_state={"username": user.username, "role": body.role_name, "subject_type": body.subject_type},
        reason=f"Provisioned {body.role_name} user {user.username}",
        request_id=rid,
    )
    db.commit()
    return {"id": user.id, "username": user.username, "role_name": body.role_name}


@router.patch("/users/{user_id}")
def update_user(
    user_id: str,
    body: UpdateUserRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("users.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    user = db.get(Subject, user_id)
    if user is None:
        raise NotFoundError("User not found")
    before = {"status": user.status}
    if body.status:
        if body.status not in {"active", "suspended", "disabled"}:
            raise DomainError("Invalid user status")
        user.status = body.status
    if body.role_name:
        RoleName(body.role_name)
        db.execute(delete(Membership).where(Membership.subject_id == user.id))
        db.add(Membership(tenant_id="default", subject_id=user.id, role_name=body.role_name, team="default"))
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="user.updated",
        target_type="subject",
        target_id=user.id,
        before_state=before,
        after_state={"status": user.status, "role_name": body.role_name},
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"id": user.id, "status": user.status}


@router.post("/users/{user_id}/revoke-sessions")
def revoke_user_sessions(
    user_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("users.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    now = utcnow()
    for sess in db.scalars(select(WebSession).where(WebSession.subject_id == user_id, WebSession.revoked_at.is_(None))).all():
        sess.revoked_at = now
    for tok in db.scalars(select(AccessToken).where(AccessToken.subject_id == user_id, AccessToken.revoked_at.is_(None))).all():
        tok.revoked_at = now
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="user.sessions_and_tokens_revoked",
        target_type="subject",
        target_id=user_id,
        reason="Administrative session and token revocation",
        request_id=rid,
    )
    db.commit()
    return {"revoked": True, "user_id": user_id}


@router.get("/groups")
def list_groups(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
) -> dict[str, Any]:
    groups = list(db.scalars(select(Group).order_by(Group.slug)).all())
    out = []
    for g in groups:
        member_ids = list(db.scalars(select(GroupMember.subject_id).where(GroupMember.group_id == g.id)).all())
        out.append({"id": g.id, "slug": g.slug, "name": g.name, "description": g.description, "member_ids": member_ids})
    return {"groups": out}


@router.post("/groups")
def create_group(
    body: CreateGroupRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("groups.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    if db.scalar(select(Group).where(Group.slug == body.slug)) is not None:
        raise ConflictError(f"Group '{body.slug}' already exists")
    grp = Group(tenant_id="default", slug=body.slug, name=body.name, description=body.description)
    db.add(grp)
    db.flush()
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="group.created",
        target_type="group",
        target_id=grp.id,
        after_state={"slug": grp.slug, "name": grp.name},
        reason=f"Created group {grp.slug}",
        request_id=rid,
    )
    db.commit()
    return {"id": grp.id, "slug": grp.slug, "name": grp.name}


@router.post("/groups/{group_id}/members")
def add_group_member(
    group_id: str,
    body: GroupMemberRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("groups.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    grp = db.get(Group, group_id)
    if grp is None:
        raise NotFoundError("Group not found")
    existing = db.scalar(
        select(GroupMember).where(GroupMember.group_id == group_id, GroupMember.subject_id == body.subject_id)
    )
    if existing is None:
        db.add(GroupMember(group_id=group_id, subject_id=body.subject_id))
        record_admin_audit(
            db,
            actor_id=principal.subject.id,
            actor_role=principal.primary_role,
            action="group.member_added",
            target_type="group",
            target_id=group_id,
            after_state={"subject_id": body.subject_id},
            reason="Added member to group",
            request_id=rid,
        )
        db.commit()
    return {"group_id": group_id, "subject_id": body.subject_id}


@router.delete("/groups/{group_id}/members/{subject_id}")
def remove_group_member(
    group_id: str,
    subject_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("groups.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    db.execute(delete(GroupMember).where(GroupMember.group_id == group_id, GroupMember.subject_id == subject_id))
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="group.member_removed",
        target_type="group",
        target_id=group_id,
        after_state={"removed_subject_id": subject_id},
        reason="Removed member from group",
        request_id=rid,
    )
    db.commit()
    return {"removed": True}


@router.get("/entitlements")
def list_entitlements(
    include_revoked: bool = False,
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
) -> dict[str, Any]:
    stmt = select(Entitlement).order_by(Entitlement.created_at.desc())
    if not include_revoked:
        stmt = stmt.where(Entitlement.revoked_at.is_(None))
    rows = list(db.scalars(stmt).all())
    return {
        "entitlements": [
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
                "granted_by": e.granted_by,
                "reason": e.reason,
                "is_break_glass": e.is_break_glass,
                "created_at": e.created_at.isoformat(),
                "revoked_at": e.revoked_at.isoformat() if e.revoked_at else None,
            }
            for e in rows
        ]
    }


@router.post("/entitlements")
def create_entitlement(
    body: CreateEntitlementRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("entitlements.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    ent = grant_entitlement(
        db,
        subject_type=body.subject_type,
        subject_id=body.subject_id,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        action=body.action,
        effect=body.effect,
        environment=body.environment,
        valid_until=body.valid_until,
        reason=body.reason,
        is_break_glass=body.is_break_glass,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {"id": ent.id, "effect": ent.effect, "resource_id": ent.resource_id, "action": ent.action}


@router.post("/entitlements/{entitlement_id}/revoke")
def revoke_entitlement_endpoint(
    entitlement_id: str,
    body: RevokeEntitlementRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("entitlements.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    ent = revoke_entitlement(
        db,
        entitlement_id=entitlement_id,
        reason=body.reason,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {"id": ent.id, "revoked_at": ent.revoked_at.isoformat() if ent.revoked_at else None}


@router.post("/access-requests/{req_id}/decide")
def decide_access_request(
    req_id: str,
    body: DecideAccessRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("entitlements.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    req = db.get(AccessRequest, req_id)
    if req is None:
        raise NotFoundError("Access request not found")
    if req.status != "pending":
        raise ConflictError(f"Access request is already '{req.status}'")
    if body.decision not in {"approved", "denied"}:
        raise DomainError("Decision must be 'approved' or 'denied'")

    req.status = body.decision
    req.reviewed_by = principal.subject.id
    req.review_reason = body.reason
    req.reviewed_at = utcnow()

    entitlement_id = None
    if body.decision == "approved":
        ent = grant_entitlement(
            db,
            subject_type="user",
            subject_id=req.requester_id,
            resource_type=req.resource_type,
            resource_id=req.resource_id,
            action=req.action,
            effect="allow",
            environment=req.environment,
            valid_until=utcnow() + timedelta(hours=req.duration_hours),
            reason=f"Approved request {req.id}: {body.reason}",
            actor_id=principal.subject.id,
            actor_role=principal.primary_role,
            request_id=rid,
        )
        entitlement_id = ent.id

    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action=f"access_request.{body.decision}",
        target_type="access_request",
        target_id=req.id,
        after_state={"status": req.status, "entitlement_id": entitlement_id},
        reason=body.reason,
        request_id=rid,
    )
    db.commit()
    return {"id": req.id, "status": req.status, "entitlement_id": entitlement_id}


@router.post("/policies/simulate")
def simulate_policy(
    body: PolicySimulateRequest,
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("policies.simulate")),
) -> dict[str, Any]:
    subject = db.get(Subject, body.subject_id)
    if subject is None:
        raise NotFoundError("Subject not found")
    target_principal = build_principal(db, subject, auth_method="session")
    dec = evaluate_policy(
        db,
        principal=target_principal,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
        action=ActionName(body.action),
        environment=body.environment,
    )
    return {
        "allowed": dec.allowed,
        "reason_code": dec.reason_code.value,
        "reason_detail": dec.reason_detail,
        "policy_version": dec.policy_version,
        "grant_source": dec.grant_source,
        "trace": [{"step": s.step, "outcome": s.outcome, "detail": s.detail} for s in dec.trace],
    }


@router.get("/settings")
def get_admin_settings(
    db: Session = Depends(get_db),
    _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
    settings: MarketplaceSettings = Depends(get_settings),
) -> dict[str, Any]:
    rows = {r.key: json.loads(r.value_json) for r in db.scalars(select(PlatformSetting)).all()}
    return {
        "env": settings.env,
        "auth_mode": settings.auth_mode,
        "public_base_url": settings.public_base_url,
        "remote_mcp_url": settings.remote_mcp_url,
        "source_repo": settings.source_repo,
        "source_pinned_commit": settings.source_pinned_commit,
        "settings": rows,
    }


@router.post("/settings/kill-switches")
def toggle_kill_switch(
    body: KillSwitchRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_capability("security.manage")),
) -> dict[str, Any]:
    rid = get_request_id(request)
    set_kill_switch(
        db,
        key=body.key,
        enabled=body.enabled,
        reason=body.reason,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        request_id=rid,
    )
    db.commit()
    return {"key": body.key, "enabled": body.enabled}
