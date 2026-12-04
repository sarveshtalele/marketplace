# Data Model

Schema is managed via Alembic migrations under `migrations/versions/`.

- **Identity**: `tenants`, `subjects`, `roles`, `role_permissions`, `memberships`, `groups`, `group_members`, `invitations`, `web_sessions`, `oauth_clients`, `access_tokens`.
- **Catalogue**: `artifacts`, `artifact_revisions`, `artifact_relations`, `tool_contracts`, `plugin_connections`, `plugin_tool_snapshots`, `catalogue_sources`, `sync_runs`.
- **Governance & Policy**: `entitlements`, `access_requests`, `approvals`, `security_scans`, `security_findings`, `platform_settings`, `download_tickets`.
- **Telemetry & Audit**: `mcp_execution_events`, `admin_audit_events`, `outbox_events`, `rate_limit_buckets`, `usage_counters`.

All sensitive fields are redacted before persistence in `admin_audit_events` and `mcp_execution_events`.
