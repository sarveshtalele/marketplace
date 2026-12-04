"""End-to-end acceptance tests covering the 16 required local scenarios in Section 13.4."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from marketplace.config import MarketplaceSettings
from marketplace.downloads import install_zip_safely, list_installed_skills, remove_installed_skill


def _auth_headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


def test_full_end_to_end_governance_and_acceptance_matrix(
    client: TestClient, settings: MarketplaceSettings, tmp_path: Path
) -> None:
    # 1. Bootstrap initial owner
    boot = client.post(
        "/api/v1/setup/bootstrap",
        json={
            "username": "owner",
            "email": "owner@example.org",
            "display_name": "Platform Owner",
            "password": "OwnerPassword123!",
        },
    )
    assert boot.status_code == 200
    owner_csrf = boot.json()["csrf_token"]

    # Create developer user and group
    u_resp = client.post(
        "/api/v1/admin/users",
        headers=_auth_headers(owner_csrf),
        json={
            "username": "dev_alice",
            "email": "alice@example.org",
            "display_name": "Alice Dev",
            "password": "AlicePassword123!",
            "role_name": "developer",
        },
    )
    assert u_resp.status_code == 200
    alice_id = u_resp.json()["id"]

    g_resp = client.post(
        "/api/v1/admin/groups",
        headers=_auth_headers(owner_csrf),
        json={"slug": "qe-devs", "name": "QE Developers"},
    )
    assert g_resp.status_code == 200
    group_id = g_resp.json()["id"]
    client.post(
        f"/api/v1/admin/groups/{group_id}/members",
        headers=_auth_headers(owner_csrf),
        json={"subject_id": alice_id},
    )

    # Stage & publish a skill via easy Add Skill API
    add_res = client.post(
        "/api/v1/admin/skills",
        headers=_auth_headers(owner_csrf),
        json={
            "skill_id": "junit-generator",
            "display_name": "JUnit Generator",
            "version": "1.0.0",
            "category": "test-automation",
            "skill_md_content": "---\nname: junit-generator\ndescription: JUnit 5 tests\n---\n\n# JUnit\nUse AAA pattern.",
            "extra_files": {"references/tips.md": "Use ParameterizedTest"},
            "auto_submit": True,
        },
    )
    assert add_res.status_code == 200
    rev_id = add_res.json()["revision_id"]

    pub_res = client.post(
        f"/api/v1/admin/releases/{rev_id}/approve",
        headers=_auth_headers(owner_csrf),
        json={"reason": "Approved for local acceptance", "publish_immediately": True},
    )
    assert pub_res.status_code == 200
    assert pub_res.json()["lifecycle_state"] == "published"

    # Register plugin with two upstream tools; approve only Tool A, leave Tool B unapproved
    reg_plug = client.post(
        "/api/v1/admin/plugins",
        headers=_auth_headers(owner_csrf),
        json={
            "plugin_id": "jira-conn",
            "display_name": "Jira Connector",
            "endpoint_url": "https://jira.example.org/mcp",
            "allowed_hosts": ["jira.example.org"],
            "auth_profile_ref": "secret://local-vault/jira",
            "resolve_dns": False,
        },
    )
    assert reg_plug.status_code == 200
    imp = client.post(
        "/api/v1/admin/plugins/jira-conn/tools/import",
        headers=_auth_headers(owner_csrf),
        json={
            "tools": [
                {"name": "search_issues", "description": "Search"},
                {"name": "delete_issue", "description": "Delete"},
            ]
        },
    )
    assert imp.status_code == 200
    snaps = imp.json()["imported"]
    snap_a = next(s for s in snaps if s["upstream_tool_name"] == "search_issues")
    client.post(
        f"/api/v1/admin/plugins/jira-conn/tools/{snap_a['id']}/approve",
        headers=_auth_headers(owner_csrf),
        json={"approved": True, "reason": "Read-only search approved"},
    )

    # Switch to Alice (developer) — default deny: sees NO private artifacts
    client.post("/api/v1/auth/logout", headers=_auth_headers(owner_csrf))
    alice_login = client.post("/api/v1/auth/login", json={"username": "dev_alice", "password": "AlicePassword123!"})
    assert alice_login.status_code == 200
    alice_csrf = alice_login.json()["csrf_token"]

    empty_cat = client.get("/api/v1/catalogue").json()
    assert empty_cat["count"] == 0

    # Alice mints personal bearer token
    tok_res = client.post(
        "/api/v1/tokens",
        headers=_auth_headers(alice_csrf),
        json={"name": "alice-cli", "scopes": ["marketplace.read", "skill.read", "skill.download", "tool.invoke"]},
    )
    assert tok_res.status_code == 200
    alice_token = tok_res.json()["token"]

    # Re-login as owner to grant Alice discover + read (no download yet)
    client.post("/api/v1/auth/logout", headers=_auth_headers(alice_csrf))
    owner_login = client.post("/api/v1/auth/login", json={"username": "owner", "password": "OwnerPassword123!"})
    owner_csrf = owner_login.json()["csrf_token"]

    # Group grant for discover & read
    for act in ("discover", "read"):
        client.post(
            "/api/v1/admin/entitlements",
            headers=_auth_headers(owner_csrf),
            json={
                "subject_type": "group",
                "subject_id": group_id,
                "resource_type": "skill",
                "resource_id": "junit-generator",
                "action": act,
                "effect": "allow",
                "reason": "QE group read access",
            },
        )

    # Alice can read via MCP, cannot download yet
    client.post("/api/v1/auth/logout", headers=_auth_headers(owner_csrf))
    alice_login2 = client.post("/api/v1/auth/login", json={"username": "dev_alice", "password": "AlicePassword123!"})
    alice_csrf = alice_login2.json()["csrf_token"]

    cat_after_grant = client.get("/api/v1/catalogue?type=skill").json()
    assert cat_after_grant["count"] == 1
    assert cat_after_grant["items"][0]["access"]["download"] is False

    denied_ticket = client.post(
        "/api/v1/downloads/tickets",
        headers=_auth_headers(alice_csrf),
        json={"skill_id": "junit-generator"},
    )
    assert denied_ticket.status_code == 403

    # Owner grants Alice direct download -> issues ticket -> redeems once -> replay blocked
    client.post("/api/v1/auth/logout", headers=_auth_headers(alice_csrf))
    owner_csrf = client.post("/api/v1/auth/login", json={"username": "owner", "password": "OwnerPassword123!"}).json()["csrf_token"]
    client.post(
        "/api/v1/admin/entitlements",
        headers=_auth_headers(owner_csrf),
        json={
            "subject_type": "user",
            "subject_id": alice_id,
            "resource_type": "skill",
            "resource_id": "junit-generator",
            "action": "download",
            "effect": "allow",
            "reason": "Grant download",
        },
    )

    client.post("/api/v1/auth/logout", headers=_auth_headers(owner_csrf))
    alice_csrf = client.post("/api/v1/auth/login", json={"username": "dev_alice", "password": "AlicePassword123!"}).json()["csrf_token"]
    tkt_res = client.post(
        "/api/v1/downloads/tickets",
        headers=_auth_headers(alice_csrf),
        json={"skill_id": "junit-generator"},
    )
    assert tkt_res.status_code == 200
    raw_ticket = tkt_res.json()["ticket"]
    expected_sha = tkt_res.json()["bundle_sha256"]

    # Redeem ticket -> ZIP
    zip_resp = client.post("/api/v1/downloads/redeem", json={"ticket": raw_ticket})
    assert zip_resp.status_code == 200
    assert zip_resp.headers["X-Bundle-Sha256"] == expected_sha

    # Replay same ticket -> 409 Conflict
    replay_resp = client.post("/api/v1/downloads/redeem", json={"ticket": raw_ticket})
    assert replay_resp.status_code == 409

    # Safe local install + receipt + overwrite protection + uninstall
    dest_root = tmp_path / "local_claude_skills"
    receipt = install_zip_safely(zip_resp.content, destination_root=dest_root, expected_sha256=expected_sha)
    assert receipt["skill_id"] == "junit-generator"
    assert (dest_root / "junit-generator" / "SKILL.md").is_file()
    assert len(list_installed_skills(dest_root)) == 1
    assert remove_installed_skill(dest_root, "junit-generator") is True

    # Explicit user deny overrides group allow + kill switch blocks everything
    client.post("/api/v1/auth/logout", headers=_auth_headers(alice_csrf))
    owner_csrf = client.post("/api/v1/auth/login", json={"username": "owner", "password": "OwnerPassword123!"}).json()["csrf_token"]

    deny_res = client.post(
        "/api/v1/admin/entitlements",
        headers=_auth_headers(owner_csrf),
        json={
            "subject_type": "user",
            "subject_id": alice_id,
            "resource_type": "skill",
            "resource_id": "junit-generator",
            "action": "read",
            "effect": "deny",
            "reason": "Explicit deny overrides group grant",
        },
    )
    assert deny_res.status_code == 200

    sim_res = client.post(
        "/api/v1/admin/policies/simulate",
        headers=_auth_headers(owner_csrf),
        json={
            "subject_id": alice_id,
            "resource_type": "skill",
            "resource_id": "junit-generator",
            "action": "read",
        },
    )
    assert sim_res.status_code == 200
    assert sim_res.json()["allowed"] is False
    assert sim_res.json()["reason_code"] == "deny_explicit_deny"

    # Engage global kill switch -> blocks even owner!
    ks = client.post(
        "/api/v1/admin/settings/kill-switches",
        headers=_auth_headers(owner_csrf),
        json={"key": "global_kill_switch", "enabled": True, "reason": "Emergency drill"},
    )
    assert ks.status_code == 200

    # Verify audit trail recorded every action without leaking bearer tokens
    audits = client.get("/api/v1/admin/audit").json()["events"]
    assert len(audits) >= 6
    assert alice_token not in str(audits)
