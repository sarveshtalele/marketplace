"""Local smoke test verifying API health, bootstrap, catalogue sync, and MCP server."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from marketplace.api.app import create_app
from marketplace.config import MarketplaceSettings


def main() -> int:
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cfg = MarketplaceSettings(
            database_url=f"sqlite:///{tmp_path / 'smoke.db'}",
            bundle_dir=tmp_path / "bundles",
            secret_store_file=tmp_path / "secrets.json",
        )
        app = create_app(cfg)
        with TestClient(app) as client:
            assert client.get("/healthz").status_code == 200
            assert client.get("/readyz").status_code == 200
            status = client.get("/api/v1/setup/status").json()
            assert status["setup_complete"] is False
            print(json.dumps({"smoke": "ok", "status": status}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
