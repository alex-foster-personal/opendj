"""Read current own-fast sidecars without analysis or cache mutation (issue #15209).

[if] this module tests the cache summary [then] its requirement intent is explicit, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.analysis_structure import fast_sidecar
from apps.analysis_structure.cached_structure import read_cached_own_fast
from apps.analysis_structure.contract import validate_stable_id
from apps.analysis_structure.fast_segment import PRODUCER, PRODUCER_VERSION
from apps.webui.server.structure_summary import summarize_structure

pytestmark = pytest.mark.requirement("STRUCTUI-16242")


def _section(
    start_bar: int,
    label: str,
    *,
    bars: int = 16,
    score_db: float | None = None,
    confidence: object = None,
    dj_label: str | None = None,
) -> dict[str, object]:
    row: dict[str, object] = {
        "start_s": float(start_bar),
        "end_s": float(start_bar + bars),
        "label": label,
        "start_bar": start_bar,
        "bars": bars,
    }
    if score_db is not None:
        row["energy"] = {"score_db": score_db}
    if confidence is not None:
        row["confidence"] = confidence
    if dj_label is not None:
        row["dj_label"] = dj_label
    return row


def _doc(stable_id: str, sections: list[dict[str, object]], *, producer_version: str = PRODUCER_VERSION) -> dict:
    # Synthesized JSON input: fields mirror the real fast_sidecar writer's current schema.
    return {
        "schema": fast_sidecar.SCHEMA,
        "stable_id": stable_id,
        "grid_digest": "grid",
        "producer": PRODUCER,
        "producer_version": producer_version,
        "audio_rev": "audio",
        "status": "ok",
        "sections": sections,
        "moments": [{"kind": "drop", "time_s": 999.0, "bar": 999}],
    }


def _write(root: Path, stable_id: str, doc: dict) -> Path:
    path = fast_sidecar.fast_path(root, stable_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8", newline="\n")
    return path


@pytest.mark.requirement("STRUCTUI-16242")
def test_current_sidecar_derives_first_real_drop_and_ignores_stale_moments(tmp_path: Path):
    """[if] a current sidecar has sections [then] drop bars are derived [else stop]."""
    sections = [
        _section(0, "opening", dj_label="intro"),
        _section(16, "upward", score_db=-18.0, dj_label="buildup"),
        _section(32, "full", score_db=-4.0, confidence=0.7, dj_label="drop"),
        _section(48, "full continuation", score_db=-4.0, confidence=1.4, dj_label="drop"),
        _section(64, "withdrawn", score_db=-20.0, confidence=0.05, dj_label="breakdown"),
        _section(80, "second full", score_db=-4.0, confidence="bad", dj_label="drop"),
    ]
    _write(tmp_path, "s1", _doc("s1", sections))
    structure = read_cached_own_fast("s1", tmp_path)
    assert structure is not None
    assert [span.start_bar for span in structure.spans] == [0, 16, 32, 48, 64, 80]
    assert [span.label for span in structure.spans] == ["intro", "buildup", "drop", "drop", "breakdown", "drop"]
    assert [span.uncertain for span in structure.spans] == [False, True, False, False, True, True]
    assert summarize_structure(structure).bars_to_first_drop == 32
    assert [moment.bar for moment in structure.moments if moment.kind == "drop"] == [32, 80]


@pytest.mark.requirement("STRUCTUI-16242")
def test_fake_drop_and_no_drop_keep_nullable_first_drop(tmp_path: Path):
    """[if] no real drop exists [then] the summary uses null [else stop]."""
    fake_sections = [
        _section(0, "intro", dj_label="intro"),
        _section(8, "build", score_db=-18.0, dj_label="buildup"),
        _section(16, "fake", bars=2, score_db=-4.0, dj_label="drop"),
        _section(18, "break", score_db=-20.0, dj_label="breakdown"),
        _section(26, "real", score_db=-4.0, dj_label="drop"),
    ]
    _write(tmp_path, "fake", _doc("fake", fake_sections))
    fake = read_cached_own_fast("fake", tmp_path)
    assert fake is not None
    assert summarize_structure(fake).bars_to_first_drop == 26
    assert any(moment.fake and moment.number is None for moment in fake.moments)

    _write(tmp_path, "flat", _doc("flat", [_section(0, "flat", dj_label="intro")]))
    flat = read_cached_own_fast("flat", tmp_path)
    assert flat is not None
    assert summarize_structure(flat).bars_to_first_drop is None


@pytest.mark.requirement("STRUCTUI-16242")
def test_initial_full_energy_drop_is_not_numbered(tmp_path: Path):
    """[if] a track opens in a drop [then] a later real drop is number one [else stop]."""
    sections = [
        _section(0, "full", bars=16, score_db=-4.0, confidence=0.9, dj_label="drop"),
        _section(16, "continuation", bars=16, score_db=-4.0, confidence=0.9, dj_label="drop"),
        _section(32, "withdrawn", bars=16, score_db=-20.0, confidence=0.9, dj_label="breakdown"),
        _section(48, "later", bars=16, score_db=-4.0, confidence=0.9, dj_label="drop"),
    ]
    _write(tmp_path, "opening-drop", _doc("opening-drop", sections))
    structure = read_cached_own_fast("opening-drop", tmp_path)
    assert structure is not None
    assert [(moment.bar, moment.number) for moment in structure.moments if moment.kind == "drop"] == [(48, 1)]
    assert summarize_structure(structure).bars_to_first_drop == 48


@pytest.mark.requirement("STRUCTUI-16242")
def test_family_and_confidence_edges_are_preserved(tmp_path: Path):
    """[if] labels and scores are unusual [then] output stays safe and uncertain [else stop]."""
    labels = [
        "intro",
        "outro",
        "start",
        "end",
        "buildup",
        "build",
        "build-up",
        "up",
        "pre-chorus",
        "prechorus",
        "drop",
        "chorus",
        "breakdown",
        "cooldown",
        "break",
        "down",
        "verse",
        "bridge",
        "inst",
        "solo",
        "ambient",
        "_",
        "",
    ]
    sections = [
        _section(index * 2, label, confidence=1.2, dj_label=label or None) for index, label in enumerate(labels)
    ]
    sections[0]["confidence"] = True
    sections[1]["confidence"] = -1.0
    sections[2]["confidence"] = "bad"
    sections[3]["confidence"] = float("inf")
    sections[4]["confidence"] = 10**400
    sections[5].pop("confidence")
    _write(tmp_path, "edges", _doc("edges", sections))
    structure = read_cached_own_fast("edges", tmp_path)
    assert structure is not None
    assert len(structure.spans) == len(labels)
    summary = summarize_structure(structure)
    assert [section.family for section in summary.sections] == [
        "edge",
        "edge",
        "edge",
        "edge",
        "rise",
        "rise",
        "rise",
        "rise",
        "rise",
        "rise",
        "drop",
        "drop",
        "calm",
        "calm",
        "calm",
        "calm",
        "body",
        "body",
        "body",
        "body",
        "neutral",
        "neutral",
        "neutral",
    ]
    assert not summary.sections[0].uncertain
    assert all(section.uncertain for section in summary.sections[1:6])
    assert all(not section.uncertain for section in summary.sections[6:20])
    assert all(section.uncertain for section in summary.sections[20:])


@pytest.mark.requirement("STRUCTUI-16242")
def test_successful_reads_do_not_mutate_cache_or_call_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[if] a sidecar is read [then] bytes and files stay unchanged [else stop]."""
    path = _write(tmp_path, "stable", _doc("stable", [_section(0, "intro")]))
    before = path.read_bytes()
    listing = sorted(item.name for item in path.parent.iterdir())

    def fail_write(*args: object, **kwargs: object) -> None:
        raise AssertionError("cache reader attempted a write")

    monkeypatch.setattr(fast_sidecar, "_write", fail_write)
    assert read_cached_own_fast("stable", tmp_path) is not None
    assert path.read_bytes() == before
    assert sorted(item.name for item in path.parent.iterdir()) == listing


