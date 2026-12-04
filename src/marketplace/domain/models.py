"""Domain rules, role capabilities, and policy models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from marketplace.domain.enums import (
    ALLOWED_LIFECYCLE_TRANSITIONS,
    ActionName,
    LifecycleState,
    PolicyDecisionCode,
    RiskLevel,
    RoleName,
)
from marketplace.domain.exceptions import DomainError

# Administrative metadata capabilities per role.
# IMPORTANT: Admin roles do NOT receive blanket runtime execution (`invoke`, `download`)
# or bypass global kill switches. Execution requires explicit entitlement or time-boxed break-glass.
ROLE_CAPABILITIES: dict[RoleName, set[str]] = {
    RoleName.PLATFORM_OWNER: {
        "users.read",
        "users.manage",
        "groups.manage",
        "roles.manage",
        "entitlements.manage",
        "catalogue.manage",
        "releases.submit",
        "releases.approve",
        "releases.publish",
        "releases.rollback",
        "releases.revoke",
        "tools.manage",
        "plugins.manage",
        "servers.manage",
        "security.read",
        "security.manage",
        "settings.manage",
        "audit.read",
        "audit.export",
        "executions.read",
        "policies.simulate",
    },
    RoleName.SECURITY_ADMIN: {
        "users.read",
        "entitlements.read",
        "releases.review",
        "releases.approve_high_risk",
        "releases.revoke",
        "tools.review",
        "plugins.review",
        "servers.review",
        "security.read",
        "security.manage",
        "settings.security",
        "audit.read",
        "executions.read",
        "policies.simulate",
    },
    RoleName.PUBLISHER: {
        "catalogue.manage",
        "releases.submit",
        "tools.manage_own",
        "plugins.submit",
        "security.view_own",
    },
    RoleName.ACCESS_ADMIN: {
        "users.read",
        "users.manage",
        "groups.manage",
        "entitlements.manage",
        "policies.simulate",
        "executions.read",
    },
    RoleName.APPROVER: {
        "releases.review",
        "releases.approve",
        "entitlements.approve_request",
        "audit.read",
    },
    RoleName.DEVELOPER: {
        "marketplace.browse",
        "access.request",
        "tokens.manage_own",
    },
    RoleName.AUDITOR: {
        "users.read",
        "catalogue.read_metadata",
        "audit.read",
        "audit.export",
        "executions.read",
        "security.read",
    },
    RoleName.SERVICE_ACCOUNT: {
        "mcp.connect",
    },
}


def role_has_capability(role: RoleName, capability: str) -> bool:
    return capability in ROLE_CAPABILITIES.get(role, set())


def assert_lifecycle_transition(current: LifecycleState, target: LifecycleState) -> None:
    allowed = ALLOWED_LIFECYCLE_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise DomainError(
            f"Invalid lifecycle transition from '{current.value}' to '{target.value}'",
            code="invalid_lifecycle_transition",
        )


def requires_second_approver(risk_level: RiskLevel) -> bool:
    return risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}


@dataclass(frozen=True)
class PolicyTraceStep:
    step: str
    outcome: str
    detail: str


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason_code: PolicyDecisionCode
    reason_detail: str
    policy_version: int
    evaluated_at: datetime
    matched_grant_id: str | None = None
    grant_source: str | None = None  # direct, group, role, break_glass, kill_switch, none
    trace: list[PolicyTraceStep] = field(default_factory=list)


@dataclass(frozen=True)
class ActionRequirement:
    resource_type: str
    resource_id: str
    action: ActionName
