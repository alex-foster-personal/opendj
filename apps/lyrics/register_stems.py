"""Register lyric-pipeline stems as canonical in-app bundles.

THE PROBLEM THIS CLOSES (the maintainer, Tue 1 Sep 2026): ``modal_roformer_spike.py
separate`` writes flat ``<key>-vocals/<key>-instrumental`` files into the
lyrics-eval corpora with no ``manifest.json``, so the app's strict loader
(``apps/stems/artifacts.py``) cannot see them - stems on disk,
lost to the product. Registration here = write a schema-v3 ``roformer2``
bundle under the production RoFormer root (``PRODUCTION_ROFORMER_STEMS_DIR``,
on disk ``private-path-redacted/<stable_id>/`` today) that
``stem_roots()`` already searches, and then RE-LOAD it with the
strict loader as a self-check. Nothing is registered that the app cannot
actually read back.

``register_pair()`` is the single writer; the corpus sweep CLI
(``python -m apps.lyrics register-stems``) and any future batch runner MUST
route through it so generated stems can never be lost again.

Identity is resolved per corpus, honestly (unjoinable files are REPORTED,
never guessed): ``crate`` joins ``tracks.json`` (track_id -> stable_id);
``own-crate``/``oltf`` file keys are rekordbox vendor ids joined via
state.db ``track_vendor_ids``. ``novox`` is MTG-Jamendo bench data with no
library identity and is deliberately not registrable.

Audio metadata (the v3 ``audio`` block) comes from ffprobe - fail-fast if it
is missing. MP3 encoder padding can skew part lengths by a few frames, so
parts must share sample_rate/channels exactly and frame counts within
``FRAME_MISMATCH_TOL_S``; the declared count is the smaller one (the deck
mixes the overlap, never invented samples).
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from apps.cloud import asset_store, hydration_core, policy
from apps.cloud.asset_store import AssetStoreError
from apps.cloud.config import CloudConfig, MissingEnvError
from apps.cloud.eviction import HydrationError
from apps.cloud.hub_lyrics_pair_client import (
    LYRICS_PAIR_HUB_UNAVAILABLE,
    LYRICS_PAIR_PRESIGN_FAILED,
    fetch_lyrics_pair_upload_presign,
    put_presigned_file,
)
from apps.lyrics.artifacts import asset_clients_for_mode
from apps.shared.hashing import sha256_file_hex
from apps.shared.paths import DATA_DIR, STATE_DB, STATE_DIR
from apps.shared.state import db as state_db_mod
from apps.shared.state import sync_stamp
from apps.stems.artifacts import PRODUCTION_ROFORMER_STEMS_DIR, load_stem_bundle
from apps.stems.bundle_lock import (
    is_shared_store_bundle,
    publish_bundle,
    readers_held_off,
    remove_staging,
    store_writer_lock,
)

if TYPE_CHECKING:
    from apps.cloud.asset_store import AssetS3Client
    from apps.sync_hub.transport import HubTransport

LYRICS_EVAL_DIR = STATE_DIR / "lyrics-eval"
FRAME_MISMATCH_TOL_S = 0.1
REGISTRABLE_CORPORA = ("crate", "own-crate", "oltf", "batch1", "batch2")
TRACKS_JSON_CORPORA = ("crate", "batch1", "batch2")
STEM_ASSET_KIND = "stem_bundle"

# -----------------------------------------------------------------------------


@dataclass(frozen=True)
class AudioProbe:
    sample_rate: int
    channels: int
    frame_count: int


@dataclass
class SweepReport:
    corpus: str
    registered: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    unjoinable: dict[str, str] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)

    def summary(self) -> str:
        return (
            f"{self.corpus}: registered {len(self.registered)}, "
            f"already {len(self.already)}, unjoinable {len(self.unjoinable)}, "
            f"failed {len(self.failed)}"
        )


def _probe_audio(path: Path) -> AudioProbe:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=sample_rate,channels,duration_ts,time_base",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    stream = json.loads(out)["streams"][0]
    sample_rate = int(stream["sample_rate"])
    channels = int(stream["channels"])
    num, den = (int(x) for x in stream["time_base"].split("/"))
    frame_count = round(int(stream["duration_ts"]) * num * sample_rate / den)
    if sample_rate <= 0 or channels <= 0 or frame_count <= 0:
        raise ValueError(f"ffprobe returned non-positive audio metadata for {path}")
    return AudioProbe(sample_rate=sample_rate, channels=channels, frame_count=frame_count)


def _push_bundle_parts(
    conn: sqlite3.Connection,
    *,
    stable_id: str,
    bundle_dir: Path,
    manifest: dict,
    s3: AssetS3Client,
    cfg: CloudConfig,
) -> None:
    if not _stem_push_wanted(conn, stable_id):
        return
    for path in _bundle_push_paths(bundle_dir, manifest):
        pushed = asset_store.push_asset(cfg, s3, path)
        if not asset_store.object_exists(cfg, s3, pushed.content_hash):
            raise HydrationError(f"{STEM_ASSET_KIND} {stable_id!r} pushed {path.name} but HEAD does not find it")


def _stem_push_wanted(conn: sqlite3.Connection, stable_id: str) -> bool:
    """Resolve the stem_bundle policy: True to push, False when excluded, raise on stream."""
    machine_id = sync_stamp.ensure_local_machine(conn)
    resolution = hydration_core.resolve_policy(conn, stable_id, machine_id, asset_kind=STEM_ASSET_KIND)
    if resolution.mode == "excluded":
        return False
    if resolution.mode == "stream":
        raise HydrationError(f"policy mode 'stream' is not supported for {STEM_ASSET_KIND}; use pinned or cached")
    if resolution.mode not in ("pinned", "cached"):
        raise AssertionError(f"unhandled policy mode {resolution.mode!r}")
    return True


def _bundle_push_paths(bundle_dir: Path, manifest: dict) -> list[Path]:
    """The three bundle files a registration pushes: both parts and the manifest."""
    return [
        bundle_dir / manifest["files"]["vocals"],
        bundle_dir / manifest["files"]["instrumental"],
        bundle_dir / "manifest.json",
    ]


@dataclass(frozen=True)
class HubPairTarget:
    """A configured CloudSync hub this spoke registers pairs through (LYRICS-13411)."""

    transport: HubTransport
    machine_id: str


def hub_pair_target(data_dir: Path) -> HubPairTarget | None:
    """Build the configured hub presign target for ``data_dir``, or None when no hub is usable."""
    from apps.shared.state.machine_identity import get_or_create_machine_id
    from apps.sync_hub import config as sync_config
    from apps.sync_hub import spoke_credential
    from apps.sync_hub.transport import HttpTransport

    effective = sync_config.resolve_config(data_dir)
    if not effective.configured or effective.hub_url is None:
        return None
    try:
        bearer = spoke_credential.read_credential(data_dir)
    except spoke_credential.SpokeCredentialError:
        return None
    return HubPairTarget(
        transport=HttpTransport(effective.hub_url, bearer=bearer),
        machine_id=get_or_create_machine_id(data_dir),
    )


def _push_bundle_parts_via_hub(
    conn: sqlite3.Connection,
    *,
    stable_id: str,
    bundle_dir: Path,
    manifest: dict,
    hub: HubPairTarget,
) -> None:
    """Upload the bundle through hub-presigned PUTs, then have the hub confirm every digest."""
    if not _stem_push_wanted(conn, stable_id):
        return
    by_digest = {sha256_file_hex(p): p for p in _bundle_push_paths(bundle_dir, manifest)}
    files = [(digest, path.stat().st_size) for digest, path in by_digest.items()]
    try:
        targets = fetch_lyrics_pair_upload_presign(
            hub.transport, machine_id=hub.machine_id, stable_id=stable_id, files=files
        )
        for target in targets:
            if not target.present and target.url is not None:
                put_presigned_file(target.url, by_digest[target.content_hash], target.content_hash)
        confirmed = fetch_lyrics_pair_upload_presign(
            hub.transport, machine_id=hub.machine_id, stable_id=stable_id, files=files
        )
    except (RuntimeError, TypeError, AssetStoreError, OSError) as exc:
        raise HydrationError(
            f"{LYRICS_PAIR_PRESIGN_FAILED}: {STEM_ASSET_KIND} {stable_id!r} hub push failed: {exc}"
        ) from exc
    missing = [t.content_hash for t in confirmed if not t.present]
    if missing:
        raise HydrationError(
            f"{LYRICS_PAIR_PRESIGN_FAILED}: {STEM_ASSET_KIND} {stable_id!r} uploaded "
            f"through the hub but its HEAD does not find {missing}"
        )


# -----------------------------------------------------------------------------


@dataclass(frozen=True)
class RegisterPairStorage:
    root: Path = PRODUCTION_ROFORMER_STEMS_DIR
    s3: AssetS3Client | None = None
    cfg: CloudConfig | None = None
    conn: sqlite3.Connection | None = None
    hub: HubPairTarget | None = None
    data_dir: Path | None = None


def _storage_for_register_pair(
    storage: RegisterPairStorage | None,
    root: Path | None,
) -> RegisterPairStorage:
    """Accept ``storage=`` or legacy ``root=``, never both."""
    if storage is not None and root is not None:
        raise TypeError("register_pair accepts storage= or root=, not both")
    if storage is not None:
        return storage
    return RegisterPairStorage(root=root or PRODUCTION_ROFORMER_STEMS_DIR)


def _publish_staged(tmp_dir: Path, out_dir: Path) -> None:
    """Rename the staged bundle into place and strict-read it back.

    Under the bundle lock every writer of this directory holds: the STEM-58
    re-compress swap and eviction rewrite this root too (Codex P1 on #6820
    and #6821). Readers are held off from the rename until the strict read
    back passes or the refused bundle is gone again, so no deck read sees a
    bundle this call then removes (Sol on #6820). A failed rename removes the
    staging dir, so no partial bundle is left behind.
    """
    if is_shared_store_bundle(out_dir):

        def require_absent() -> None:
            if out_dir.exists():
                raise FileExistsError(f"bundle already exists: {out_dir}")

        try:
            publish_bundle(out_dir, staged_dir=tmp_dir, before_commit=require_absent)
        except BaseException:
            remove_staging(tmp_dir, "RoFormer staging directory")
            raise
        return
    with store_writer_lock(out_dir), readers_held_off(out_dir):
        try:
            tmp_dir.rename(out_dir)
        except BaseException:
            remove_staging(tmp_dir, "RoFormer staging directory")
            raise
        try:
            load_stem_bundle(out_dir.name, stems_dir=out_dir.parent)
        except BaseException:
            # Strict: a rejected bundle left at the live path would be read as
            # published. A failed removal names the path and keeps the
            # validation error as its context (Sol on #6820).
            remove_staging(out_dir, "rejected RoFormer bundle")
            raise


def _resolve_register_pair_storage(
    storage: RegisterPairStorage | None,
    root: Path | None,
    s3: AssetS3Client | None,
    cfg: CloudConfig | None,
    conn: sqlite3.Connection | None,
) -> RegisterPairStorage:
    if any(value is not None for value in (root, s3, cfg, conn)):
        if storage is not None:
            raise TypeError("register_pair accepts storage= or legacy storage keywords, not both")
        return RegisterPairStorage(root=root or PRODUCTION_ROFORMER_STEMS_DIR, s3=s3, cfg=cfg, conn=conn)
    return _storage_for_register_pair(storage, root)


def _validate_register_pair_parts(
    stable_id: str,
    vocals: Path,
    instrumental: Path,
) -> tuple[AudioProbe, AudioProbe]:
    if vocals.suffix.lower() != instrumental.suffix.lower():
        raise ValueError(f"{stable_id}: parts mix codecs ({vocals.suffix} vs {instrumental.suffix})")
    voc_probe, ins_probe = _probe_audio(vocals), _probe_audio(instrumental)
    if (voc_probe.sample_rate, voc_probe.channels) != (
        ins_probe.sample_rate,
        ins_probe.channels,
    ):
        raise ValueError(f"{stable_id}: parts disagree on sample_rate/channels")
    frame_gap = abs(voc_probe.frame_count - ins_probe.frame_count)
    if frame_gap > FRAME_MISMATCH_TOL_S * voc_probe.sample_rate:
        raise ValueError(
            f"{stable_id}: frame counts differ by {frame_gap} frames "
            f"(> {FRAME_MISMATCH_TOL_S}s) - refusing to declare alignment"
        )
    return voc_probe, ins_probe


def _write_verified_register_pair(
    root: Path,
    stable_id: str,
    vocals: Path,
    instrumental: Path,
    manifest: dict,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    out_dir = root / stable_id
    tmp_dir = root / f"{stable_id}.tmp-{os.getpid()}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir()
    try:
        shutil.copy2(vocals, tmp_dir / manifest["files"]["vocals"])
        shutil.copy2(instrumental, tmp_dir / manifest["files"]["instrumental"])
        manifest["files_sha256"] = {part: sha256_file_hex(tmp_dir / rel) for part, rel in manifest["files"].items()}
        (tmp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    except BaseException:
        remove_staging(tmp_dir, "RoFormer staging directory")
        raise
    _publish_staged(tmp_dir, out_dir)
    return out_dir


def _push_register_pair_if_cloud(
    out_dir: Path,
    manifest: dict,
    *,
    s3: AssetS3Client | None = None,
    cfg: CloudConfig | None = None,
    conn: sqlite3.Connection | None = None,
    hub: HubPairTarget | None = None,
    data_dir: Path | None = None,
) -> None:
    if policy.CFG.mode == "cloud":
        route = _register_pair_push_route(s3, cfg, hub, data_dir)
        own_conn = conn is None
        db_conn = conn if conn is not None else state_db_mod.open_rw(STATE_DB)
        try:
            if isinstance(route, HubPairTarget):
                _push_bundle_parts_via_hub(
                    db_conn,
                    stable_id=manifest["stable_id"],
                    bundle_dir=out_dir,
                    manifest=manifest,
                    hub=route,
                )
            else:
                _push_bundle_parts(
                    db_conn,
                    stable_id=manifest["stable_id"],
                    bundle_dir=out_dir,
                    manifest=manifest,
                    s3=route[0],
                    cfg=route[1],
                )
        finally:
            if own_conn:
                db_conn.close()


def _register_pair_push_route(
    s3: AssetS3Client | None,
    cfg: CloudConfig | None,
    hub: HubPairTarget | None,
    data_dir: Path | None,
) -> tuple[AssetS3Client, CloudConfig] | HubPairTarget:
    """Pick direct R2 when credentials exist, else the configured hub, else fail closed."""
    if s3 is not None and cfg is not None:
        return s3, cfg
    if hub is not None:
        return hub
    try:
        got_s3, got_cfg = asset_clients_for_mode(writing=True)
    except MissingEnvError as exc:
        target = hub_pair_target(data_dir or DATA_DIR)
        if target is None:
            raise HydrationError(
                f"{LYRICS_PAIR_HUB_UNAVAILABLE}: no direct R2 credentials ({exc}) and "
                "no configured CloudSync hub presign target for stem push"
            ) from exc
        return target
    if got_s3 is None or got_cfg is None:
        raise HydrationError("cloudsync mode is 'cloud' but no S3 client was supplied for stem push")
    return got_s3, got_cfg


def register_pair(
    *,
    stable_id: str,
    vocals: Path,
    instrumental: Path,
    model_name: str,
    model_version: str,
    source_path: str,
    storage: RegisterPairStorage | None = None,
    root: Path | None = None,
    s3: AssetS3Client | None = None,
    cfg: CloudConfig | None = None,
    conn: sqlite3.Connection | None = None,
) -> Path:
    """Write ONE canonical roformer2 bundle and verify it with the strict
    loader. Returns the bundle dir. Raises on any inconsistency - a bundle
    the app cannot read back must never be left behind (the tmp dir is
    removed on failure)."""
    store = _resolve_register_pair_storage(storage, root, s3, cfg, conn)
    root = store.root
    s3 = store.s3
    cfg = store.cfg
    conn = store.conn
    voc_probe, ins_probe = _validate_register_pair_parts(stable_id, vocals, instrumental)
    src = Path(source_path)
    manifest: dict = {
        "schema_version": 3,
        "stable_id": stable_id,
        "layout": "roformer2",
        "codec": vocals.suffix.lower().lstrip("."),
        "model": {"name": model_name, "version": model_version},
        "source": {
            "path": source_path,
            "sha256": sha256_file_hex(src) if src.is_file() else "0" * 64,
        },
        "files": {
            "vocals": f"vocals{vocals.suffix.lower()}",
            "instrumental": f"instrumental{instrumental.suffix.lower()}",
        },
        "audio": {
            "sample_rate": voc_probe.sample_rate,
            "channels": voc_probe.channels,
            "frame_count": min(voc_probe.frame_count, ins_probe.frame_count),
        },
    }
    out_dir = _write_verified_register_pair(root, stable_id, vocals, instrumental, manifest)
    _push_register_pair_if_cloud(out_dir, manifest, s3=s3, cfg=cfg, conn=conn, hub=store.hub, data_dir=store.data_dir)
    return out_dir


# -----------------------------------------------------------------------------
# corpus sweep


def _corpus_pairs(stems_dir: Path) -> dict[str, tuple[Path, Path]]:
    """key -> (vocals, instrumental), only complete pairs."""
    pairs: dict[str, tuple[Path, Path]] = {}
    for voc in sorted(stems_dir.glob("*-vocals.*")):
        key = voc.name[: -len("-vocals" + voc.suffix)]
        hits = list(stems_dir.glob(f"{key}-instrumental.*"))
        if len(hits) == 1:
            pairs[key] = (voc, hits[0])
    return pairs


def _tracks_json_stable_ids(corpus: str) -> dict[str, tuple[str, str]]:
    """corpus track_id -> (stable_id, real source path) from tracks.json."""
    rows = json.loads((LYRICS_EVAL_DIR / corpus / "tracks.json").read_text(encoding="utf-8"))
    return {
        r["track_id"]: (r["stable_id"], r.get("path") or r.get("source_path") or "unknown")
        for r in rows
        if r.get("stable_id")
    }


def _vendor_stable_ids(vendor_ids: list[str], db_path: Path = STATE_DB) -> dict[str, str]:
    """rekordbox vendor_id -> stable_id via state.db (read-only)."""
    if not db_path.is_file():
        raise SystemExit(f"[ERROR] state.db missing: {db_path}")
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        marks = ",".join("?" for _ in vendor_ids)
        rows = conn.execute(
            f"SELECT vendor_id, stable_id FROM track_vendor_ids WHERE vendor = 'rekordbox' AND vendor_id IN ({marks})",
            vendor_ids,
        ).fetchall()
    finally:
        conn.close()
    return {vid: sid for vid, sid in rows}


def _meta_model(stems_dir: Path, key: str) -> tuple[str, str, str]:
    """(model_name, model_version, source_path) from <key>-meta.json."""
    meta_path = stems_dir / f"{key}-meta.json"
    if not meta_path.is_file():
        return ("mel-band-roformer", "unknown", "unknown")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return (
        str(meta.get("config_tag") or "mel-band-roformer"),
        str(meta.get("checkpoint") or "unknown"),
        str(meta.get("source_path") or "unknown"),
    )


def sweep_corpus(corpus: str, *, write: bool, root: Path = PRODUCTION_ROFORMER_STEMS_DIR) -> SweepReport:
    if corpus not in REGISTRABLE_CORPORA:
        raise SystemExit(
            f"[ERROR] corpus {corpus!r} not registrable (novox is bench-only); choose from {REGISTRABLE_CORPORA}"
        )
    stems_dir = LYRICS_EVAL_DIR / corpus / "stems"
    if not stems_dir.is_dir():
        raise SystemExit(f"[ERROR] no stems dir: {stems_dir}")
    pairs = _corpus_pairs(stems_dir)
    report = SweepReport(corpus=corpus)

    if corpus in TRACKS_JSON_CORPORA:
        corpus_map = _tracks_json_stable_ids(corpus)
        ident = {k: corpus_map.get(k) for k in pairs}
    else:
        vendor_map = _vendor_stable_ids(list(pairs))
        ident = {k: ((vendor_map[k], "unknown") if k in vendor_map else None) for k in pairs}

    for key, (voc, ins) in pairs.items():
        resolved = ident.get(key)
        if resolved is None:
            report.unjoinable[key] = (
                "no stable_id in tracks.json"
                if corpus in TRACKS_JSON_CORPORA
                else "rekordbox vendor id not in track_vendor_ids"
            )
            continue
        stable_id, src = resolved
        if (root / stable_id / "manifest.json").is_file():
            report.already.append(stable_id)
            continue
        model_name, model_version, meta_src = _meta_model(stems_dir, key)
        source_path = src if src != "unknown" else meta_src
        if not write:
            report.registered.append(stable_id)
            continue
        try:
            register_pair(
                stable_id=stable_id,
                vocals=voc,
                instrumental=ins,
                model_name=model_name,
                model_version=model_version,
                source_path=source_path,
                storage=RegisterPairStorage(root=root),
            )
            report.registered.append(stable_id)
        except (ValueError, subprocess.CalledProcessError, OSError, HydrationError) as exc:
            report.failed[key] = str(exc)
    return report
