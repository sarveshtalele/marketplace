"""Database Alembic migration up/down and bootstrap race tests."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from marketplace.api.app import create_app
from marketplace.config import MarketplaceSettings


def test_alembic_upgrade_and_downgrade(tmp_path: Path, monkeypatch) -> None:
    db_url = os.environ.get("MARKETPLACE_PG_TEST_URL") or f"sqlite:///{tmp_path / 'alembic_test.db'}"
    monkeypatch.setenv("MARKETPLACE_DATABASE_URL", db_url)

    repo_root = Path(__file__).resolve().parents[2]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


def test_bootstrap_creates_only_one_initial_owner(settings: MarketplaceSettings) -> None:
    app = create_app(settings)
    with TestClient(app) as tc:
        r1 = tc.post(
            "/api/v1/setup/bootstrap",
            json={
                "username": "owner",
                "email": "owner@example.org",
                "display_name": "First Owner",
                "password": "StrongPassword123!",
            },
        )
        assert r1.status_code == 200

        r2 = tc.post(
            "/api/v1/setup/bootstrap",
            json={
                "username": "attacker",
                "email": "attacker@example.org",
                "display_name": "Second Owner",
                "password": "StrongPassword123!",
            },
        )
        assert r2.status_code == 409
        assert r2.json()["error"] == "already_bootstrapped"
