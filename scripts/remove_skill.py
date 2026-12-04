"""Convenience script to safely remove/revoke a skill with audit trail."""

from __future__ import annotations

import sys

from marketplace.cli import admin_main

if __name__ == "__main__":
    sys.exit(admin_main(["remove-skill", *sys.argv[1:]]))
