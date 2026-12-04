"""One-time download tickets, deterministic safe ZIP packaging, and atomic local installer."""

from __future__ import annotations

import io
import json
import secrets
import shutil
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path, PurePosixPath
from typing import Any, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.orm import Session

from marketplace.audit import record_admin_audit
from marketplace.auth.service import AuthenticatedPrincipal, hash_secret
from marketplace.catalogue.hashing import bundle_digest
from marketplace.domain.enums import ActionName, ArtifactType
from marketplace.domain.exceptions import (
    ConflictError,
    DomainError,
    NotFoundError,
    PolicyDeniedError,
    SecurityBlockedError,
)
from marketplace.infrastructure.db import ensure_utc, utcnow
from marketplace.infrastructure.models import Artifact, ArtifactRevision, DownloadTicket
from marketplace.policy.pdp import evaluate_policy

MAX_ZIP_ENTRIES = 2000
MAX_ZIP_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


def issue_download_ticket(
    db: Session,
    *,
    principal: AuthenticatedPrincipal,
    skill_id: str,
    ttl_seconds: int = 300,
    environment: str = "local",
    request_id: str,
) -> tuple[str, DownloadTicket, ArtifactRevision]:
    decision = evaluate_policy(
        db,
        principal=principal,
        resource_type=ArtifactType.SKILL.value,
        resource_id=skill_id,
        action=ActionName.DOWNLOAD,
        environment=environment,
    )
    if not decision.allowed:
        raise PolicyDeniedError(decision.reason_detail, reason_code=decision.reason_code.value)

    artifact = db.get(Artifact, skill_id)
    if artifact is None or not artifact.current_revision_id:
        raise NotFoundError(f"Published skill '{skill_id}' not found")
    rev = db.get(ArtifactRevision, artifact.current_revision_id)
    if rev is None:
        raise NotFoundError(f"Active revision for '{skill_id}' not found")

    raw_ticket = f"tkt_{secrets.token_urlsafe(32)}"
    now = utcnow()
    row = DownloadTicket(
        ticket_hash=hash_secret(raw_ticket),
        subject_id=principal.subject.id,
        artifact_id=skill_id,
        revision_id=rev.id,
        expires_at=now + timedelta(seconds=ttl_seconds),
    )
    db.add(row)
    record_admin_audit(
        db,
        actor_id=principal.subject.id,
        actor_role=principal.primary_role,
        action="download.ticket_issued",
        target_type="artifact_revision",
        target_id=rev.id,
        after_state={"artifact_id": skill_id, "version": rev.version, "ticket_id": row.id},
        reason="Issued single-use download ticket",
        request_id=request_id,
    )
    db.flush()
    return raw_ticket, row, rev


