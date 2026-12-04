# Azure App Service Migration: Kudu ZIP Deploy Runbook

> **Note:** Local development runs first. Only execute this runbook when the Azure deployment phase is explicitly approved.

## Prerequisites

- Build React frontend (`npm --prefix frontend ci && npm --prefix frontend run build`)
- Export locked Python runtime requirements (`uv export --locked --no-dev --extra azure --format requirements-txt -o requirements.txt`)
- Build immutable skills bundle from an approved pinned commit (`python scripts/build_bundle.py`)
- Package `build/portal.zip` and `build/mcp.zip` (`python scripts/package_appservice_zip.py`)

## Deployment (Recommended CLI / Kudu Publish API)

On Linux App Service, the Kudu Zip Push Deploy browser UI is unsupported. Always deploy with `az webapp deploy` or the Kudu `/api/zipdeploy` endpoint:

```bash
az webapp deploy --resource-group <RESOURCE_GROUP> --name <PORTAL_APP> --src-path build/portal.zip --type zip
az webapp deploy --resource-group <RESOURCE_GROUP> --name <MCP_APP> --src-path build/mcp.zip --type zip
```

Verify `/healthz`, `/readyz`, shared PostgreSQL migration head, and matching `bundle-manifest.json` digest on both apps.
