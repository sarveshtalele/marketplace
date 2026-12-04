"""Typed domain exceptions."""

from __future__ import annotations


class MarketplaceError(Exception):
    """Base error for marketplace operations."""

    status_code: int = 400
    code: str = "marketplace_error"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code


class DomainError(MarketplaceError):
    status_code = 400
    code = "domain_error"


class ValidationError(MarketplaceError):
    status_code = 422
    code = "validation_error"


class SecurityBlockedError(MarketplaceError):
    status_code = 403
    code = "security_blocked"


class PolicyDeniedError(MarketplaceError):
    status_code = 403
    code = "policy_denied"

    def __init__(self, message: str, *, reason_code: str = "deny_default_no_grant") -> None:
        super().__init__(message, code=reason_code, status_code=403)
        self.reason_code = reason_code


class NotFoundError(MarketplaceError):
    status_code = 404
    code = "not_found"


class ConflictError(MarketplaceError):
    status_code = 409
    code = "conflict"
