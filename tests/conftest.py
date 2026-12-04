"""Shared pytest fixtures for isolated local marketplace testing."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marketplace.api.app import create_app
from marketplace.config import MarketplaceSettings
from marketplace.infrastructure.db import DatabaseManager


@pytest.fixture()
def settings(tmp_path: Path) -> MarketplaceSettings:
    repo_root = Path(__file__).resolve().parent.parent
    test_catalog = tmp_path / "catalog"
    shutil.copytree(repo_root / "catalog", test_catalog)
    return MarketplaceSettings(
        env="local",
        database_url=f"sqlite:///{tmp_path / 'test_marketplace.db'}",
        skills_dir=tmp_path / "skills",
        bundle_dir=tmp_path / "bundles",
        catalog_dir=test_catalog,
        schemas_dir=repo_root / "schemas",
        frontend_dist_dir=tmp_path / "no_dist",
        secret_store_file=tmp_path / "secrets.json",
        cookie_secure=False,
    )


@pytest.fixture()
def dbm(settings: MarketplaceSettings) -> DatabaseManager:
    mgr = DatabaseManager(settings)
    mgr.create_all()
    yield mgr
    mgr.engine.dispose()


@pytest.fixture()
def client(settings: MarketplaceSettings) -> TestClient:
    app = create_app(settings)
    with TestClient(app) as tc:
        yield tc


def create_sample_skill_dir(root: Path, skill_id: str = "demo-skill", body: str = "# Demo\nHello") -> Path:
    sdir = root / skill_id
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "SKILL.md").write_text(
        f"---\nname: {skill_id}\ndescription: Demo governed skill\n---\n\n{body}\n",
        encoding="utf-8",
    )
    (sdir / "references").mkdir(exist_ok=True)
    (sdir / "references" / "guide.md").write_text("Reference guide\n", encoding="utf-8")
    return sdir
