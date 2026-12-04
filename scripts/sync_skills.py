"""Sync pinned commit from sarveshtalele/agent-skills and stage immutable skill revisions."""

from __future__ import annotations

import argparse
import json
import uuid

from marketplace.auth import ensure_seed_defaults
from marketplace.catalogue import clone_or_fetch_pinned_commit, sync_skills_from_source
from marketplace.config import get_settings
from marketplace.infrastructure.db import get_db_manager


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync skills from sarveshtalele/agent-skills at a pinned commit")
    parser.add_argument("--ref", default=None, help="Full commit SHA to sync (defaults to MARKETPLACE_SOURCE_PINNED_COMMIT)")
    parser.add_argument("--no-fetch", action="store_true", help="Use existing local clone without fetching remote")
    parser.add_argument("--no-submit", action="store_true", help="Leave synced revisions in quarantined state")
    args = parser.parse_args()

    cfg = get_settings()
    commit_sha = (args.ref or cfg.source_pinned_commit).strip()
    if not args.no_fetch or not (cfg.skills_dir / "skill-catalog.json").is_file():
        commit_sha = clone_or_fetch_pinned_commit(
            repo_url=cfg.source_repo_url,
            target_dir=cfg.skills_dir,
            commit_sha=commit_sha,
        )

    dbm = get_db_manager()
    dbm.create_all()
    with dbm.session_scope() as db:
        ensure_seed_defaults(db)
        summary = sync_skills_from_source(
            db,
            source_dir=cfg.skills_dir,
            source_repo=cfg.source_repo,
            repo_url=cfg.source_repo_url,
            commit_sha=commit_sha,
            bundle_root=cfg.bundle_dir,
            catalog_dir=cfg.catalog_dir,
            actor_id="sync-script",
            actor_role="publisher",
            request_id=str(uuid.uuid4()),
            auto_submit=not args.no_submit,
        )

    print(json.dumps({"commit_sha": commit_sha, "summary": summary}, indent=2))
    return 1 if summary.get("failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
