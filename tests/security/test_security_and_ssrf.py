"""Security tests: SSRF guard, secret redaction, ZIP traversal/symlink protection, CSRF, secret scanner."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marketplace.audit import redact_payload
from marketplace.catalogue import scan_skill_directory
from marketplace.domain.exceptions import SecurityBlockedError
from marketplace.downloads import install_zip_safely
from marketplace.plugins import store_secret_reference, validate_plugin_endpoint


@pytest.mark.parametrize(
    "bad_url,hosts",
    [
        ("http://api.example.org/mcp", ["api.example.org"]),
        ("https://localhost/mcp", ["localhost"]),
        ("https://127.0.0.1/mcp", ["127.0.0.1"]),
        ("https://169.254.169.254/latest/meta-data", ["169.254.169.254"]),
        ("https://10.0.0.5/mcp", ["10.0.0.5"]),
        ("https://192.168.1.10/mcp", ["192.168.1.10"]),
        ("https://metadata.google.internal/mcp", ["metadata.google.internal"]),
        ("https://evil.com/mcp", ["approved.example.org"]),
    ],
)
def test_ssrf_blocks_unsafe_plugin_endpoints(bad_url: str, hosts: list[str]) -> None:
    with pytest.raises(SecurityBlockedError):
        validate_plugin_endpoint(bad_url, hosts, resolve_dns=False)


def test_secret_store_is_write_only_and_audit_redacts_secrets(tmp_path: Path) -> None:
    res = store_secret_reference(
        secret_store_file=tmp_path / "secrets.json",
        auth_profile_ref="secret://local-vault/jira",
        secret_value="super-secret-oauth-value",
    )
    assert "super-secret-oauth-value" not in str(res)
    assert res["configured"] is True

    redacted = redact_payload(
        {
            "authorization": "Bearer mkt_1234567890abcdef123456",
            "api_key": "raw-key",
            "note": "ghp_abcdefghijklmnopqrstuvwxyz123456 leaked",
        }
    )
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["api_key"] == "[REDACTED]"
    assert "ghp_" not in redacted["note"]


def test_zip_installer_blocks_traversal_and_symlinks(tmp_path: Path) -> None:
    # 1. Path traversal ZIP
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(".marketplace-manifest.json", '{"skill_id":"demo","version":"1.0.0"}')
        zf.writestr("demo/../../escaped.txt", "pwned")
    with pytest.raises(SecurityBlockedError):
        install_zip_safely(buf.getvalue(), destination_root=tmp_path / "dest")
    assert not (tmp_path / "escaped.txt").exists()

    # 2. Symlink ZIP entry
    buf2 = io.BytesIO()
    with zipfile.ZipFile(buf2, "w") as zf:
        zf.writestr(".marketplace-manifest.json", '{"skill_id":"demo","version":"1.0.0"}')
        info = zipfile.ZipInfo("demo/link")
        info.create_system = 3
        info.external_attr = (0o120777 << 16)
        zf.writestr(info, "/etc/passwd")
    with pytest.raises(SecurityBlockedError):
        install_zip_safely(buf2.getvalue(), destination_root=tmp_path / "dest2")


def test_secret_scanner_blocks_hardcoded_pat(tmp_path: Path) -> None:
    sdir = tmp_path / "leaky-skill"
    sdir.mkdir()
    (sdir / "SKILL.md").write_text("---\nname: leaky-skill\ndescription: test\n---\n", encoding="utf-8")
    (sdir / "config.py").write_text("TOKEN = 'ghp_1234567890abcdef1234567890abcdef1234'\n", encoding="utf-8")
    report = scan_skill_directory(sdir)
    assert report.passed is False
    assert any(f.rule_id == "secret.github_token" for f in report.findings)


def test_csrf_enforced_for_cookie_mutations(client: TestClient) -> None:
    res = client.post(
        "/api/v1/setup/bootstrap",
        json={
            "username": "owner",
            "email": "owner@example.org",
            "display_name": "Owner",
            "password": "Password123!",
        },
    )
    assert res.status_code == 200

    # Mutating call with session cookie but WITHOUT X-CSRF-Token must fail 403
    no_csrf = client.post(
        "/api/v1/tokens",
        json={"name": "tok", "scopes": ["marketplace.read"]},
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"] == "csrf_missing"