@pytest.mark.requirement("STRUCTUI-16242")
@pytest.mark.parametrize(
    ("status", "extra"),
    [
        ("failed", {"reason": "decode unavailable"}),
        ("abstain", {"abstain_reason": "no_energy_contrast", "sections": [], "moments": []}),
    ],
)
def test_non_ok_sidecars_are_per_id_misses(tmp_path: Path, status: str, extra: dict[str, object]):
    """[if] a sidecar did not produce analysis [then] its library value is null [else stop]."""
    doc = _doc(status, [])
    doc["stable_id"] = status
    doc["status"] = status
    doc.update(extra)
    _write(tmp_path, status, doc)
    assert read_cached_own_fast(status, tmp_path) is None


@pytest.mark.requirement("STRUCTUI-16242")
def test_invalid_utf8_mismatched_schema_and_read_faults_are_misses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[if] cache storage is invalid or unreadable [then] that id is a null miss [else stop]."""
    invalid = fast_sidecar.fast_path(tmp_path, "invalid-utf8")
    invalid.parent.mkdir(parents=True, exist_ok=True)
    invalid.write_bytes(b"\xff\xfe")
    before = invalid.read_bytes()
    assert read_cached_own_fast("invalid-utf8", tmp_path) is None
    assert invalid.read_bytes() == before

    _write(tmp_path, "mismatch", _doc("other", [_section(0, "intro")]))
    assert read_cached_own_fast("mismatch", tmp_path) is None
    old_schema = _doc("old-schema", [_section(0, "intro")])
    old_schema["schema"] = "structure-fast/v1"
    _write(tmp_path, "old-schema", old_schema)
    assert read_cached_own_fast("old-schema", tmp_path) is None

    original = Path.read_text

    def raise_read_fault(path: Path, *args: object, **kwargs: object) -> str:
        if path == fast_sidecar.fast_path(tmp_path, "fault"):
            raise OSError("synthetic storage fault")
        return original(path, *args, **kwargs)

    _write(tmp_path, "fault", _doc("fault", [_section(0, "intro")]))
    monkeypatch.setattr(Path, "read_text", raise_read_fault)
    assert read_cached_own_fast("fault", tmp_path) is None


@pytest.mark.requirement("STRUCTUI-16242")
def test_isolated_roots_and_flag_off_do_not_change_cache_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """[if] roots or flags differ [then] only the selected cache is read [else stop]."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    _write(first, "same", _doc("same", [_section(0, "intro")]))
    _write(second, "same", _doc("same", [_section(0, "outro")]))
    monkeypatch.delenv(fast_sidecar.ENV_FLAG, raising=False)
    assert read_cached_own_fast("same", first).spans[0].label == "intro"
    assert read_cached_own_fast("same", second).spans[0].label == "outro"


@pytest.mark.requirement("STRUCTUI-16242")
def test_corrupt_or_old_sidecars_are_per_id_misses_without_mutation(tmp_path: Path):
    """[if] a cache is unreadable or old [then] it remains unchanged and is null [else stop]."""
    corrupt = fast_sidecar.fast_path(tmp_path, "corrupt")
    corrupt.parent.mkdir(parents=True, exist_ok=True)
    corrupt.write_text("{not-json", encoding="utf-8", newline="\n")
    before = corrupt.read_bytes()
    listing = sorted(path.name for path in corrupt.parent.iterdir())
    assert read_cached_own_fast("corrupt", tmp_path) is None
    assert corrupt.read_bytes() == before
    assert sorted(path.name for path in corrupt.parent.iterdir()) == listing

    _write(tmp_path, "old", _doc("old", [_section(0, "intro")], producer_version="0.0.0"))
    assert read_cached_own_fast("old", tmp_path) is None


def test_stable_id_validator_rejects_path_forms():
    """[if] an id is path-like [then] validation rejects it before disk access [else stop]."""
    for stable_id in (".", "..", "a..b", "a/b", "a\\b", "C:track", "bad\x00id"):
        with pytest.raises(ValueError):
            validate_stable_id(stable_id)
