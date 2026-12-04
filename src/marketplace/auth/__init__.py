"""Auth package exports."""

from marketplace.auth.service import (
    ALL_SCOPES,
    AuthenticatedPrincipal,
    authenticate_bearer_token,
    authenticate_session_cookie,
    bootstrap_first_owner,
    build_principal,
    create_access_token,
    create_web_session,
    ensure_seed_defaults,
    hash_password,
    hash_secret,
    is_setup_complete,
    register_oauth_client,
    revoke_web_session,
    verify_password,
)

__all__ = [
    "ALL_SCOPES",
    "AuthenticatedPrincipal",
    "authenticate_bearer_token",
    "authenticate_session_cookie",
    "bootstrap_first_owner",
    "build_principal",
    "create_access_token",
    "create_web_session",
    "ensure_seed_defaults",
    "hash_password",
    "hash_secret",
    "is_setup_complete",
    "register_oauth_client",
    "revoke_web_session",
    "verify_password",
]
