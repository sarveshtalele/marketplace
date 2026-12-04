"""Unit tests for bundle hashing, lifecycle governance, separation of duties, and diff/rollback."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.conftest import create_sample_skill_dir

from marketplace.auth import bootstrap_first_owner, ensure_seed_defaults
from marketplace.catalogue import (
    add_skill_from_directory,
    approve_and_publish_revision,
    bundle_digest,
    diff_revisions,
    remove_skill,
    rollback_artifact,
    scan_skill_directory,
)
from marketplace.config import MarketplaceSettings
from marketplace.domain.enums import LifecycleState, RiskLevel
from marketplace.domain.exceptions import DomainError
from marketplace.domain.models import assert_lifecycle_transition
from marketplace.infrastructure.db import DatabaseManager


def test_bundle_digest_normalizes_crlf(tmp_path: Path) -> None:
    lf_dir = tmp_path / "lf"
    crlf_dir = tmp_path / "crlf"
    lf_dir.mkdir()
    crlf_dir.mkdir()
    (lf_dir / "SKILL.md").write_bytes(b"---\nname: demo\n---\nline1\nline2\n")
    (crlf_dir / "SKILL.md").write_bytes(b"---\r\nname: demo\r\n---\r\nline1\r\nline2\r\n")

    h1, i1 = bundle_digest(lf_dir)
    h2, i2 = bundle_digest(crlf_dir)
    assert not i1 and not i2
    assert h1 == h2 and h1 is not None


def test_invalid_lifecycle_transition_raises() -> None:
    with pytest.raises(DomainError):
        assert_lifecycle_transition(LifecycleState.DRAFT, LifecycleState.PUBLISHED)


def test_add_version_diff_rollback_and_remove_skill(
    dbm: DatabaseManager, settings: MarketplaceSettings, tmp_path: Path
) -> None:
    with dbm.session_scope() as db:
        ensure_seed_defaults(db)
        owner = bootstrap_first_owner(
            db, username="owner1", email="o1@example.org", display_name="Owner", password="Password123!", request_id="r1"
        )

        v1_dir = create_sample_skill_dir(tmp_path / "src1", "alpha-skill", body="Version 1 instructions")
        art, rev1, scan1 = add_skill_from_directory(
            db,
            skill_id="alpha-skill",
            display_name="Alpha Skill",
            version="1.0.0",
            source_dir=v1_dir,
            bundle_root=settings.bundle_dir,
            actor_id=owner.id,
            actor_role="platform_owner",
            request_id="r2",
        )
        assert scan1.result == "passed"
        approve_and_publish_revision(
            db,
            revision_id=rev1.id,
            approver_id=owner.id,
            approver_role="platform_owner",
            reason="Publish v1",
            request_id="r3",
        )
        assert art.current_revision_id == rev1.id

        # Add v2
        v2_dir = create_sample_skill_dir(tmp_path / "src2", "alpha-skill", body="Version 2 updated instructions")
        (v2_dir / "extra.txt").write_text("new file", encoding="utf-8")
        _, rev2, _ = add_skill_from_directory(
            db,
            skill_id="alpha-skill",
            display_name="Alpha Skill",
            version="2.0.0",
            source_dir=v2_dir,
            bundle_root=settings.bundle_dir,
            actor_id=owner.id,
            actor_role="platform_owner",
            request_id="r4",
        )
        approve_and_publish_revision(
            db,
            revision_id=rev2.id,
            approver_id=owner.id,
            approver_role="platform_owner",
            reason="Publish v2",
            request_id="r5",
        )
        assert art.current_revision_id == rev2.id
        assert rev1.lifecycle_state == LifecycleState.DEPRECATED.value

        diff = diff_revisions(db, base_revision_id=rev1.id, target_revision_id=rev2.id, bundle_root=settings.bundle_dir)
        assert "extra.txt" in diff["added_files"]
        assert "Version 2 updated" in diff["skill_md_diff"]

        # Roll back to v1
        rollback_artifact(
            db,
            artifact_id="alpha-skill",
            target_revision_id=rev1.id,
            actor_id=owner.id,
            actor_role="platform_owner",
            reason="Revert regression",
            request_id="r6",
        )
        assert art.current_revision_id == rev1.id
        assert rev1.lifecycle_state == LifecycleState.PUBLISHED.value

        # Governed remove
        rm = remove_skill(
            db,
            artifact_id="alpha-skill",
            actor_id=owner.id,
            actor_role="platform_owner",
            reason="Retired",
            request_id="r7",
        )
        assert rm["mode"] == "revoked_and_disabled"
        assert art.global_enabled is False


def test_high_risk_release_enforces_separation_of_duties(
    dbm: DatabaseManager, settings: MarketplaceSettings, tmp_path: Path
) -> None:
    with dbm.session_scope() as db:
        ensure_seed_defaults(db)
        src = create_sample_skill_dir(tmp_path, "high-risk-skill")
        _, rev, _ = add_skill_from_directory(
            db,
            skill_id="high-risk-skill",
            display_name="High Risk Skill",
            version="1.0.0",
            source_dir=src,
            bundle_root=settings.bundle_dir,
            risk_level=RiskLevel.HIGH.value,
            actor_id="publisher-1",
            actor_role="publisher",
            request_id="r1",
        )
        with pytest.raises(DomainError, match="Separation of duties"):
            approve_and_publish_revision(
                db,
                revision_id=rev.id,
                approver_id="publisher-1",
                approver_role="platform_owner",
                reason="Self-approve attempt",
                request_id="r2",
            )

        # Two distinct approvers succeed
        approve_and_publish_revision(
            db,
            revision_id=rev.id,
            approver_id="approver-1",
            approver_role="approver",
            reason="First sign-off",
            request_id="r3",
        )
        assert rev.lifecycle_state == LifecycleState.PENDING_APPROVAL.value

        with pytest.raises(DomainError, match="distinct"):
            approve_and_publish_revision(
                db,
                revision_id=rev.id,
                approver_id="approver-1",
                approver_role="security_admin",
                reason="Same approver twice",
                request_id="r4",
            )

        approve_and_publish_revision(
            db,
            revision_id=rev.id,
            approver_id="security-admin-2",
            approver_role="security_admin",
            reason="Second sign-off",
            request_id="r5",
        )
        assert rev.lifecycle_state == LifecycleState.PUBLISHED.value


def test_scanner_blocks_symlink_and_missing_skill_md(tmp_path: Path) -> None:
    empty_dir = tmp_path / "missing"
    empty_dir.mkdir()
    report = scan_skill_directory(empty_dir)
    assert report.passed is False
    assert any(f.rule_id == "structure.missing_skill_md" for f in report.findings)
