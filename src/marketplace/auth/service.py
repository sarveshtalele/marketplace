"""Cryptographic password hashing, session cookies, opaque bearer tokens, and bootstrap."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from marketplace.audit import record_admin_audit
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.enums import RoleName
from marketplace.domain.exceptions import (
    ConflictError,
    DomainError,
    NotFoundError,
    PolicyDeniedError,
)
from marketplace.domain.models import ROLE_CAPABILITIES
from marketplace.infrastructure.db import ensure_utc, utcnow
from marketplace.infrastructure.models import (
    AccessToken,
    GroupMember,
    Membership,
    OAuthClient,
    PlatformSetting,
    Role,
    RolePermission,
    Subject,
    Tenant,
    WebSession,
)

ALL_SCOPES: tuple[str, ...] = (
    "marketplace.read",
    "skill.read",
    "skill.download",
    "tool.invoke",
    "plugin.connect",
    "plugin.invoke",
    "audit.read",
    "marketplace.admin",
)


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise DomainError("Password must be at least 8 characters", code="weak_password")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(derived).decode("ascii")


def verify_password(password: str, encoded: str | None) -> bool:
    if not encoded or not encoded.startswith("scrypt$"):
        return False
    try:
        _, salt_b64, hash_b64 = encoded.split("$", 2)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except Exception:
        return False
    candidate = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
    return hmac.compare_digest(candidate, expected)


def hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def ensure_seed_defaults(db: Session) -> Tenant:
    """Idempotently seed default tenant, roles, role_permissions, and baseline settings."""
    tenant = db.scalar(select(Tenant).where(Tenant.slug == "default"))
    if tenant is None:
        tenant = Tenant(id="default", slug="default", name="Default Enterprise Workspace", status="active")
        db.add(tenant)
        db.flush()

    for role_enum, capabilities in ROLE_CAPABILITIES.items():
        role = db.get(Role, role_enum.value)
        if role is None:
            role = Role(name=role_enum.value, description=f"Built-in {role_enum.value} role")
            db.add(role)
            db.flush()
        existing_caps = set(
            db.scalars(select(RolePermission.capability).where(RolePermission.role_name == role_enum.value)).all()
        )
        for cap in sorted(capabilities - existing_caps):
            db.add(RolePermission(role_name=role_enum.value, capability=cap))

    default_settings = {
        "global_kill_switch": False,
        "global_mcp_kill_switch": False,
        "global_download_kill_switch": False,
        "policy_version": 1,
    }
    for key, val in default_settings.items():
        if db.get(PlatformSetting, key) is None:
            db.add(PlatformSetting(key=key, value_json=json.dumps(val), updated_by="system"))

    db.flush()
    return tenant


def is_setup_complete(db: Session) -> bool:
    count = db.scalar(select(func.count()).select_from(Subject))
    return bool(count and count > 0)


def bootstrap_first_owner(
    db: Session,
    *,
    username: str,
    email: str,
    display_name: str,
    password: str,
    request_id: str,
) -> Subject:
    """Create the very first platform owner. Race-safe: fails if any subject already exists."""
    tenant = ensure_seed_defaults(db)

    # Marker setting prevents race conditions even under concurrent SQLite/Postgres setup calls
    existing_marker = db.get(PlatformSetting, "initial_owner_provisioned")
    if existing_marker is not None or is_setup_complete(db):
        raise ConflictError("Initial platform owner has already been provisioned", code="already_bootstrapped")

    marker = PlatformSetting(
        key="initial_owner_provisioned",
        value_json=json.dumps({"username": username}),
        updated_by=username,
    )
    db.add(marker)
    try:
        db.flush()
    except Exception as exc:
        raise ConflictError("Initial platform owner has already been provisioned", code="already_bootstrapped") from exc

    owner = Subject(
        username=username.strip(),
        email=email.strip().lower(),
        display_name=display_name.strip(),
        password_hash=hash_password(password),
        issuer="local",
        subject_type="human",
        status="active",
    )
    db.add(owner)
    db.flush()

    db.add(
        Membership(
            tenant_id=tenant.id,
            subject_id=owner.id,
            role_name=RoleName.PLATFORM_OWNER.value,
            team="platform",
        )
    )
    record_admin_audit(
        db,
        tenant_id=tenant.id,
        actor_id=owner.id,
        actor_role=RoleName.PLATFORM_OWNER.value,
        action="platform.bootstrap_owner",
        target_type="subject",
        target_id=owner.id,
        after_state={"username": owner.username, "role": RoleName.PLATFORM_OWNER.value},
        reason="Initial first-run platform owner setup",
        request_id=request_id,
    )
    db.flush()
    return owner


@dataclass(frozen=True)
class AuthenticatedPrincipal:
    subject: Subject
    tenant_id: str
    roles: list[str]
    group_ids: list[str]
    scopes: list[str]
    auth_method: str  # "session" | "bearer"
    client_id: str = "web-portal"
    csrf_token_hash: str | None = None

    @property
    def primary_role(self) -> str:
        return self.roles[0] if self.roles else RoleName.DEVELOPER.value

    def has_capability(self, capability: str) -> bool:
        for role_str in self.roles:
            try:
                role = RoleName(role_str)
            except ValueError:
                continue
            if capability in ROLE_CAPABILITIES.get(role, set()):
                return True
        return False

    def has_scope(self, scope: str) -> bool:
        if self.auth_method == "session":
            return True
        return scope in self.scopes or "marketplace.admin" in self.scopes


def build_principal(
    db: Session,
    subject: Subject,
    *,
    tenant_id: str = "default",
    scopes: list[str] | None = None,
    auth_method: str = "session",
    client_id: str = "web-portal",
    csrf_token_hash: str | None = None,
) -> AuthenticatedPrincipal:
    roles = list(
        db.scalars(
            select(Membership.role_name).where(
                Membership.subject_id == subject.id,
                Membership.tenant_id == tenant_id,
            )
        ).all()
    )
    group_ids = list(
        db.scalars(select(GroupMember.group_id).where(GroupMember.subject_id == subject.id)).all()
    )
    return AuthenticatedPrincipal(
        subject=subject,
        tenant_id=tenant_id,
        roles=roles or [RoleName.DEVELOPER.value],
        group_ids=group_ids,
        scopes=scopes or [],
        auth_method=auth_method,
        client_id=client_id,
        csrf_token_hash=csrf_token_hash,
    )


def create_web_session(
    db: Session,
    *,
    username: str,
    password: str,
    user_agent: str = "",
    settings: MarketplaceSettings | None = None,
) -> tuple[str, str, AuthenticatedPrincipal]:
    cfg = settings or get_settings()
    subject = db.scalar(select(Subject).where(Subject.username == username.strip()))
    if subject is None or not verify_password(password, subject.password_hash):
        raise PolicyDeniedError("Invalid username or password", reason_code="deny_unauthenticated")
    if subject.status != "active":
        raise PolicyDeniedError("Account is disabled or suspended", reason_code="deny_subject_disabled")
    if subject.subject_type == "service":
        raise PolicyDeniedError("Service accounts cannot sign in interactively", reason_code="deny_subject_disabled")

    raw_session = f"sess_{secrets.token_urlsafe(32)}"
    raw_csrf = secrets.token_urlsafe(24)
    now = utcnow()
    session_row = WebSession(
        session_hash=hash_secret(raw_session),
        csrf_token_hash=hash_secret(raw_csrf),
        subject_id=subject.id,
        tenant_id="default",
        user_agent=user_agent[:250],
        expires_at=now + timedelta(hours=cfg.session_ttl_hours),
    )
    subject.last_login_at = now
    db.add(session_row)
    db.flush()
    principal = build_principal(
        db,
        subject,
        tenant_id="default",
        auth_method="session",
        csrf_token_hash=session_row.csrf_token_hash,
    )
    return raw_session, raw_csrf, principal


def authenticate_session_cookie(db: Session, raw_session: str | None) -> AuthenticatedPrincipal | None:
    if not raw_session:
        return None
    row = db.scalar(select(WebSession).where(WebSession.session_hash == hash_secret(raw_session)))
    if row is None or row.revoked_at is not None:
        return None
    expires = ensure_utc(row.expires_at)
    if expires is None or expires <= utcnow():
        return None
    subject = db.get(Subject, row.subject_id)
    if subject is None or subject.status != "active":
        return None
    return build_principal(
        db,
        subject,
        tenant_id=row.tenant_id,
        auth_method="session",
        csrf_token_hash=row.csrf_token_hash,
    )


def revoke_web_session(db: Session, raw_session: str | None) -> None:
    if not raw_session:
        return
    row = db.scalar(select(WebSession).where(WebSession.session_hash == hash_secret(raw_session)))
    if row is not None and row.revoked_at is None:
        row.revoked_at = utcnow()
        db.flush()


def create_access_token(
    db: Session,
    *,
    subject_id: str,
    name: str,
    scopes: list[str],
    ttl_days: int = 30,
    audience: str = "agent-skills-mcp",
    client_id: str | None = None,
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> tuple[str, AccessToken]:
    subject = db.get(Subject, subject_id)
    if subject is None:
        raise NotFoundError("Subject not found")
    invalid = [s for s in scopes if s not in ALL_SCOPES]
    if invalid:
        raise DomainError(f"Unsupported token scopes: {invalid}", code="invalid_scope")

    raw_token = f"mkt_{secrets.token_urlsafe(32)}"
    now = utcnow()
    row = AccessToken(
        token_hash=hash_secret(raw_token),
        jti=str(uuid.uuid4()),
        name=name.strip(),
        subject_id=subject_id,
        client_id=client_id or "personal-cli",
        scopes_json=json.dumps(sorted(set(scopes))),
        audience=audience,
        issued_at=now,
        expires_at=now + timedelta(days=ttl_days),
    )
    db.add(row)
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="token.issued",
        target_type="access_token",
        target_id=row.jti,
        after_state={"subject_id": subject_id, "name": name, "scopes": scopes, "audience": audience},
        reason=f"Issued access token '{name}'",
        request_id=request_id,
    )
    db.flush()
    return raw_token, row


def authenticate_bearer_token(
    db: Session,
    raw_token: str | None,
    *,
    expected_audience: str | None = None,
) -> AuthenticatedPrincipal | None:
    if not raw_token:
        return None
    row = db.scalar(select(AccessToken).where(AccessToken.token_hash == hash_secret(raw_token)))
    if row is None or row.revoked_at is not None:
        return None
    expires = ensure_utc(row.expires_at)
    if expires is None or expires <= utcnow():
        return None
    if expected_audience and row.audience != expected_audience:
        return None
    subject = db.get(Subject, row.subject_id)
    if subject is None or subject.status != "active":
        return None
    row.last_used_at = utcnow()
    db.flush()
    scopes = json.loads(row.scopes_json or "[]")
    return build_principal(
        db,
        subject,
        tenant_id="default",
        scopes=scopes,
        auth_method="bearer",
        client_id=row.client_id or "bearer-client",
    )


def register_oauth_client(
    db: Session,
    *,
    subject_id: str,
    name: str,
    scopes: list[str],
    redirect_uris: list[str],
    actor_id: str,
    actor_role: str,
    request_id: str,
) -> OAuthClient:
    client = OAuthClient(
        client_id=f"cli_{secrets.token_hex(8)}",
        name=name.strip(),
        subject_id=subject_id,
        allowed_scopes_json=json.dumps(sorted(set(scopes))),
        redirect_uris_json=json.dumps(redirect_uris),
        status="active",
    )
    db.add(client)
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="oauth_client.registered",
        target_type="oauth_client",
        target_id=client.client_id,
        after_state={"name": name, "scopes": scopes},
        reason="Registered personal MCP client",
        request_id=request_id,
    )
    db.flush()
    return client
