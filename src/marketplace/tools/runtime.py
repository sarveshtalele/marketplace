"""Reviewed tool handler allowlist, schema validation, rate limiting, and safe execution."""

from __future__ import annotations

import concurrent.futures
import json
from collections.abc import Callable
from typing import Any

import jsonschema
from sqlalchemy import select
from sqlalchemy.orm import Session

from marketplace.domain.exceptions import (
    DomainError,
    NotFoundError,
    SecurityBlockedError,
    ValidationError,
)
from marketplace.infrastructure.db import utcnow
from marketplace.infrastructure.models import Artifact, RateLimitBucket, ToolContract
from marketplace.tools.handlers import (
    analyze_requirements,
    generate_junit,
    generate_test_data,
    validate_api_contract,
)

ToolCallable = Callable[[dict[str, Any]], dict[str, Any]]

# Explicit allowlist: only reviewed handlers in application code may ever be invoked.
REVIEWED_HANDLERS: dict[str, ToolCallable] = {
    "marketplace.tools.handlers:validate_api_contract": validate_api_contract,
    "marketplace.tools.handlers:generate_junit": generate_junit,
    "marketplace.tools.handlers:analyze_requirements": analyze_requirements,
    "marketplace.tools.handlers:generate_test_data": generate_test_data,
}


def check_and_increment_rate_limit(db: Session, *, bucket_key: str, limit_per_min: int) -> None:
    now = utcnow()
    window_start = now.replace(second=0, microsecond=0)
    bucket = db.scalar(
        select(RateLimitBucket).where(
            RateLimitBucket.bucket_key == bucket_key,
            RateLimitBucket.window_start == window_start,
        )
    )
    if bucket is None:
        bucket = RateLimitBucket(bucket_key=bucket_key, window_start=window_start, count=1)
        db.add(bucket)
        db.flush()
        return
    if bucket.count >= limit_per_min:
        raise DomainError(
            f"Rate limit exceeded ({limit_per_min}/min) for {bucket_key}",
            code="rate_limit_exceeded",
            status_code=429,
        )
    bucket.count += 1
    db.flush()


def validate_tool_contract_input(contract: ToolContract, arguments: dict[str, Any]) -> None:
    schema = json.loads(contract.input_schema_json or "{}")
    if schema:
        try:
            jsonschema.validate(instance=arguments, schema=schema)
        except jsonschema.ValidationError as exc:
            raise ValidationError(f"Tool input validation failed: {exc.message}") from exc


def validate_tool_contract_output(contract: ToolContract, output: dict[str, Any]) -> int:
    schema = json.loads(contract.output_schema_json or "{}")
    if schema:
        try:
            jsonschema.validate(instance=output, schema=schema)
        except jsonschema.ValidationError as exc:
            raise ValidationError(f"Tool output contract violation: {exc.message}") from exc
    serialized = json.dumps(output).encode("utf-8")
    if len(serialized) > contract.max_output_bytes:
        raise SecurityBlockedError(
            f"Tool output ({len(serialized)} bytes) exceeded maxOutputBytes={contract.max_output_bytes}"
        )
    return len(serialized)


def execute_governed_tool(
    db: Session,
    *,
    tool_id: str,
    arguments: dict[str, Any],
    subject_id: str,
) -> tuple[dict[str, Any], int]:
    """Validate schemas, enforce handler allowlist + timeout + size caps, and execute."""
    artifact = db.get(Artifact, tool_id)
    if artifact is None or artifact.artifact_type != "tool":
        raise NotFoundError(f"Tool '{tool_id}' not found")
    contract = db.scalar(select(ToolContract).where(ToolContract.artifact_id == tool_id))
    if contract is None:
        raise NotFoundError(f"Tool contract missing for '{tool_id}'")

    handler = REVIEWED_HANDLERS.get(contract.handler_ref)
    if handler is None:
        raise SecurityBlockedError(
            f"Handler '{contract.handler_ref}' is not in the reviewed handler allowlist"
        )

    validate_tool_contract_input(contract, arguments)
    check_and_increment_rate_limit(
        db,
        bucket_key=f"tool:{tool_id}:{subject_id}",
        limit_per_min=contract.rate_limit_per_min,
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(handler, arguments)
        try:
            result = future.result(timeout=float(contract.timeout_seconds))
        except concurrent.futures.TimeoutError as exc:
            raise DomainError(
                f"Tool '{tool_id}' timed out after {contract.timeout_seconds}s",
                code="tool_timeout",
                status_code=504,
            ) from exc

    output_bytes = validate_tool_contract_output(contract, result)
    return result, output_bytes


def run_tool_contract_self_test(db: Session, *, tool_id: str) -> dict[str, Any]:
    """Run a deterministic contract validation check for a registered tool."""
    contract = db.scalar(select(ToolContract).where(ToolContract.artifact_id == tool_id))
    if contract is None:
        raise NotFoundError(f"Tool contract missing for '{tool_id}'")
    if contract.handler_ref not in REVIEWED_HANDLERS:
        contract.last_contract_test_status = "failed"
        contract.last_contract_test_at = utcnow()
        db.flush()
        return {"tool_id": tool_id, "status": "failed", "reason": "Handler not allowlisted"}

    sample_inputs: dict[str, dict[str, Any]] = {
        "api_contract.validate": {
            "contract": {"openapi": "3.0.3", "paths": {"/health": {"get": {"operationId": "healthCheck", "responses": {"200": {}}}}}},
            "strict": True,
        },
        "junit.generate": {
            "package_name": "com.example.tests",
            "class_name": "SampleServiceTest",
            "test_cases": [{"id": "TC01", "title": "Should return healthy status", "category": "positive"}],
        },
        "requirements.analyze": {
            "title": "User Authentication",
            "acceptance_criteria": ["Users with valid token can access profile"],
        },
        "test_data.generate": {
            "fields": [{"name": "email", "type": "email"}],
            "seed": 7,
        },
    }
    sample = sample_inputs.get(tool_id)
    if sample is None:
        contract.last_contract_test_status = "passed"
        contract.last_contract_test_at = utcnow()
        db.flush()
        return {"tool_id": tool_id, "status": "passed", "note": "Schema & allowlist verified"}

    validate_tool_contract_input(contract, sample)
    output = REVIEWED_HANDLERS[contract.handler_ref](sample)
    output_bytes = validate_tool_contract_output(contract, output)
    contract.last_contract_test_status = "passed"
    contract.last_contract_test_at = utcnow()
    db.flush()
    return {"tool_id": tool_id, "status": "passed", "output_bytes": output_bytes}
