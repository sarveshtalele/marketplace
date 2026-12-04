# Local Setup & Quick Start

## Prerequisites

- Python 3.12+ and `uv`
- Node.js 20+ and `npm`
- Git and GitHub CLI (`gh auth login`) for syncing private `sarveshtalele/agent-skills`

## Setup Steps

```bash
uv sync --locked --extra dev
npm --prefix frontend ci
cp .env.example .env
uv run alembic upgrade head
uv run python scripts/sync_skills.py --ref 396a68da16d3b4a3629b731c119675e1def3defa
uv run python scripts/validate_catalogue.py --strict
npm --prefix frontend run build
```

## Running Locally

Terminal 1 (Control Plane + Portal UI at `http://127.0.0.1:8765`):
```bash
uv run agent-skills-api
```

Terminal 2 (Remote Streamable HTTP MCP at `http://127.0.0.1:8766/mcp`):
```bash
uv run agent-skills-mcp-remote
```

## PostgreSQL Local Mode (Optional)

```bash
docker compose up -d postgres
MARKETPLACE_DATABASE_URL=postgresql+psycopg://marketplace:marketplace_local_dev@127.0.0.1:5432/marketplace uv run alembic upgrade head
```
