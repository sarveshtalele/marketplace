"""Validate all catalog/*.yaml manifests against JSON schemas and optional local skill bundles."""

from __future__ import annotations

import argparse
import json
import sys

from marketplace.catalogue import bundle_digest, load_catalog_manifests
from marketplace.config import get_settings


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate marketplace catalogue manifests")
    parser.add_argument("--strict", action="store_true", help="Fail if any manifest or schema check fails")
    parser.add_argument("--verify-bundles", action="store_true", help="Verify bundleSha256 against local skills_dir if present")
    args = parser.parse_args()

    cfg = get_settings()
    manifests = load_catalog_manifests(cfg.catalog_dir, cfg.schemas_dir)
    counts: dict[str, int] = {}
    errors: list[str] = []

    for yaml_path, atype, data in manifests:
        counts[atype] = counts.get(atype, 0) + 1
        if args.verify_bundles and atype == "skill" and cfg.skills_dir.exists():
            src = data["spec"]["source"]
            skill_dir = cfg.skills_dir / src["path"]
            if skill_dir.exists():
                computed, issues = bundle_digest(skill_dir)
                if issues:
                    errors.append(f"{yaml_path.name}: {issues}")
                elif computed != src["bundleSha256"]:
                    errors.append(f"{yaml_path.name}: sha mismatch ({computed} != {src['bundleSha256']})")

    print(json.dumps({"validated": len(manifests), "by_type": counts, "errors": errors}, indent=2))
    if errors and args.strict:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
