"""Deterministic bundle hashing and safe immutable snapshot utilities."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from pathlib import Path
from typing import Any

from marketplace.domain.exceptions import SecurityBlockedError

MAX_BUNDLE_FILE_BYTES = 5 * 1024 * 1024
MAX_BUNDLE_TOTAL_BYTES = 50 * 1024 * 1024
MAX_BUNDLE_FILES = 2000
FORBIDDEN_DIR_NAMES = {".git", "__pycache__", "node_modules", ".venv", "venv"}
TEXT_SUFFIXES = (".md", ".json", ".txt", ".py", ".yaml", ".yml", ".sh")


def manifest_digest(data: dict[str, Any]) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def bundle_digest(skill_dir: Path) -> tuple[str | None, list[str]]:
    """Hash a skill bundle deterministically matching agent-skills/skill-catalog.json."""
    if skill_dir.is_symlink():
        return None, ["Skill directory itself is a symlink and was not followed"]
    try:
        root = skill_dir.resolve(strict=True)
    except OSError as exc:
        return None, [f"Cannot resolve skill directory: {exc}"]

    files: list[tuple[str, Path, int]] = []
    issues: list[str] = []
    total_bytes = 0

    for current, dirs, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_dirs: list[str] = []
        for dirname in sorted(dirs):
            if dirname in ("__pycache__", ".git"):
                continue
            child = current_path / dirname
            if child.is_symlink():
                issues.append(f"Symlink directory not followed: {child.relative_to(root).as_posix()}")
            else:
                kept_dirs.append(dirname)
        dirs[:] = kept_dirs

        for filename in sorted(filenames):
            if filename.endswith(".pyc") or filename in (".DS_Store", "Thumbs.db"):
                continue
            path = current_path / filename
            rel = path.relative_to(root).as_posix()
            try:
                info = path.lstat()
            except OSError as exc:
                issues.append(f"Cannot inspect {rel}: {exc}")
                continue
            if stat.S_ISLNK(info.st_mode):
                issues.append(f"Symlink not followed: {rel}")
                continue
            if not stat.S_ISREG(info.st_mode):
                issues.append(f"Non-regular bundle entry is not allowed: {rel}")
                continue
            if info.st_size > MAX_BUNDLE_FILE_BYTES:
                issues.append(f"File exceeds {MAX_BUNDLE_FILE_BYTES}-byte limit: {rel}")
                continue
            total_bytes += info.st_size
            if total_bytes > MAX_BUNDLE_TOTAL_BYTES:
                issues.append(f"Bundle exceeds {MAX_BUNDLE_TOTAL_BYTES}-byte total limit")
                break
            files.append((rel, path, info.st_size))
            if len(files) > MAX_BUNDLE_FILES:
                issues.append(f"Bundle exceeds {MAX_BUNDLE_FILES}-file limit")
                break

    if issues:
        return None, issues

    digest = hashlib.sha256()
    digest.update(b"SKILL-CHECKER-BUNDLE\x00v1\x00")
    for rel, path, expected_size in sorted(files, key=lambda item: item[0]):
        content = path.read_bytes()
        if len(content) != expected_size:
            issues.append(f"File changed while hashing: {rel}")
            continue
        content_to_hash = content
        if rel.lower().endswith(TEXT_SUFFIXES) or "skill.md" in rel.lower():
            content_to_hash = content.replace(b"\r\n", b"\n")
        name_bytes = rel.encode("utf-8")
        digest.update(len(name_bytes).to_bytes(8, "big"))
        digest.update(name_bytes)
        digest.update(len(content_to_hash).to_bytes(8, "big"))
        digest.update(content_to_hash)

    if issues:
        return None, issues
    return digest.hexdigest(), []


def copy_immutable_snapshot(source_dir: Path, dest_dir: Path) -> list[str]:
    """Copy a skill directory into an immutable bundle directory, rejecting symlinks and escapes."""
    if source_dir.is_symlink():
        raise SecurityBlockedError("Source skill directory cannot be a symlink")
    root = source_dir.resolve(strict=True)
    if dest_dir.exists():
        raise SecurityBlockedError(f"Immutable snapshot destination already exists: {dest_dir}")

    copied_files: list[str] = []
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        for current, dirs, filenames in os.walk(root, topdown=True, followlinks=False):
            current_path = Path(current)
            kept: list[str] = []
            for d in sorted(dirs):
                if d in ("__pycache__", ".git"):
                    continue
                child = current_path / d
                if child.is_symlink():
                    raise SecurityBlockedError(f"Symlink directory blocked: {child.relative_to(root)}")
                if d in FORBIDDEN_DIR_NAMES:
                    raise SecurityBlockedError(f"Forbidden build/VCS directory '{d}' in bundle")
                kept.append(d)
            dirs[:] = kept

            for fname in sorted(filenames):
                if fname.endswith(".pyc") or fname in (".DS_Store", "Thumbs.db"):
                    continue
                src_file = current_path / fname
                if src_file.is_symlink():
                    raise SecurityBlockedError(f"Symlink file blocked: {src_file.relative_to(root)}")
                rel = src_file.relative_to(root)
                target_file = (dest_dir / rel).resolve()
                if not target_file.is_relative_to(dest_dir.resolve()):
                    raise SecurityBlockedError(f"Path traversal blocked: {rel}")
                target_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src_file, target_file)
                copied_files.append(rel.as_posix())
    except Exception:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise

    return sorted(copied_files)


def list_bundle_files(bundle_dir: Path) -> list[dict[str, Any]]:
    if not bundle_dir.exists():
        return []
    entries: list[dict[str, Any]] = []
    root = bundle_dir.resolve()
    for p in sorted(root.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(root).as_posix()
            entries.append({"path": rel, "size_bytes": p.stat().st_size})
    return entries
