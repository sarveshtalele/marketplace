"""Source repository synchronization into quarantined immutable bundle revisions."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.audit import record_admin_audit
from marketplace.catalogue.lifecycle import add_skill_from_directory
from marketplace.domain.enums import ExecutionMode, RiskLevel
from marketplace.domain.exceptions import DomainError, ValidationError
from marketplace.infrastructure.db import utcnow
from marketplace.infrastructure.models import CatalogueSource, SyncRun


def _git_env() -> dict[str, str]:
    safe_keys = ("PATH", "HOME", "TMPDIR", "TMP", "TEMP", "SSH_AUTH_SOCK", "GH_TOKEN", "GITHUB_TOKEN")
    env = {k: os.environ[k] for k in safe_keys if k in os.environ}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    return env


def clone_or_fetch_pinned_commit(
    *,
    repo_url: str,
    target_dir: Path,
    commit_sha: str,
) -> str:
    """Read-only git clone/fetch of a pinned commit SHA without running git hooks."""
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    env = _git_env()
    git_base = ["git", "-c", "core.hooksPath=/dev/null"]

    if not (target_dir / ".git").exists():
        res = subprocess.run(  # noqa: S603
            [*git_base, "clone", "--no-checkout", repo_url, str(target_dir)],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )
        if res.returncode != 0:
            raise DomainError(f"Failed to clone {repo_url}: {res.stderr.strip()}", code="git_clone_failed")
    else:
        res = subprocess.run(  # noqa: S603
            [*git_base, "-C", str(target_dir), "fetch", "--all", "--prune"],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )
        if res.returncode != 0:
            raise DomainError(f"Failed to fetch {repo_url}: {res.stderr.strip()}", code="git_fetch_failed")

    checkout = subprocess.run(  # noqa: S603
        [*git_base, "-C", str(target_dir), "checkout", "--force", commit_sha],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    if checkout.returncode != 0:
        raise DomainError(f"Failed to checkout commit {commit_sha}: {checkout.stderr.strip()}", code="git_checkout_failed")

    rev_parse = subprocess.run(  # noqa: S603
        [*git_base, "-C", str(target_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    return rev_parse.stdout.strip()


def infer_execution_mode(skill_dir: Path) -> str:
    scripts_dir = skill_dir / "scripts"
    if not scripts_dir.exists():
        return ExecutionMode.INSTRUCTION_ONLY.value
    if (scripts_dir / "mcp.json").exists() or (skill_dir / "mcp.json").exists():
        return ExecutionMode.UPSTREAM_MCP_DEPENDENCY.value
    return ExecutionMode.INSTRUCTION_AND_LOCAL_ASSETS.value


def sync_skills_from_source(
    db: Session,
    *,
    source_dir: Path,
    source_repo: str,
    repo_url: str,
    commit_sha: str,
    bundle_root: Path,
    catalog_dir: Path,
    actor_id: str,
    actor_role: str,
    request_id: str,
    auto_submit: bool = True,
) -> dict[str, Any]:
    """Read skill-catalog.json from a synced source directory and stage immutable revisions."""
    catalog_file = source_dir / "skill-catalog.json"
    if not catalog_file.is_file():
        raise ValidationError(f"skill-catalog.json not found in {source_dir}")

    catalog_data = json.loads(catalog_file.read_text(encoding="utf-8"))
    skills = catalog_data.get("skills", [])
    if not isinstance(skills, list) or not skills:
        raise ValidationError("skill-catalog.json contains no skills")

    source_row = db.scalar(select(CatalogueSource).where(CatalogueSource.repo_slug == source_repo))
    if source_row is None:
        source_row = CatalogueSource(
            name="agent-skills-primary",
            repo_slug=source_repo,
            repo_url=repo_url,
            default_branch="main",
            pinned_commit=commit_sha,
            status="synced",
        )
        db.add(source_row)
        db.flush()
    else:
        source_row.pinned_commit = commit_sha
        source_row.last_synced_at = utcnow()
        source_row.status = "synced"

    staged: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for entry in skills:
        skill_id = entry["name"]
        rel_path = entry["path"]
        version = str(entry.get("version", "1.0.0"))
        expected_sha = entry.get("bundle_sha256")
        skill_path = (source_dir / rel_path).resolve()
        if not skill_path.is_relative_to(source_dir.resolve()):
            failed.append({"skill_id": skill_id, "error": "Path traversal in skill-catalog.json"})
            continue

        exec_mode = infer_execution_mode(skill_path)
        display_name = skill_id.replace("-", " ").title()
        category = (entry.get("keywords") or ["general"])[0]
        try:
            _art, rev, scan = add_skill_from_directory(
                db,
                skill_id=skill_id,
                display_name=display_name,
                version=version,
                source_dir=skill_path,
                bundle_root=bundle_root,
                catalog_dir=catalog_dir,
                category=category,
                description=entry.get("description", ""),
                execution_mode=exec_mode,
                risk_level=RiskLevel.LOW.value,
                source_repo=source_repo,
                source_commit=commit_sha,
                expected_sha256=expected_sha,
                auto_submit_for_approval=auto_submit,
                actor_id=actor_id,
                actor_role=actor_role,
                request_id=request_id,
            )
            item = {
                "skill_id": skill_id,
                "version": version,
                "revision_id": rev.id,
                "lifecycle_state": rev.lifecycle_state,
                "scan_result": scan.result,
                "bundle_sha256": rev.bundle_sha256,
            }
            if scan.result == "passed":
                staged.append(item)
            else:
                failed.append(item)
        except Exception as exc:
            if "already exists" in str(exc):
                skipped.append({"skill_id": skill_id, "version": version, "reason": "already_staged"})
            else:
                failed.append({"skill_id": skill_id, "error": str(exc)})

    summary = {
        "total": len(skills),
        "staged": len(staged),
        "skipped": len(skipped),
        "failed": len(failed),
        "details": {"staged": staged, "skipped": skipped, "failed": failed},
    }
    sync_run = SyncRun(
        source_id=source_row.id,
        commit_sha=commit_sha,
        triggered_by=actor_id,
        status="completed" if not failed else "completed_with_findings",
        summary_json=json.dumps(summary),
    )
    db.add(sync_run)
    record_admin_audit(
        db,
        actor_id=actor_id,
        actor_role=actor_role,
        action="catalogue.source_synced",
        target_type="catalogue_source",
        target_id=source_row.id,
        after_state={"commit_sha": commit_sha, "staged": len(staged), "skipped": len(skipped), "failed": len(failed)},
        reason=f"Synced {source_repo}@{commit_sha[:12]}",
        request_id=request_id,
    )
    db.flush()
    return summary
