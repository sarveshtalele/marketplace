# Governance Model

## Roles & Separation of Duties

- `platform_owner`, `security_admin`, `publisher`, `access_admin`, `approver`, `developer`, `auditor`, `service_account`.
- Administrative metadata permissions are separated from runtime execution (`invoke`, `download`).
- High-risk and critical releases require a second distinct approver (`submitter != approver1 != approver2`).
- Global kill switches (`global_kill_switch`, `global_mcp_kill_switch`, `global_download_kill_switch`) apply to all principals without exception.

## Lifecycle State Machine

`draft` -> `quarantined` -> `validating` -> `security_review` -> `pending_approval` -> `published` -> `deprecated` / `revoked`.

Published revisions are immutable. Rollback updates the active revision pointer (`artifacts.current_revision_id`) to a prior immutable revision rather than mutating published files.

## Default-Deny Policy Sequence

Every API, MCP, and download action evaluates:
1. Authentication & active subject status
2. Bearer token scopes (when token-authenticated)
3. Global & per-artifact kill switches
4. Published revision status
5. Parent/dependency chain (`artifact_relations`)
6. User, group, and role entitlements with environment & validity window checks
7. Explicit `deny` overrides `allow`; default deny if no matching grant
