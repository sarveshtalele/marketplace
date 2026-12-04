# UI Specification

Implemented under `frontend/src/` and served same-origin at `http://127.0.0.1:8765`:

- **Auth & First-Run Setup**: Cookie-based session (`marketplace_session` HttpOnly) + CSRF header (`X-CSRF-Token`).
- **Overview**: Live KPI counts derived from DB events and revisions.
- **Marketplace**: Skills, Tools, Plugins, MCP Servers tabs; search & filters; `+ Add Skill` modal; Artifact Detail modal with effective policy, immutable revision history + rollback, security scan findings, `SKILL.md` viewer, and governed `Remove Skill`.
- **My Access & Requests**: Effective grants and business-justified access request workflow.
- **Connect MCP & Install**: Client config snippets (Claude Code, VS Code, Claude Desktop), one-time-display personal token generator, and local CLI installer command.
- **Users & Groups / Access Matrix & Policy Simulator / Source Sync & Releases / Tools & Plugins / Observability & Kill Switches**.
