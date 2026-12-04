"""Tool contract tests and live Streamable HTTP MCP protocol integration tests."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from marketplace.auth import (
    bootstrap_first_owner,
    create_access_token,
    ensure_seed_defaults,
)
from marketplace.catalogue import sync_catalog_manifests_to_db
from marketplace.config import MarketplaceSettings
from marketplace.domain.enums import ActionName, ArtifactType
from marketplace.infrastructure.db import DatabaseManager
from marketplace.infrastructure.models import McpExecutionEvent, ToolContract
from marketplace.mcp import build_mcp_asgi_app
from marketplace.policy import grant_entitlement
from marketplace.tools import run_tool_contract_self_test


def test_all_registered_tool_contracts_pass_self_test(dbm: DatabaseManager, settings: MarketplaceSettings) -> None:
    with dbm.session_scope() as db:
        ensure_seed_defaults(db)
        sync_catalog_manifests_to_db(
            db,
            catalog_dir=settings.catalog_dir,
            schemas_dir=settings.schemas_dir,
            auto_publish_builtin_infra=True,
        )
        contracts = list(db.scalars(select(ToolContract)).all())
        assert len(contracts) == 4
        for contract in contracts:
            res = run_tool_contract_self_test(db, tool_id=contract.artifact_id)
            assert res["status"] == "passed"


@pytest.mark.asyncio
async def test_streamable_http_mcp_handshake_list_call_and_revocation(
    dbm: DatabaseManager, settings: MarketplaceSettings
) -> None:
    with dbm.session_scope() as db:
        ensure_seed_defaults(db)
        sync_catalog_manifests_to_db(
            db,
            catalog_dir=settings.catalog_dir,
            schemas_dir=settings.schemas_dir,
            auto_publish_builtin_infra=True,
        )
        owner = bootstrap_first_owner(
            db, username="owner", email="owner@example.org", display_name="Owner", password="Password123!", request_id="r1"
        )
        raw_token, _ = create_access_token(
            db,
            subject_id=owner.id,
            name="mcp-test",
            scopes=["marketplace.read", "tool.invoke"],
            actor_id=owner.id,
            actor_role="platform_owner",
            request_id="r2",
        )
        # Grant connect on agent-skills-mcp and invoke on junit.generate
        grant_entitlement(
            db,
            subject_type="user",
            subject_id=owner.id,
            resource_type=ArtifactType.MCP_SERVER.value,
            resource_id="agent-skills-mcp",
            action=ActionName.CONNECT.value,
            reason="Allow server connect",
            actor_id=owner.id,
            actor_role="platform_owner",
            request_id="r3",
        )
        ent = grant_entitlement(
            db,
            subject_type="user",
            subject_id=owner.id,
            resource_type=ArtifactType.TOOL.value,
            resource_id="junit.generate",
            action=ActionName.INVOKE.value,
            reason="Allow junit generator",
            actor_id=owner.id,
            actor_role="platform_owner",
            request_id="r4",
        )
        ent_id = ent.id

    mcp_app = build_mcp_asgi_app(settings, dbm, stateless_http=True)
    headers = {
        "Authorization": f"Bearer {raw_token}",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    async with mcp_app.router.lifespan_context(mcp_app):
        transport = httpx.ASGITransport(app=mcp_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8766") as client:
            # Protected resource metadata (RFC 9728 §3.1)
            prm = await client.get("/.well-known/oauth-protected-resource/mcp")
            assert prm.status_code == 200

            # Unauthenticated rejected
            unauth = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert unauth.status_code == 401

            # Query param token rejected
            qtok = await client.post(
                f"/mcp?token={raw_token}",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            )
            assert qtok.status_code == 401

            # Initialize handshake
            init_resp = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest", "version": "1.0"},
                    },
                },
            )
            assert init_resp.status_code == 200

            # tools/list shows junit.generate, hides api_contract.validate (default deny!)
            list_resp = await client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            )
            assert list_resp.status_code == 200
            tool_names = [t["name"] for t in list_resp.json()["result"]["tools"]]
            assert "junit.generate" in tool_names
            assert "api_contract.validate" not in tool_names

            # Authorized call succeeds
            call_ok = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "junit.generate",
                        "arguments": {
                            "package_name": "com.acme.tests",
                            "class_name": "OrderServiceTest",
                            "test_cases": [{"id": "TC1", "title": "Creates order", "category": "positive"}],
                        },
                    },
                },
            )
            assert call_ok.status_code == 200
            result_obj = call_ok.json()["result"]
            assert result_obj["isError"] is False
            assert "public class OrderServiceTest" in result_obj["structuredContent"]["java_source"]

            # Direct call to hidden tool denied
            call_hidden = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "api_contract.validate", "arguments": {"contract": {}}},
                },
            )
            assert call_hidden.status_code == 200
            assert call_hidden.json()["result"]["isError"] is True
            assert call_hidden.json()["result"]["structuredContent"]["reason_code"] == "deny_default_no_grant"

            # Revoke grant and verify next tools/call is denied immediately even without refreshing tools/list
            from marketplace.policy import revoke_entitlement

            with dbm.session_scope() as db:
                revoke_entitlement(
                    db,
                    entitlement_id=ent_id,
                    reason="Access revoked mid-session",
                    actor_id=owner.id,
                    actor_role="platform_owner",
                    request_id="r5",
                )

            call_after_revoke = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "junit.generate",
                        "arguments": {
                            "package_name": "com.acme.tests",
                            "class_name": "OrderServiceTest",
                            "test_cases": [{"id": "TC1", "title": "Creates order", "category": "positive"}],
                        },
                    },
                },
            )
            assert call_after_revoke.status_code == 200
            assert call_after_revoke.json()["result"]["isError"] is True

    with dbm.session_scope() as db:
        events = list(db.scalars(select(McpExecutionEvent)).all())
        assert len(events) >= 3
        assert any(e.policy_decision == "allow" and e.outcome == "success" for e in events)
        assert any(e.policy_decision == "deny" and e.outcome == "denied" for e in events)
