"""FastAPI control-plane application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from marketplace.api.deps import require_capability
from marketplace.api.routes import admin_governance, admin_identity, auth, catalogue
from marketplace.auth import AuthenticatedPrincipal, ensure_seed_defaults
from marketplace.catalogue import sync_catalog_manifests_to_db
from marketplace.config import MarketplaceSettings, get_settings
from marketplace.domain.exceptions import MarketplaceError
from marketplace.infrastructure.db import get_db_manager, reset_db_manager


def create_app(
    settings: MarketplaceSettings | None = None,
    *,
    create_tables_if_missing: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    dbm = reset_db_manager(cfg) if settings is not None else get_db_manager()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if create_tables_if_missing:
            dbm.create_all()
        with dbm.session_scope() as db:
            ensure_seed_defaults(db)
            if cfg.catalog_dir.exists() and cfg.schemas_dir.exists():
                sync_catalog_manifests_to_db(
                    db,
                    catalog_dir=cfg.catalog_dir,
                    schemas_dir=cfg.schemas_dir,
                    auto_publish_builtin_infra=True,
                )
        yield

    app = FastAPI(
        title="Governed Agent Skills Marketplace",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.dependency_overrides[get_settings] = lambda: cfg

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(MarketplaceError)
    async def handle_marketplace_error(_request: Request, exc: MarketplaceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "detail": str(exc)},
        )

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "service": "control-plane", "env": cfg.env}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        ok = dbm.check_ready()
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"status": "ready" if ok else "degraded", "database": ok},
        )

    @app.get("/api/v1/admin/health")
    def admin_health(
        _principal: AuthenticatedPrincipal = Depends(require_capability("users.read")),
    ) -> dict[str, Any]:
        return {
            "status": "ok",
            "env": cfg.env,
            "database_ready": dbm.check_ready(),
            "database_dialect": "sqlite" if cfg.is_sqlite else "postgresql",
            "skills_dir_exists": cfg.skills_dir.exists(),
            "bundle_dir_exists": cfg.bundle_dir.exists(),
            "frontend_built": (cfg.frontend_dist_dir / "index.html").is_file(),
        }

    app.include_router(auth.router)
    app.include_router(catalogue.router)
    app.include_router(admin_identity.router)
    app.include_router(admin_governance.router)

    # Serve React portal from same origin when built
    dist_dir = Path(cfg.frontend_dist_dir)
    if (dist_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(dist_dir / "assets")), name="frontend-assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> Any:
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"error": "not_found", "detail": "API route not found"})
        index_file = dist_dir / "index.html"
        if index_file.is_file():
            return FileResponse(str(index_file))
        return JSONResponse(
            status_code=200,
            content={
                "service": "Governed Agent Skills Marketplace API",
                "docs": "/docs",
                "note": "Build frontend (`npm --prefix frontend run build`) to serve the web UI here.",
            },
        )

    return app


# Default ASGI app for `uvicorn marketplace.api.app:app`
app = create_app()
