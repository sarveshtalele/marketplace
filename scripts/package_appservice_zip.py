"""Package App Service ZIP artifacts locally for future Kudu ZIP Deploy (no live deploy)."""

from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

FORBIDDEN_PARTS = {".env", ".git", ".venv", "venv", "node_modules", "__pycache__", "var", "build"}
FORBIDDEN_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".pem", ".key", ".pyc"}


def should_include(rel_path: Path) -> bool:
    for part in rel_path.parts:
        if part in FORBIDDEN_PARTS or part.startswith(".env"):
            return False
    if rel_path.suffix in FORBIDDEN_SUFFIXES:
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Package App Service ZIP root")
    parser.add_argument("--target", choices=["api", "mcp"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bundle-dir", type=Path, default=Path("build/skill-bundle"))
    parser.add_argument("--allow-missing-bundle", action="store_true")
    args = parser.parse_args()

    repo_root = Path(".").resolve()
    args.output.parent.mkdir(parents=True, exist_ok=True)

    include_roots = [Path("src"), Path("catalog"), Path("schemas"), Path("migrations"), Path("alembic.ini"), Path("pyproject.toml"), Path("README.md")]
    if (repo_root / "requirements.txt").is_file():
        include_roots.append(Path("requirements.txt"))
    if args.target == "api":
        include_roots.append(Path("apps/control-plane"))
        if (repo_root / "frontend/dist").is_dir():
            include_roots.append(Path("frontend/dist"))
    else:
        include_roots.append(Path("apps/remote-mcp"))

    with zipfile.ZipFile(args.output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root_item in include_roots:
            full = repo_root / root_item
            if not full.exists():
                continue
            if full.is_file():
                zf.write(full, root_item.as_posix())
            else:
                for p in sorted(full.rglob("*")):
                    if not p.is_file():
                        continue
                    rel = p.relative_to(repo_root)
                    if should_include(rel):
                        zf.write(p, rel.as_posix())

        if args.bundle_dir.is_dir():
            for p in sorted(args.bundle_dir.rglob("*")):
                if p.is_file():
                    rel = Path("skill-bundle") / p.relative_to(args.bundle_dir)
                    zf.write(p, rel.as_posix())
        elif not args.allow_missing_bundle:
            raise SystemExit(f"Skill bundle directory missing: {args.bundle_dir}")

    print(f"Created {args.output} ({args.output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
