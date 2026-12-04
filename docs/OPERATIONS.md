# Operations Runbook

## Adding a Skill
- UI: Marketplace -> `+ Add Skill` -> automatically scanned and staged as immutable revision -> approve & publish in Release Center.
- CLI: `uv run python scripts/add_skill.py --id <slug> --name "<Name>" --version 1.0.0 --source ./path/to/skill --publish`

## Removing or Revoking a Skill
- UI: Marketplace -> Artifact Detail -> `Remove Skill` (requires reason).
- CLI: `uv run python scripts/remove_skill.py --id <slug> --reason "Superseded"`

## Emergency Kill Switches
Use Operations -> Kill Switches & Settings to engage `global_kill_switch`, `global_mcp_kill_switch`, or `global_download_kill_switch`. Takes effect immediately across API, MCP `tools/call`, and download redemption.
