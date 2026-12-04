# Architecture Overview

The Governed Agent Skills Marketplace separates four distinct governance object types:

1. **Skills** (`skill`) — Instruction-led packages from `sarveshtalele/agent-skills` (or locally added skills) verified by bundle SHA-256 and exposed via governed MCP resources and single-use local installer tickets.
2. **Tools** (`tool`) — Callable operations backed by reviewed, allowlisted Python handlers (`src/marketplace/tools/handlers.py`) with strict JSON input/output schemas, rate limits, timeouts, and per-tool authorization.
3. **Plugins / Connectors** (`plugin`) — Governed HTTPS MCP/API connectors with SSRF host/IP allowlists, write-only `secret://` references, and per-tool snapshot approval.
4. **MCP Servers** (`mcp_server`) — Runtime Streamable HTTP endpoints (`/mcp`) publishing filtered `tools/list` and re-evaluating the Policy Decision Point (PDP) on every `tools/call`.

## Trust Boundaries

- **Control Plane (`127.0.0.1:8765`)**: FastAPI + same-origin React SPA (`frontend/dist`), HttpOnly cookies + CSRF protection, personal token issuance, catalogue sync, approvals, and audit views.
- **Remote MCP (`127.0.0.1:8766/mcp`)**: Streamable HTTP ASGI service using the pinned `mcp` SDK (`2026-07-28` target) with RFC 9728 protected-resource metadata (`/.well-known/oauth-protected-resource`).
- **Local Installer (`agent-skills`)**: Developer-side CLI that redeems one-time tickets and verifies archive paths, symlinks, and SHA-256 digests before atomic installation.
