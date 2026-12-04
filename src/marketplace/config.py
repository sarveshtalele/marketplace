"""Runtime configuration for the Governed Agent Skills Marketplace."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class MarketplaceSettings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_prefix="MARKETPLACE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["local", "dev", "staging", "production"] = "local"
    host: str = "127.0.0.1"
    port: int = 8765
    public_base_url: str = "http://127.0.0.1:8765"

    remote_mcp_host: str = "127.0.0.1"
    remote_mcp_port: int = 8766
    remote_mcp_url: str = "http://127.0.0.1:8766/mcp"
    remote_mcp_allowed_hosts: str = "127.0.0.1,127.0.0.1:*,localhost,localhost:*"

    database_url: str = "sqlite:///./var/marketplace.db"
    database_echo: bool = False

    auth_mode: Literal["local", "entra"] = "local"
    session_secret: str = Field(default="local-dev-change-me-32-bytes-minimum-secret")
    session_cookie_name: str = "marketplace_session"
    csrf_cookie_name: str = "marketplace_csrf"
    cookie_secure: bool = False
    session_ttl_hours: int = 12
    download_ticket_ttl_seconds: int = 300
    policy_cache_ttl_seconds: int = 5

    source_repo: str = "sarveshtalele/agent-skills"
    source_repo_url: str = "https://github.com/sarveshtalele/agent-skills.git"
    source_pinned_commit: str = "396a68da16d3b4a3629b731c119675e1def3defa"

    skills_dir: Path = Path("./var/skills/agent-skills")
    bundle_dir: Path = Path("./var/bundles")
    catalog_dir: Path = Path("./catalog")
    schemas_dir: Path = Path("./schemas")
    frontend_dist_dir: Path = Path("./frontend/dist")
    secret_store_file: Path = Path("./var/local_secrets.json")

    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173,http://127.0.0.1:8765"

    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_audience: str = ""

    @property
    def allowed_hosts_list(self) -> list[str]:
        return [item.strip() for item in self.remote_mcp_allowed_hosts.split(",") if item.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache(maxsize=4)
def get_settings() -> MarketplaceSettings:
    """Return cached settings instance."""
    return MarketplaceSettings()
