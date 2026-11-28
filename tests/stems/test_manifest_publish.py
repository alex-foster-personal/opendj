"""Concurrent manifest reads during ``publish_bundle`` (STEM-58).

[if] a manifest is replaced while readers open it [then] reads stay on gen A or error, [else stop].
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.stems.artifacts import StemArtifactError, load_stem_bundle
from apps.stems.bundle_lock import _replace_bundle_dir, publish_bundle
from apps.stems.bundle_publish import PRESETS, stem_manifest
from apps.stems.manifest import read_manifest_document
from tests.stems.stem_set_support import mp3_parts_at, mp3_source, publish_result

pytestmark = [pytest.mark.requirement("STEM-58"), pytest.mark.requires_audio_stack]

_STABLE_ID = "manifest-race-sid"
_PARTS = ("vocals", "drums", "bass", "other")


def _write_bundle(bundle_dir: Path, stable_id: str, generation: str, source: Path, parts: dict[str, bytes]) -> None:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    for part, payload in parts.items():
        (bundle_dir / f"{part}.mp3").write_bytes(payload)
    manifest = stem_manifest(stable_id, str(source), publish_result(parts, "mp3"), PRESETS["htdemucs-ov0.25"].stamp())
    manifest["model"]["version"] = generation
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest) + "\n", encoding="utf-8")


def test_a_concurrent_manifest_read_never_sees_the_next_generation_mid_publish(tmp_path: Path) -> None:
    """[if] publish swaps the bundle [then] manifest reads see gen A or error, never gen B alone, [else stop].

    MUTATION TARGET: drop ``readers_held_off`` in ``replace_bundle_dir``.
    """
    data_dir = tmp_path / "data"
    bundle = data_dir / "state" / "stems" / _STABLE_ID
    source = mp3_source(tmp_path / "music" / "source.mp3", kbps=192)
    parts = mp3_parts_at(dict.fromkeys(_PARTS, 128), seed=1, tmp=tmp_path / "parts")
    _write_bundle(bundle, _STABLE_ID, "generation-a", source, parts)

    swap_reached = threading.Event()
    allow_swap = threading.Event()
    publish_error: list[BaseException] = []

    real_replace = _replace_bundle_dir

    def gated_replace(new_dir: Path, dest: Path) -> None:
        swap_reached.set()
        assert allow_swap.wait(timeout=30), "publish swap timed out waiting for reader gate"
        real_replace(new_dir, dest)

    def write_staging(staging: Path) -> None:
        _write_bundle(staging, _STABLE_ID, "generation-b", source, parts)

    def publish_worker() -> None:
        try:
            with patch("apps.stems.bundle_lock._replace_bundle_dir", gated_replace):
                publish_bundle(bundle, write=write_staging, source_path=source)
        except BaseException as exc:  # noqa: BLE001 - surfaced on the main thread
            publish_error.append(exc)

    worker = threading.Thread(target=publish_worker, name="publish")
    worker.start()
    assert swap_reached.wait(timeout=30), "publish never reached replace_bundle_dir"

    saw: list[str | None] = []
    for _ in range(200):
        try:
            raw = read_manifest_document(data_dir, _STABLE_ID, bundle)
        except StemArtifactError:
            saw.append(None)
            continue
        version = raw.get("model", {}).get("version")
        assert version != "generation-b", "reader saw the staged generation before the swap finished"
        if version == "generation-a":
            saw.append("generation-a")
        else:
            saw.append(version)

    assert any(entry == "generation-a" for entry in saw), "no successful read returned the live generation"
    allow_swap.set()
    worker.join(timeout=60)
    assert not publish_error, publish_error

    live = read_manifest_document(data_dir, _STABLE_ID, bundle)
    assert live["model"]["version"] == "generation-b"
    load_stem_bundle(_STABLE_ID, stems_dir=data_dir / "state" / "stems")


def test_control_publish_without_a_concurrent_reader_lands_generation_b(tmp_path: Path) -> None:
    """[if] publish runs alone [then] the live manifest is generation B and loads, [else stop]."""
    data_dir = tmp_path / "data"
    bundle = data_dir / "state" / "stems" / _STABLE_ID
    source = mp3_source(tmp_path / "music" / "source.mp3", kbps=192)
    parts = mp3_parts_at(dict.fromkeys(_PARTS, 128), seed=1, tmp=tmp_path / "parts")
    _write_bundle(bundle, _STABLE_ID, "generation-a", source, parts)

    def write_staging(staging: Path) -> None:
        _write_bundle(staging, _STABLE_ID, "generation-b", source, parts)

    publish_bundle(bundle, write=write_staging, source_path=source)

    live = read_manifest_document(data_dir, _STABLE_ID, bundle)
    assert live["model"]["version"] == "generation-b"
    load_stem_bundle(_STABLE_ID, stems_dir=data_dir / "state" / "stems")