def build_skill_zip_bytes(bundle_dir: Path, *, skill_id: str, rev: ArtifactRevision) -> bytes:
    """Create a deterministic ZIP archive for a skill bundle."""
    if not bundle_dir.exists():
        raise NotFoundError(f"Immutable bundle directory missing for '{skill_id}@{rev.version}'")

    buf = io.BytesIO()
    manifest = {
        "skill_id": skill_id,
        "version": rev.version,
        "revision_number": rev.revision_number,
        "revision_id": rev.id,
        "source_commit": rev.source_commit,
        "bundle_sha256": rev.bundle_sha256,
    }
    root = bundle_dir.resolve()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(".marketplace-manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
        for file_path in sorted(root.rglob("*")):
            if file_path.is_symlink() or not file_path.is_file():
                continue
            rel = file_path.relative_to(root).as_posix()
            zf.writestr(f"{skill_id}/{rel}", file_path.read_bytes())
    return buf.getvalue()


def redeem_download_ticket(
    db: Session,
    *,
    raw_ticket: str,
    bundle_root: Path,
    environment: str = "local",
    request_id: str,
) -> tuple[bytes, dict[str, Any]]:
    """Atomically redeem a single-use ticket after re-evaluating current policy."""
    ticket = db.scalar(select(DownloadTicket).where(DownloadTicket.ticket_hash == hash_secret(raw_ticket)))
    if ticket is None:
        raise NotFoundError("Download ticket is invalid or unknown")
    if ticket.consumed_at is not None:
        raise ConflictError("Download ticket has already been redeemed", code="ticket_already_consumed")

    expires = ensure_utc(ticket.expires_at)
    if expires is None or expires <= utcnow():
        raise PolicyDeniedError("Download ticket has expired", reason_code="ticket_expired")

    from marketplace.auth.service import build_principal
    from marketplace.infrastructure.models import Subject

    subject = db.get(Subject, ticket.subject_id)
    if subject is None:
        raise PolicyDeniedError("Ticket owner no longer exists", reason_code="deny_subject_disabled")
    principal = build_principal(db, subject, auth_method="session")

    # Re-evaluate policy at redemption time!
    decision = evaluate_policy(
        db,
        principal=principal,
        resource_type=ArtifactType.SKILL.value,
        resource_id=ticket.artifact_id,
        action=ActionName.DOWNLOAD,
        environment=environment,
    )
    if not decision.allowed:
        raise PolicyDeniedError(
            f"Access revoked or denied before redemption: {decision.reason_detail}",
            reason_code=decision.reason_code.value,
        )

    rev = db.get(ArtifactRevision, ticket.revision_id)
    if rev is None or rev.lifecycle_state != "published":
        raise PolicyDeniedError("Target skill revision is no longer published", reason_code="deny_artifact_not_published")

    # Atomic single-use update
    now = utcnow()
    result = cast(
        CursorResult[Any],
        db.execute(
            update(DownloadTicket)
            .where(DownloadTicket.id == ticket.id, DownloadTicket.consumed_at.is_(None))
            .values(consumed_at=now)
        ),
    )
    if result.rowcount != 1:
        raise ConflictError("Download ticket was concurrently redeemed", code="ticket_already_consumed")

    bundle_dir = bundle_root / rev.bundle_rel_path
    zip_bytes = build_skill_zip_bytes(bundle_dir, skill_id=ticket.artifact_id, rev=rev)

    record_admin_audit(
        db,
        actor_id=subject.id,
        actor_role=principal.primary_role,
        action="download.ticket_redeemed",
        target_type="artifact_revision",
        target_id=rev.id,
        after_state={"artifact_id": ticket.artifact_id, "version": rev.version, "bundle_sha256": rev.bundle_sha256},
        reason="Redeemed single-use skill package ticket",
        request_id=request_id,
    )
    db.flush()
    return zip_bytes, {
        "skill_id": ticket.artifact_id,
        "version": rev.version,
        "revision_id": rev.id,
        "bundle_sha256": rev.bundle_sha256,
    }


def _validate_zip_member(info: zipfile.ZipInfo) -> PurePosixPath:
    name = info.filename.replace("\\", "/")
    if not name or name.startswith("/"):
        raise SecurityBlockedError(f"Unsafe absolute path in ZIP: {info.filename!r}")
    # Check POSIX symlink mode bits stored in external_attr
    mode = (info.external_attr >> 16) & 0o170000
    if mode == 0o120000:
        raise SecurityBlockedError(f"Symlink entry blocked in ZIP: {info.filename!r}")
    pure = PurePosixPath(name)
    if any(part in ("..", "") for part in pure.parts):
        raise SecurityBlockedError(f"Path traversal blocked in ZIP: {info.filename!r}")
    return pure


def install_zip_safely(
    zip_bytes: bytes,
    *,
    destination_root: Path,
    expected_sha256: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Validate ZIP entries, verify bundle digest, and atomically install into destination_root."""
    destination_root = destination_root.expanduser().resolve()
    destination_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise SecurityBlockedError(f"ZIP exceeds {MAX_ZIP_ENTRIES} entries")

        total_size = 0
        manifest_raw: bytes | None = None
        member_paths: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        for info in infos:
            if info.is_dir():
                continue
            pure = _validate_zip_member(info)
            total_size += info.file_size
            if total_size > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise SecurityBlockedError("ZIP exceeds uncompressed size limit")
            if pure.as_posix() == ".marketplace-manifest.json":
                manifest_raw = zf.read(info)
            else:
                member_paths.append((info, pure))

        if manifest_raw is None:
            raise DomainError("Archive missing .marketplace-manifest.json", code="invalid_archive")
        manifest = json.loads(manifest_raw.decode("utf-8"))
        skill_id = str(manifest["skill_id"])
        bundle_sha = expected_sha256 or str(manifest.get("bundle_sha256") or "")

        with tempfile.TemporaryDirectory(prefix="mkt_install_") as tmp:
            tmp_root = Path(tmp)
            extracted_skill_dir = tmp_root / skill_id
            extracted_skill_dir.mkdir(parents=True, exist_ok=True)

            for info, pure in member_paths:
                if pure.parts[0] != skill_id:
                    raise SecurityBlockedError(f"ZIP entry '{pure}' escapes skill root '{skill_id}'")
                rel = PurePosixPath(*pure.parts[1:])
                target = (extracted_skill_dir / str(rel)).resolve()
                if not target.is_relative_to(extracted_skill_dir.resolve()):
                    raise SecurityBlockedError(f"Path traversal on extract: {pure}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))

            computed_sha, issues = bundle_digest(extracted_skill_dir)
            if issues or not computed_sha:
                raise SecurityBlockedError(f"Extracted bundle failed integrity validation: {issues}")
            if bundle_sha and computed_sha != bundle_sha:
                raise SecurityBlockedError(
                    f"Bundle digest mismatch: expected {bundle_sha}, got {computed_sha}"
                )

            final_dir = destination_root / skill_id
            backup_dir: Path | None = None
            if final_dir.exists():
                if not overwrite:
                    raise ConflictError(
                        f"Skill '{skill_id}' already installed at {final_dir}; pass overwrite=True to update",
                        code="already_installed",
                    )
                backup_dir = destination_root / f".{skill_id}.backup"
                shutil.rmtree(backup_dir, ignore_errors=True)
                shutil.move(str(final_dir), str(backup_dir))

            try:
                shutil.move(str(extracted_skill_dir), str(final_dir))
                receipt = {
                    "skill_id": skill_id,
                    "version": manifest.get("version"),
                    "revision_id": manifest.get("revision_id"),
                    "bundle_sha256": computed_sha,
                    "installed_at": utcnow().isoformat(),
                    "target_dir": str(final_dir),
                }
                (final_dir / ".marketplace-receipt.json").write_text(
                    json.dumps(receipt, indent=2), encoding="utf-8"
                )
                if backup_dir and backup_dir.exists():
                    shutil.rmtree(backup_dir, ignore_errors=True)
                return receipt
            except Exception:
                if backup_dir and backup_dir.exists() and not final_dir.exists():
                    shutil.move(str(backup_dir), str(final_dir))
                raise


def list_installed_skills(destination_root: Path) -> list[dict[str, Any]]:
    root = destination_root.expanduser().resolve()
    if not root.exists():
        return []
    installed: list[dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        receipt_file = child / ".marketplace-receipt.json"
        if receipt_file.is_file():
            try:
                installed.append(json.loads(receipt_file.read_text(encoding="utf-8")))
                continue
            except (OSError, json.JSONDecodeError) as exc:
                installed.append({"skill_id": child.name, "version": "corrupt-receipt", "error": str(exc)})
                continue
        if (child / "SKILL.md").is_file():
            installed.append({"skill_id": child.name, "version": "unmanaged", "target_dir": str(child)})
    return installed


def remove_installed_skill(destination_root: Path, skill_id: str) -> bool:
    root = destination_root.expanduser().resolve()
    target = (root / skill_id).resolve()
    if not target.is_relative_to(root) or target == root:
        raise SecurityBlockedError("Invalid skill path")
    if not target.exists():
        return False
    shutil.rmtree(target)
    return True
