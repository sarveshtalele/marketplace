"""Reviewed, deterministic, non-shell tool handlers."""

from __future__ import annotations

import hashlib
import re
from typing import Any


def validate_api_contract(arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate an OpenAPI/Swagger/JSON contract structure and emit operation & gap report."""
    contract = arguments.get("contract") or {}
    strict = bool(arguments.get("strict", True))
    spec_version = str(contract.get("openapi") or contract.get("swagger") or "unknown")
    paths = contract.get("paths") or {}

    operations: list[dict[str, Any]] = []
    gaps: list[str] = []

    if not isinstance(paths, dict) or not paths:
        gaps.append("Contract defines no 'paths' entries")
        return {
            "valid": False if strict else True,
            "spec_version": spec_version,
            "endpoint_count": 0,
            "operations": [],
            "gaps": gaps,
        }

    for path_str, methods in sorted(paths.items()):
        if not isinstance(methods, dict):
            continue
        for method, op in sorted(methods.items()):
            if method.lower() not in {"get", "post", "put", "patch", "delete", "head", "options"}:
                continue
            if not isinstance(op, dict):
                continue
            op_id = str(op.get("operationId") or f"{method.upper()} {path_str}")
            responses = op.get("responses") or {}
            status_codes = sorted(str(k) for k in responses.keys()) if isinstance(responses, dict) else []
            if not status_codes:
                gaps.append(f"Operation '{op_id}' has no response codes")
            if not op.get("operationId"):
                gaps.append(f"Operation '{method.upper()} {path_str}' lacks an explicit operationId")
            operations.append(
                {
                    "operationId": op_id,
                    "method": method.upper(),
                    "path": path_str,
                    "status_codes": status_codes,
                }
            )

    return {
        "valid": len(gaps) == 0 if strict else len(operations) > 0,
        "spec_version": spec_version,
        "endpoint_count": len(operations),
        "operations": operations,
        "gaps": gaps,
    }


def generate_junit(arguments: dict[str, Any]) -> dict[str, Any]:
    """Generate reviewable JUnit 5 Jupiter Java test skeletons and traceability manifest."""
    pkg = str(arguments["package_name"])
    cls = str(arguments["class_name"])
    cases = list(arguments["test_cases"])

    lines = [
        f"package {pkg};",
        "",
        "import org.junit.jupiter.api.DisplayName;",
        "import org.junit.jupiter.api.Tag;",
        "import org.junit.jupiter.api.Test;",
        "import static org.junit.jupiter.api.Assertions.*;",
        "",
        f"public class {cls} {{",
    ]
    manifest: list[dict[str, Any]] = []
    for tc in cases:
        tc_id = str(tc["id"])
        title = str(tc["title"]).replace('"', '\\"')
        category = str(tc.get("category", "positive"))
        req_id = str(tc.get("requirement_id") or "")
        safe_method = re.sub(r"[^a-zA-Z0-9_]", "_", f"test_{tc_id}")
        lines.extend(
            [
                "",
                '    @Test',
                f'    @Tag("{category}")',
                f'    @DisplayName("{tc_id}: {title}")',
                f"    void {safe_method}() {{",
                "        // Arrange",
                "        // Act",
                "        // Assert",
                f'        assertTrue(true, "Skeleton generated for {tc_id}");',
                "    }",
            ]
        )
        manifest.append(
            {
                "test_case_id": tc_id,
                "method_name": safe_method,
                "category": category,
                "requirement_id": req_id,
            }
        )
    lines.append("}")
    lines.append("")

    return {
        "file_name": f"{cls}.java",
        "java_source": "\n".join(lines),
        "traceability_manifest": manifest,
    }


def analyze_requirements(arguments: dict[str, Any]) -> dict[str, Any]:
    """Analyze requirement title and acceptance criteria into structured test scenarios."""
    title = str(arguments["title"]).strip()
    criteria = [str(c).strip() for c in arguments["acceptance_criteria"]]
    constraints = [str(c).strip() for c in arguments.get("constraints", [])]

    scenarios: list[dict[str, Any]] = []
    risk_flags: list[str] = []

    security_keywords = ("auth", "token", "password", "secret", "permission", "role", "admin", "payment")
    for idx, criterion in enumerate(criteria, start=1):
        lower = criterion.lower()
        category = "security" if any(k in lower for k in security_keywords) else "functional"
        if category == "security":
            risk_flags.append(f"AC-{idx} touches security-sensitive behavior: verify negative authorization tests")
        scenarios.append(
            {
                "id": f"SCN-{idx:02d}",
                "criterion": criterion,
                "category": category,
                "checks": ["positive_path", "boundary_or_negative_path"],
            }
        )

    if not constraints:
        risk_flags.append("No explicit non-functional constraints specified (latency, limits, audit)")

    return {
        "summary": f"Analyzed '{title}' across {len(criteria)} acceptance criteria.",
        "test_scenarios": scenarios,
        "risk_flags": risk_flags,
    }


def generate_test_data(arguments: dict[str, Any]) -> dict[str, Any]:
    """Generate deterministic test fixtures from field specifications and a seed."""
    fields = list(arguments["fields"])
    seed = int(arguments.get("seed", 42))

    positive: dict[str, Any] = {}
    negative: dict[str, Any] = {}
    boundary: dict[str, Any] = {}

    for field in fields:
        name = str(field["name"])
        ftype = str(field["type"])
        min_len = int(field.get("min_length", 3))
        max_len = int(field.get("max_length", 32))
        digest = hashlib.sha256(f"{seed}:{name}:{ftype}".encode()).hexdigest()[:8]

        if ftype == "string":
            positive[name] = f"{name}_{digest}"[:max(min_len, min(max_len, 16))]
            negative[name] = ""
            boundary[name] = "x" * min(max_len, 64)
        elif ftype == "integer":
            positive[name] = (int(digest, 16) % 1000) + 1
            negative[name] = -1
            boundary[name] = 0
        elif ftype == "boolean":
            positive[name] = True
            negative[name] = None
            boundary[name] = False
        elif ftype == "email":
            positive[name] = f"user.{digest}@example.org"
            negative[name] = "not-an-email"
            boundary[name] = f"a@{digest}.example.org"

    return {
        "seed": seed,
        "fixtures": {
            "positive": positive,
            "negative": negative,
            "boundary": boundary,
        },
    }
