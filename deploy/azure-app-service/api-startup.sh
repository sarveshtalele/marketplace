#!/usr/bin/env bash
set -euo pipefail

export PYTHONPATH="${PYTHONPATH:-/home/site/wwwroot/src}"
alembic upgrade head
exec python -m uvicorn marketplace.api.app:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}"
