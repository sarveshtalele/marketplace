"""Build an immutable skill bundle snapshot + bundle-manifest.json from a pinned commit."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from marketplace.catalogue import bundle_digest, copy_immutable_snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description="Build immutable skills bundle for release/deployment")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    source_dir = args.source.resolve()
    catalog_path = source_dir / "skill-catalog.json"
    if not catalog_path.is_file():
        raise SystemExit(f"skill-catalog.json not found at {catalog_path}")

    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    if args.output.exists():
        shutil.rmtree(args.output)
    out_skills = args.output / "agent-skills"
    out_skills.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(catalog_path, out_skills / "skill-catalog.json")

    manifest_entries: list[dict[str, str]] = []
    for entry in catalog.get("skills", []):
        name = entry["name"]
        src_skill = source_dir / entry["path"]
        computed, issues = bundle_digest(src_skill)
        if issues or not computed:
            raise SystemExit(f"Bundle hash failed for {name}: {issues}")
        if entry.get("bundle_sha256") and computed != entry["bundle_sha256"]:
            raise SystemExit(f"Hash mismatch for {name}: {computed} != {entry['bundle_sha256']}")
        copy_immutable_snapshot(src_skill, out_skills / name)
        manifest_entries.append({"id": name, "version": str(entry.get("version", "1.0.0")), "bundle_sha256": computed})

    manifest = {"commit": args.commit, "skills": manifest_entries}
    (args.output / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"output": str(args.output), "skill_count": len(manifest_entries)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
