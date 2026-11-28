#!/bin/sh
# Move full-size takes of visually verified scenes to a remote host (MONTAGE_OFFLOAD_HOST), keep preview.mp4 and stills locally.
# Usage: offload.sh <takes_dir> <visual.json>
set -eu
TAKES=$1
VIS=$2
python3 -c "
import json,sys
v=json.load(open('$VIS'))
for k,x in v.items():
    if x['verdict']=='PASS': print(k)
" | while read key; do
    f="$TAKES/$key/take.mp4"
    [ -f "$f" ] || continue
    ssh -n -o BatchMode=yes "$MONTAGE_OFFLOAD_HOST" "mkdir -p ${MONTAGE_OFFLOAD_DIR:-montage-takes}/$key"
    rsync -a "$f" "${MONTAGE_OFFLOAD_HOST:?set MONTAGE_OFFLOAD_HOST}:${MONTAGE_OFFLOAD_DIR:-montage-takes}/$key/take.mp4" </dev/null
    rsync -a --remove-source-files --checksum "$f" "${MONTAGE_OFFLOAD_HOST:?set MONTAGE_OFFLOAD_HOST}:${MONTAGE_OFFLOAD_DIR:-montage-takes}/$key/take.mp4" </dev/null && echo "[OK] offloaded $key"
done
