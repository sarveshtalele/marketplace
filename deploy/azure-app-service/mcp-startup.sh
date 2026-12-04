#!/usr/bin/env bash
set -euo pipefail

export PYTHONPATH="${PYTHONPATH:-/home/site/wwwroot/src}"
exec python -m marketplace.mcp.server --host 0.0.0.0 --port "${PORT:-8000}"
