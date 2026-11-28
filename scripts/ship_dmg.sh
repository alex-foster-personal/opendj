#!/usr/bin/env bash
# Pointer stub: the real runner lives with its skill.
#   private-path-redacted
# Kept here so `scripts/` stays the single place to look for entry points.
# Not the default for a fix to an installed app: use `just hotfix-app "<app>"`
# first and build only when it refuses (docs/auto-update.md).
set -euo pipefail
exec "$(dirname "$0")/../.agents/skills/ship-dmg/scripts/ship_dmg.sh" "$@"
