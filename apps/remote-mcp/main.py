"""Remote Streamable HTTP MCP ASGI entrypoint."""

from marketplace.cli import run_mcp
from marketplace.mcp.server import build_mcp_asgi_app

app = build_mcp_asgi_app()

__all__ = ["app", "run_mcp"]

if __name__ == "__main__":
    run_mcp()
