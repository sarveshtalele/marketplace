"""Secret redaction and append-only audit / execution event helpers."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from marketplace.infrastructure.db import utcnow
from marketplace.infrastructure.models import AdminAuditEvent, McpExecutionEvent, OutboxEvent

SENSITIVE_KEY_RE = re.compile(
    r"(password|secret|token|authorization|cookie|api[-_]?key|private[-_]?key|credential|bearer|session)",
    re.IGNORECASE,
)
SECRET_VALUE_PATTERNS = [
    re.compile(r"Bearer\s+[A-Za-z0-9._\-+/=]+", re.IGNORECASE),
    re.compile(r"\b(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]+\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\b"),
    re.compile(r"\bmkt_[A-Za-z0-9_\-]{12,}\b"),
]


def redact_string(value: str) -> str:
    redacted = value
    for pattern in SECRET_VALUE_PATTERNS:
        redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def redact_payload(value: Any, *, max_depth: int = 8) -> Any:
    """Recursively redact sensitive keys and token-like values."""
    if max_depth <= 0:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if SENSITIVE_KEY_RE.search(key_str):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = redact_payload(v, max_depth=max_depth - 1)
        return sanitized
    if isinstance(value, list):
        return [redact_payload(item, max_depth=max_depth - 1) for item in value[:50]]
    if isinstance(value, str):
        trimmed = redact_string(value)
        return trimmed[:1000] + ("..." if len(trimmed) > 1000 else "")
    return value


def digest_payload(value: Any) -> str:
    serialized = json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def summarize_redacted_json(value: Any, *, max_chars: int = 512) -> str:
    safe = redact_payload(value)
    dumped = json.dumps(safe, sort_keys=True, default=str)
    if len(dumped) > max_chars:
        return dumped[:max_chars] + "..."
    return dumped


def record_admin_audit(
    db: Session,
    *,
    tenant_id: str = "default",
    actor_id: str,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: str,
    before_state: Any = None,
    after_state: Any = None,
    reason: str = "",
    approval_id: str | None = None,
    request_id: str,
    source_ip: str = "",
    outbox_event_type: str | None = None,
    outbox_payload: dict[str, Any] | None = None,
) -> AdminAuditEvent:
    """Append an admin audit event (and optional outbox event) inside the active transaction."""
    event = AdminAuditEvent(
        tenant_id=tenant_id,
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before_state_redacted=json.dumps(redact_payload(before_state or {}), sort_keys=True, default=str),
        after_state_redacted=json.dumps(redact_payload(after_state or {}), sort_keys=True, default=str),
        reason=redact_string(reason),
        approval_id=approval_id,
        request_id=request_id,
        source_ip_if_permitted=source_ip,
        created_at=utcnow(),
    )
    db.add(event)
    if outbox_event_type:
        db.add(
            OutboxEvent(
                event_type=outbox_event_type,
                payload_json=json.dumps(redact_payload(outbox_payload or {}), sort_keys=True, default=str),
                created_at=utcnow(),
            )
        )
    return event


def record_mcp_execution(
    db: Session,
    *,
    tenant_id: str = "default",
    subject_id: str,
    client_id: str,
    mcp_server_id: str = "agent-skills-mcp",
    mcp_method: str,
    mcp_session_hash: str = "",
    artifact_type: str = "",
    artifact_id: str = "",
    artifact_revision_id: str = "",
    tool_id: str = "",
    trace_id: str,
    request_id: str,
    policy_decision: str,
    policy_reason: str,
    outcome: str,
    error_code: str = "",
    started_at: datetime,
    completed_at: datetime | None = None,
    duration_ms: int = 0,
    input_payload: Any = None,
    output_bytes: int = 0,
    artifact_pointer: str = "",
    environment: str = "local",
) -> McpExecutionEvent:
    """Append a correlated MCP execution event with secret-redacted metadata."""
    done_at = completed_at or utcnow()
    event = McpExecutionEvent(
        tenant_id=tenant_id,
        subject_id=subject_id,
        client_id=client_id,
        mcp_server_id=mcp_server_id,
        mcp_method=mcp_method,
        mcp_session_hash=mcp_session_hash,
        artifact_type=artifact_type,
        artifact_id=artifact_id,
        artifact_revision_id=artifact_revision_id,
        tool_id=tool_id,
        trace_id=trace_id,
        request_id=request_id,
        policy_decision=policy_decision,
        policy_reason=policy_reason,
        outcome=outcome,
        error_code=error_code,
        started_at=started_at,
        completed_at=done_at,
        duration_ms=duration_ms,
        input_digest=digest_payload(input_payload if input_payload is not None else {}),
        redacted_input_summary=summarize_redacted_json(input_payload if input_payload is not None else {}),
        output_bytes=output_bytes,
        artifact_pointer=artifact_pointer,
        environment=environment,
    )
    db.add(event)
    return event
