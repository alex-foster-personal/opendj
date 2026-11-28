"""Mac-side stage + import for scripts/vocal_gcloud_farm.py (split #11032)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from apps.shared.hashing import sha256_file_hex
from apps.vocals import cache as vcache
from apps.vocals.cli import (
    CATEGORY_TODO,
    WORKER_SCRIPT,
    Ctx,
    best_playlist_rank,
    classify,
    load_tracks,
    order_todo,
)


def cmd_stage_playlist(
    playlist: str,
    dest: Path,
    *,
    limit: int,
    data_dir: Path,
) -> int:
    """Build a farm batch from todos: <stable_id>.<ext> + manifest.jsonl."""
    ctx = Ctx(data_dir=data_dir)
    tracks = load_tracks(ctx, playlist)
    classify(ctx, tracks)
    rank = best_playlist_rank(ctx, tracks)
    todo = order_todo([t for t in tracks if t.category == CATEGORY_TODO], rank)
    batch = todo[:limit]
    if not batch:
        print("no todo tracks to stage")
        return 0
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    worker_sha = sha256_file_hex(WORKER_SCRIPT)
    manifest_path = dest / "manifest.jsonl"
    with manifest_path.open("w", encoding="utf-8") as mf:
        for tr in batch:
            assert tr.audio_path is not None
            ext = tr.audio_path.suffix.lower() or ".bin"
            shipped = f"{tr.stable_id}{ext}"
            target = dest / shipped
            # Prefer WAV for sphn; if already wav/mp3/flac just copy.
            # m4a stays as-is if ffmpeg decode works on the DLVM (it does).
            shutil.copy2(tr.audio_path, target)
            st = tr.audio_path.stat()
            row = {
                "stable_id": tr.stable_id,
                "title": tr.title,
                "src_path": str(tr.audio_path),
                "shipped_name": shipped,
                "audio_mtime": st.st_mtime,
                "size_bytes": st.st_size,
                "worker_sha256": worker_sha,
            }
            mf.write(json.dumps(row) + "\n")
            print(f"staged {shipped} ({tr.title!r})")
    print(f"staged {len(batch)} tracks -> {dest}")
    print(f"manifest -> {manifest_path}")
    return 0


def _unwrap_runner_payload(
    payload: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split farm meta from demucs worker fields.

    ``vocal_worker_runner`` writes ``{**demucs_result, worker: {script_sha256,
    host, device_used}}``. Demucs fields stay at top level; only the
    ``worker`` key is farm meta (demucs itself has no top-level worker key).
    """
    meta = payload.get("worker") if isinstance(payload.get("worker"), dict) else {}
    if "script_sha256" in meta:
        worker_result = {k: v for k, v in payload.items() if k != "worker"}
        return worker_result, meta
    return payload, {}


def cmd_import_outbox(batch: Path, outbox: Path, data_dir: Path) -> int:
    """Import pulled result JSONs using the HANDOFF mtime + worker-hash gates."""
    manifest: dict[str, dict[str, Any]] = {}
    man_path = batch / "manifest.jsonl"
    if not man_path.is_file():
        raise SystemExit(f"error: missing manifest: {man_path}")
    for line in man_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        manifest[row["stable_id"]] = row

    imported = 0
    skipped = 0
    for path in sorted(outbox.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        worker_result, meta = _unwrap_runner_payload(payload)
        stable_id = path.stem
        row = manifest.get(stable_id)
        if row is None:
            print(f"[SKIP] {stable_id}: not in manifest")
            skipped += 1
            continue
        got_sha = meta.get("script_sha256")
        expect_sha = row.get("worker_sha256")
        if got_sha and expect_sha and got_sha != expect_sha:
            print(f"[SKIP] {stable_id}: worker sha mismatch")
            skipped += 1
            continue
        src = row.get("src_path") or row.get("file_path")
        if not src:
            print(f"[SKIP] {stable_id}: manifest missing src_path/file_path")
            skipped += 1
            continue
        audio = Path(src)
        if not audio.is_file():
            print(f"[SKIP] {stable_id}: audio missing locally")
            skipped += 1
            continue
        staged_mtime = row.get("audio_mtime")
        if staged_mtime is not None and audio.stat().st_mtime != staged_mtime:
            print(f"[SKIP] {stable_id}: audio mtime drifted since stage")
            skipped += 1
            continue
        entry = vcache.write_entry(
            vcache.cache_path(data_dir, stable_id),
            worker_result,
            audio,
            audio_mtime=float(staged_mtime) if staged_mtime is not None else audio.stat().st_mtime,
        )
        print(
            f"[OK] {stable_id} regions={len(entry['regions'])} "
            f"cov={entry['coverage_pct']}%"
        )
        imported += 1
    print(f"import done: {imported} ok, {skipped} skipped")
    return 0 if imported > 0 or skipped == 0 else 1