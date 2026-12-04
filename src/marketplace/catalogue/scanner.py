"""Skill package validation and security scanning pipeline."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from marketplace.catalogue.hashing import FORBIDDEN_DIR_NAMES, bundle_digest

SECRET_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("critical", "secret.github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("critical", "secret.github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("critical", "secret.aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("critical", "secret.private_key_pem", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
]

DANGEROUS_PATTERN_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    ("high", "exec.curl_pipe_shell", re.compile(r"(?:curl|wget)[^\n|]{0,120}\|\s*(?:sh|bash)\b")),
    ("info", "inventory.shell_true", re.compile(r"shell\s*=\s*True")),
]


@dataclass
class ScanFindingRecord:
    severity: str
    rule_id: str
    file_path: str
    message: str


@dataclass
class ScanReport:
    passed: bool
    bundle_sha256: str | None
    frontmatter: dict[str, str] = field(default_factory=dict)
    scripts: list[str] = field(default_factory=list)
    has_mcp_json: bool = False
    findings: list[ScanFindingRecord] = field(default_factory=list)


def parse_skill_frontmatter(skill_md_path: Path) -> dict[str, str]:
    text = skill_md_path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    try:
        loaded = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {str(k): str(v) for k, v in loaded.items() if v is not None}


def scan_skill_directory(skill_dir: Path, *, expected_sha256: str | None = None) -> ScanReport:
    findings: list[ScanFindingRecord] = []

    if not skill_dir.exists() or not skill_dir.is_dir():
        findings.append(
            ScanFindingRecord(
                severity="critical",
                rule_id="structure.missing_dir",
                file_path="",
                message=f"Skill directory does not exist: {skill_dir}",
            )
        )
        return ScanReport(passed=False, bundle_sha256=None, findings=findings)

    for forbidden in FORBIDDEN_DIR_NAMES - {".git", "__pycache__"}:
        if (skill_dir / forbidden).exists():
            findings.append(
                ScanFindingRecord(
                    severity="high",
                    rule_id="structure.forbidden_dir",
                    file_path=forbidden,
                    message=f"Hidden/build directory '{forbidden}' is not permitted in skill package",
                )
            )

    skill_md = skill_dir / "SKILL.md"
    frontmatter: dict[str, str] = {}
    if not skill_md.is_file():
        findings.append(
            ScanFindingRecord(
                severity="critical",
                rule_id="structure.missing_skill_md",
                file_path="SKILL.md",
                message="Required entrypoint SKILL.md is missing",
            )
        )
    else:
        frontmatter = parse_skill_frontmatter(skill_md)
        if not frontmatter.get("name") and not frontmatter.get("description"):
            findings.append(
                ScanFindingRecord(
                    severity="medium",
                    rule_id="manifest.missing_frontmatter",
                    file_path="SKILL.md",
                    message="SKILL.md lacks YAML frontmatter metadata (name/description)",
                )
            )

    digest, hash_issues = bundle_digest(skill_dir)
    for issue in hash_issues:
        findings.append(
            ScanFindingRecord(
                severity="critical",
                rule_id="integrity.bundle_error",
                file_path="",
                message=issue,
            )
        )

    if expected_sha256 and digest and digest != expected_sha256:
        findings.append(
            ScanFindingRecord(
                severity="critical",
                rule_id="integrity.sha256_mismatch",
                file_path="",
                message=f"Bundle SHA-256 mismatch: expected {expected_sha256}, computed {digest}",
            )
        )

    scripts: list[str] = []
    has_mcp_json = False
    for file_path in sorted(skill_dir.rglob("*")):
        if not file_path.is_file() or file_path.is_symlink():
            continue
        rel = file_path.relative_to(skill_dir).as_posix()
        if rel.startswith("scripts/") and not rel.endswith(".pyc"):
            scripts.append(rel)
        if file_path.name == "mcp.json":
            has_mcp_json = True
        if file_path.suffix.lower() in {".md", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".sh", ".ps1", ".txt"}:
            try:
                content = file_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for sev, rule_id, pattern in SECRET_RULES:
                if pattern.search(content):
                    findings.append(
                        ScanFindingRecord(
                            severity=sev,
                            rule_id=rule_id,
                            file_path=rel,
                            message=f"Potential hardcoded credential matched rule {rule_id}",
                        )
                    )
            for sev, rule_id, pattern in DANGEROUS_PATTERN_RULES:
                if pattern.search(content):
                    effective_sev = sev
                    if rule_id == "exec.curl_pipe_shell" and file_path.suffix.lower() in {".md", ".txt"}:
                        effective_sev = "info"
                    findings.append(
                        ScanFindingRecord(
                            severity=effective_sev,
                            rule_id=rule_id,
                            file_path=rel,
                            message=f"Pattern matched rule {rule_id}",
                        )
                    )

    blocking = any(f.severity in {"critical", "high"} for f in findings)
    return ScanReport(
        passed=not blocking,
        bundle_sha256=digest,
        frontmatter=frontmatter,
        scripts=scripts,
        has_mcp_json=has_mcp_json,
        findings=findings,
    )
