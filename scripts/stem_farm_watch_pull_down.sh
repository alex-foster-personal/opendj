#!/usr/bin/env bash
# Poll GCE stem farm, pull tars into private-path-redacted, then delete the VM.
set -euo pipefail
# Fail loudly when connection settings are missing: no defaults for host, key or project.
: "${MDT_STEM_HOST:?set MDT_STEM_HOST to the stem farm VM address}"
: "${MDT_STEM_SSH_KEY:?set MDT_STEM_SSH_KEY to the ssh private key path for the stem farm VM}"
: "${MDT_VOCAL_GCE_PROJECT:?set MDT_VOCAL_GCE_PROJECT to the GCE project hosting the stem farm}"
HOST="$MDT_STEM_HOST"
KEY="$MDT_STEM_SSH_KEY"
PROJECT="$MDT_VOCAL_GCE_PROJECT"
ZONE="${MDT_VOCAL_GCE_ZONE:-us-central1-a}"
INSTANCE="${MDT_STEM_INSTANCE:-mdt-stems-cpu}"
# Resolve every program before anything is downloaded: a reduced PATH (cron,
# launchd) that lacks one would otherwise stop the script after the pull,
# with the VM still running (Codex on #6820).
resolve() {
  local found
  found="$(command -v "$1" || true)"
  if [[ -z "$found" ]]; then
    echo "[ERROR] $1 is not on PATH; nothing was pulled and $INSTANCE was left as it is" >&2
    exit 1
  fi
  printf '%s' "$found"
}
SSH_BIN="$(resolve ssh)"
SCP_BIN="$(resolve scp)"
UV_BIN="$(resolve uv)"
GCLOUD_BIN="$(resolve gcloud)"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STEMS="$ROOT/data/state/stems"
PULL="$ROOT/.tmp/.tmp_stem_outbox"
mkdir -p "$STEMS" "$PULL"
# The importer refuses an interpreter that cannot unpack safely; ask it now,
# before the pull, so the VM is never left running on that refusal (Codex on #6821).
if ! (cd "$ROOT" && "$UV_BIN" run --no-sync python -m apps.stems.farm_import --preflight); then
  echo "[ERROR] the farm importer cannot run here; nothing was pulled and $INSTANCE was left as it is" >&2
  exit 1
fi

ssh_cmd() {
  "$SSH_BIN" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15 -i "$KEY" "dev@$HOST" "$@"
}

echo "monitoring $INSTANCE ($HOST) ..."
while true; do
  if ! status="$(ssh_cmd 'tail -n 5 /opt/mdt-stems/logs/farm.log; echo ---; ls /opt/mdt-stems/outbox/*.tar 2>/dev/null | wc -l; ps -ef | grep stem_farm_runner | grep -v grep | wc -l' 2>/dev/null)"; then
    echo "ssh failed; retrying in 60s"
    sleep 60
    continue
  fi
  echo "$(date -u +%H:%M:%SZ) $status"
  running="$(echo "$status" | tail -n 1 | tr -d '[:space:]')"
  tars="$(echo "$status" | tail -n 2 | head -n 1 | tr -d '[:space:]')"
  if [[ "$running" == "0" ]]; then
    echo "farm idle; pulling $tars tars"
    break
  fi
  sleep 90
done

rm -rf "$PULL"
mkdir -p "$PULL"
"$SCP_BIN" -o StrictHostKeyChecking=accept-new -i "$KEY" -r "dev@$HOST:/opt/mdt-stems/outbox/." "$PULL/"
# Unpack each tar beside the stem root and swap it in under the bundle lock,
# so a STEM-58 re-compress pass never sees a half-extracted bundle.
(cd "$ROOT" && "$UV_BIN" run --no-sync python -m apps.stems.farm_import "$PULL" "$STEMS")

echo "deleting $INSTANCE ..."
"$GCLOUD_BIN" compute instances delete "$INSTANCE" --project="$PROJECT" --zone="$ZONE" --quiet
echo "done"
