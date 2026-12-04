# Governed Agent Skills Marketplace

Private, governed marketplace managing **Skills**, **Tools**, **Plugins / Connectors**, and **MCP Server registrations** with immutable versioning, default-deny policy evaluation, Streamable HTTP remote MCP, local CLI installation, and append-only auditability.

> **Source of skills:** [`sarveshtalele/agent-skills`](https://github.com/sarveshtalele/agent-skills) (kept separate and synced read-only at pinned commits into `var/skills/`).

## Quick Start (Local Development)

```bash
# 1. Install Python & frontend dependencies
uv sync --locked --extra dev
npm --prefix frontend ci

# 2. Configure local environment
cp .env.example .env

# 3. Run Alembic database migrations (SQLite default)
uv run alembic upgrade head

# 4. Sync skills from sarveshtalele/agent-skills (pinned commit) & validate catalogue
uv run python scripts/sync_skills.py --ref 396a68da16d3b4a3629b731c119675e1def3defa
uv run python scripts/validate_catalogue.py --strict

# 5. Build React portal
npm --prefix frontend run build

# 6. Start Control Plane + Portal (http://127.0.0.1:8765) and Remote MCP (http://127.0.0.1:8766/mcp)
uv run agent-skills-api
uv run agent-skills-mcp-remote
```

## Easy Skill Management & Governance

```bash
# Add a new skill from a local folder (validates, scans, snapshots, and stages for approval)
uv run python scripts/add_skill.py --id my-skill --name "My Skill" --version 1.0.0 --source ./path/to/my-skill

# Remove / revoke a skill with mandatory audit reason
uv run python scripts/remove_skill.py --id my-skill --reason "Replaced by v2"

# Local developer installer CLI (redeems one-time download ticket)
uv run agent-skills install --ticket <TICKET> --dest ~/.claude/skills
uv run agent-skills list --dest ~/.claude/skills
uv run agent-skills remove --skill <SKILL_ID> --dest ~/.claude/skills
```

## Documentation

See [`docs/`](./docs/) for architecture, governance, data model, UI specification, local setup, and operations guides.
