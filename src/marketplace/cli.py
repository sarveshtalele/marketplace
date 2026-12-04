"""CLI entrypoints for API, Remote MCP, Local Installer, and Skill Governance."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx
import uvicorn

from marketplace.auth import ensure_seed_defaults
from marketplace.catalogue import (
    add_skill_from_directory,
    approve_and_publish_revision,
    remove_skill,
    rollback_artifact,
)
from marketplace.config import get_settings
from marketplace.downloads import install_zip_safely, list_installed_skills, remove_installed_skill
from marketplace.infrastructure.db import get_db_manager


def run_api() -> None:
    cfg = get_settings()
    uvicorn.run("marketplace.api.app:app", host=cfg.host, port=cfg.port, reload=False)


def run_mcp() -> None:
    from marketplace.mcp.server import main as mcp_main

    mcp_main()


def installer_main(argv: list[str] | None = None) -> int:
    """Developer local installer CLI (`agent-skills`). Redeems tickets and writes only to user-chosen dir."""
    parser = argparse.ArgumentParser(prog="agent-skills", description="Local Governed Skill Package Installer")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inst = sub.add_parser("install", help="Redeem a one-time download ticket and install locally")
    p_inst.add_argument("--ticket", required=True, help="One-time download ticket issued by portal/MCP")
    p_inst.add_argument("--api-url", default="http://127.0.0.1:8765", help="Control-plane base URL")
    p_inst.add_argument("--dest", default="~/.claude/skills", help="Local destination skills directory")
    p_inst.add_argument("--overwrite", action="store_true", help="Backup and replace existing installed skill")

    p_list = sub.add_parser("list", help="List locally installed skills with receipts")
    p_list.add_argument("--dest", default="~/.claude/skills")

    p_rem = sub.add_parser("remove", help="Remove a locally installed skill directory")
    p_rem.add_argument("--skill", required=True)
    p_rem.add_argument("--dest", default="~/.claude/skills")

    args = parser.parse_args(argv)

    if args.command == "install":
        url = args.api_url.rstrip("/") + "/api/v1/downloads/redeem"
        resp = httpx.post(url, json={"ticket": args.ticket}, timeout=30.0)
        if resp.status_code != 200:
            print(f"ERROR ({resp.status_code}): {resp.text}", file=sys.stderr)
            return 1
        expected_sha = resp.headers.get("X-Bundle-Sha256")
        receipt = install_zip_safely(
            resp.content,
            destination_root=Path(args.dest),
            expected_sha256=expected_sha,
            overwrite=args.overwrite,
        )
        print(json.dumps(receipt, indent=2))
        return 0

    if args.command == "list":
        print(json.dumps(list_installed_skills(Path(args.dest)), indent=2))
        return 0

    if args.command == "remove":
        removed = remove_installed_skill(Path(args.dest), args.skill)
        print(json.dumps({"skill_id": args.skill, "removed": removed}))
        return 0

    return 1


def admin_main(argv: list[str] | None = None) -> int:
    """Local admin CLI for quick skill add/remove/publish/rollback with full audit trail."""
    parser = argparse.ArgumentParser(prog="marketplace-admin", description="Governed Skill Admin CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_add = sub.add_parser("add-skill", help="Stage a skill directory into immutable marketplace storage")
    p_add.add_argument("--id", required=True)
    p_add.add_argument("--name", required=True)
    p_add.add_argument("--version", required=True)
    p_add.add_argument("--source", required=True)
    p_add.add_argument("--category", default="general")
    p_add.add_argument("--publish", action="store_true", help="Approve and publish immediately (local dev)")

    p_rm = sub.add_parser("remove-skill", help="Revoke/disable or purge a skill")
    p_rm.add_argument("--id", required=True)
    p_rm.add_argument("--reason", required=True)
    p_rm.add_argument("--purge-draft", action="store_true")

    p_rb = sub.add_parser("rollback", help="Roll back an artifact to a prior immutable revision ID")
    p_rb.add_argument("--id", required=True)
    p_rb.add_argument("--revision", required=True)
    p_rb.add_argument("--reason", required=True)

    args = parser.parse_args(argv)
    cfg = get_settings()
    dbm = get_db_manager()
    dbm.create_all()

    with dbm.session_scope() as db:
        ensure_seed_defaults(db)
        if args.command == "add-skill":
            art, rev, scan = add_skill_from_directory(
                db,
                skill_id=args.id,
                display_name=args.name,
                version=args.version,
                source_dir=Path(args.source),
                bundle_root=cfg.bundle_dir,
                catalog_dir=cfg.catalog_dir,
                category=args.category,
                actor_id="cli-admin",
                actor_role="platform_owner",
                request_id="cli-add-skill",
            )
            if args.publish and scan.result == "passed":
                rev = approve_and_publish_revision(
                    db,
                    revision_id=rev.id,
                    approver_id="cli-admin",
                    approver_role="platform_owner",
                    reason="Published via marketplace-admin CLI",
                    request_id="cli-publish",
                )
            print(json.dumps({"artifact_id": art.id, "revision_id": rev.id, "state": rev.lifecycle_state, "scan": scan.result}, indent=2))
            return 0

        if args.command == "remove-skill":
            res = remove_skill(
                db,
                artifact_id=args.id,
                actor_id="cli-admin",
                actor_role="platform_owner",
                reason=args.reason,
                request_id="cli-remove-skill",
                purge_draft=args.purge_draft,
                catalog_dir=cfg.catalog_dir,
                bundle_root=cfg.bundle_dir,
            )
            print(json.dumps(res, indent=2))
            return 0

        if args.command == "rollback":
            art = rollback_artifact(
                db,
                artifact_id=args.id,
                target_revision_id=args.revision,
                actor_id="cli-admin",
                actor_role="platform_owner",
                reason=args.reason,
                request_id="cli-rollback",
            )
            print(json.dumps({"artifact_id": art.id, "current_revision_id": art.current_revision_id}, indent=2))
            return 0

    return 1
