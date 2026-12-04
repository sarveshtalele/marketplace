# ADR 0001 — Governed Marketplace Architecture

**Status:** Accepted  
**Date:** 2026-12-04

## Decision

1. Keep `sarveshtalele/agent-skills` separate from the marketplace code repository and sync read-only at pinned commit SHAs into ignored `var/skills/` and `var/bundles/`.
2. Model Skills, Tools, Plugins, and MCP Servers as distinct typed catalogue objects governed by a single central default-deny PDP.
3. Use Alembic migrations for dual SQLite (local dev) and PostgreSQL (shared/CI/future hosted) compatibility.
4. Keep browser sessions in HttpOnly cookies with CSRF protection and personal MCP credentials as SHA-256 hashed high-entropy opaque bearer tokens.
