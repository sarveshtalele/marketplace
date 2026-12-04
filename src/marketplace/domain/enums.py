"""Core domain enumerations and governance constants."""

from __future__ import annotations

from enum import StrEnum


class ArtifactType(StrEnum):
    SKILL = "skill"
    TOOL = "tool"
    PLUGIN = "plugin"
    MCP_SERVER = "mcp_server"


class LifecycleState(StrEnum):
    DRAFT = "draft"
    QUARANTINED = "quarantined"
    VALIDATING = "validating"
    SECURITY_REVIEW = "security_review"
    PENDING_APPROVAL = "pending_approval"
    PUBLISHED = "published"
    DEPRECATED = "deprecated"
    REVOKED = "revoked"
    REJECTED = "rejected"


ALLOWED_LIFECYCLE_TRANSITIONS: dict[LifecycleState, set[LifecycleState]] = {
    LifecycleState.DRAFT: {LifecycleState.QUARANTINED, LifecycleState.REJECTED},
    LifecycleState.QUARANTINED: {LifecycleState.VALIDATING, LifecycleState.REJECTED, LifecycleState.REVOKED},
    LifecycleState.VALIDATING: {LifecycleState.SECURITY_REVIEW, LifecycleState.REJECTED},
    LifecycleState.SECURITY_REVIEW: {LifecycleState.PENDING_APPROVAL, LifecycleState.REJECTED},
    LifecycleState.PENDING_APPROVAL: {LifecycleState.PUBLISHED, LifecycleState.REJECTED},
    LifecycleState.PUBLISHED: {LifecycleState.DEPRECATED, LifecycleState.REVOKED},
    LifecycleState.DEPRECATED: {LifecycleState.REVOKED, LifecycleState.PUBLISHED},
    LifecycleState.REVOKED: {LifecycleState.DRAFT},
    LifecycleState.REJECTED: {LifecycleState.DRAFT},
}


class RoleName(StrEnum):
    PLATFORM_OWNER = "platform_owner"
    SECURITY_ADMIN = "security_admin"
    PUBLISHER = "publisher"
    ACCESS_ADMIN = "access_admin"
    APPROVER = "approver"
    DEVELOPER = "developer"
    AUDITOR = "auditor"
    SERVICE_ACCOUNT = "service_account"


class ActionName(StrEnum):
    DISCOVER = "discover"
    READ = "read"
    DOWNLOAD = "download"
    INSTALL = "install"
    UPDATE = "update"
    INVOKE = "invoke"
    APPROVE = "approve"
    ADMINISTER = "administer"
    CONNECT = "connect"
    CONFIGURE = "configure"
    HEALTH_READ = "health.read"
    MANAGE_ACCESS = "manage_access"
    READ_METADATA = "read_metadata"
    READ_REDACTED_PAYLOAD = "read_redacted_payload"
    EXPORT = "export"


ALLOWED_ACTIONS_BY_RESOURCE: dict[str, set[ActionName]] = {
    ArtifactType.SKILL: {
        ActionName.DISCOVER,
        ActionName.READ,
        ActionName.DOWNLOAD,
        ActionName.INSTALL,
        ActionName.UPDATE,
        ActionName.ADMINISTER,
    },
    ArtifactType.TOOL: {
        ActionName.DISCOVER,
        ActionName.INVOKE,
        ActionName.APPROVE,
        ActionName.ADMINISTER,
    },
    ArtifactType.PLUGIN: {
        ActionName.DISCOVER,
        ActionName.CONNECT,
        ActionName.INVOKE,
        ActionName.CONFIGURE,
        ActionName.ADMINISTER,
    },
    ArtifactType.MCP_SERVER: {
        ActionName.DISCOVER,
        ActionName.CONNECT,
        ActionName.HEALTH_READ,
        ActionName.ADMINISTER,
    },
    "user_group": {
        ActionName.READ,
        ActionName.MANAGE_ACCESS,
        ActionName.ADMINISTER,
    },
    "audit": {
        ActionName.READ_METADATA,
        ActionName.READ_REDACTED_PAYLOAD,
        ActionName.EXPORT,
    },
}


class SubjectType(StrEnum):
    USER = "user"
    GROUP = "group"
    ROLE = "role"


class PolicyEffect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"


class SideEffectClass(StrEnum):
    READ_ONLY = "read-only"
    WORKSPACE_WRITE = "workspace-write"
    EXTERNAL_WRITE = "external-write"
    EXECUTE = "execute"
    ADMIN = "admin"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class DataClassification(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


class ExecutionMode(StrEnum):
    INSTRUCTION_ONLY = "instruction_only"
    INSTRUCTION_AND_LOCAL_ASSETS = "instruction_and_local_assets"
    APPROVED_REMOTE_HANDLER = "approved_remote_handler"
    UPSTREAM_MCP_DEPENDENCY = "upstream_mcp_dependency"


class PolicyDecisionCode(StrEnum):
    ALLOW_DIRECT_GRANT = "allow_direct_grant"
    ALLOW_GROUP_GRANT = "allow_group_grant"
    ALLOW_ROLE_PERMISSION = "allow_role_permission"
    ALLOW_BREAK_GLASS = "allow_break_glass"
    DENY_UNAUTHENTICATED = "deny_unauthenticated"
    DENY_SUBJECT_DISABLED = "deny_subject_disabled"
    DENY_INVALID_SCOPE = "deny_invalid_scope"
    DENY_ARTIFACT_NOT_FOUND = "deny_artifact_not_found"
    DENY_ARTIFACT_NOT_PUBLISHED = "deny_artifact_not_published"
    DENY_ARTIFACT_REVOKED = "deny_artifact_revoked"
    DENY_GLOBAL_KILL_SWITCH = "deny_global_kill_switch"
    DENY_ARTIFACT_DISABLED = "deny_artifact_disabled"
    DENY_PARENT_DENIED = "deny_parent_denied"
    DENY_EXPLICIT_DENY = "deny_explicit_deny"
    DENY_GRANT_EXPIRED = "deny_grant_expired"
    DENY_ENVIRONMENT_MISMATCH = "deny_environment_mismatch"
    DENY_APPROVAL_REQUIRED = "deny_approval_required"
    DENY_DEFAULT_NO_GRANT = "deny_default_no_grant"
