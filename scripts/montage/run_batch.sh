#!/bin/sh
# Record scenes in both skins against the recording engine. Usage: run_batch.sh <scene ids|all> [skin]
set -eu
cd "$(dirname "$0")"
export MONTAGE_CHROME="${MONTAGE_CHROME:-$(ls ~/Library/Caches/ms-playwright/chromium_headless_shell-1255/*/chrome-headless-shell)}"
VP=$(system_profiler SPDisplaysDataType | awk '/UI Looks like/{v=$4"x"$6} /Main Display: Yes/{print v; exit}')
[ -n "$VP" ] || {
    echo "[ERROR] could not read the main display size"
    exit 1
}
exec nice -n 10 node record.mjs --scenes scenes.json --picks "${MONTAGE_PICKS:?set MONTAGE_PICKS to your picks file}" --base "${MONTAGE_BASE:?set MONTAGE_BASE to the recording engine}" --out "${MONTAGE_OUT:?set MONTAGE_OUT to a takes dir outside the repo}" --viewport "$VP" --scene "$1" --skin "${2:-both}"
