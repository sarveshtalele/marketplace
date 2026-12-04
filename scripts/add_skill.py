"""Convenience script to add a skill directory with scanning, versioning, and optional publish."""

from __future__ import annotations

import sys

from marketplace.cli import admin_main

if __name__ == "__main__":
    sys.exit(admin_main(["add-skill", *sys.argv[1:]]))
