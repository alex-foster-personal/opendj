"""GRIDFIT-02: activation inputs follow canonical pointers and expose cheap identity.

Focused tests call `grid_audio_fit_scan._beat_logits` directly so insert order and
version ties do not depend on HTTP routes or `odj-audio`.

[if] a canonical beatgrid exists [then] its activation row is selected, [else stop].
"""

from __future__ import annotations

import json
import os
import sqlite3
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.analysis.canonical import CanonicalError
from apps.analysis.store import open_conn
from apps.webui.server.grid_audio_fit_inputs import activation_snapshot, load_logits
from apps.webui.server.grid_audio_fit_scan import _beat_logits

pytestmark = [pytest.mark.requirement("GRIDFIT-02"), pytest.mark.requirement("GRIDFIT-16699")]

_LOGITS_SID = "f" * 40
_OLD_NPZ_REF = "old-activations.npz"
_NEW_NPZ_REF = "new-activations.npz"
_BAD_NPZ_REF = "bad-activations.npz"
_OLDER_AT = "2026-01-01T00:00:00Z"
_NEWER_AT = "2026-06-01T00:00:00Z"


def _write_logits_npz(path: Path, fill: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        path,
        beat=np.full(8, fill, dtype=np.float16),
        downbeat=np.zeros(8, dtype=np.float16),
        fps=np.int32(50),
    )


def _write_bad_npz(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, beat=np.zeros(4, dtype=np.float16))


class _MapNpz:
    def __init__(self, mapping: dict[str, Path]) -> None:
        self._mapping = mapping

    def resolve_asset_path(self, raw: str) -> Any:
        return SimpleNamespace(resolved=self._mapping.get(raw), reason=None)


def _insert_own_beatgrid(
    conn: sqlite3.Connection,
    *,
    stable_id: str,
    version: str,
    analyzed_at: str,
    npz_ref: str,
) -> None:
    conn.execute(
        "INSERT INTO analysis (stable_id, backend, backend_version, analyzed_at, duration_s, "
        "sample_rate, bpm, bpm_confidence, key_camelot, key_openkey, key_confidence, energy, "
        "energy_source, record_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            stable_id,
            "own_beatgrid.backfill",
            version,
            analyzed_at,
            180.0,
            44_100,
            128.0,
            1.0,
            "8A",
            "1m",
            1.0,
            5,
            "test",
            json.dumps({"features_blob": {"activations": {"npz": npz_ref, "fps": 50}}}),
        ),
    )


def _state_with_rows(tmp_path: Path, order: tuple[str, ...]) -> Path:
    old_npz = tmp_path / "old.npz"
    new_npz = tmp_path / "new.npz"
    _write_logits_npz(old_npz, 1.0)
    _write_logits_npz(new_npz, 9.0)
    state = tmp_path / f"state-{'-'.join(order)}.db"
    conn = open_conn(state)
    rows = {
        "older": ("1.0.0", _OLDER_AT, _OLD_NPZ_REF),
        "newer": ("1.1.0", _NEWER_AT, _NEW_NPZ_REF),
    }
    try:
        for key in order:
            version, analyzed_at, npz_ref = rows[key]
            _insert_own_beatgrid(
                conn,
                stable_id=_LOGITS_SID,
                version=version,
                analyzed_at=analyzed_at,
                npz_ref=npz_ref,
            )
        conn.commit()
    finally:
        conn.close()
    return state


def _resolver(tmp_path: Path) -> _MapNpz:
    return _MapNpz(
        {
            _OLD_NPZ_REF: tmp_path / "old.npz",
            _NEW_NPZ_REF: tmp_path / "new.npz",
        }
    )


def _state_with_malformed_newest(tmp_path: Path, order: tuple[str, ...]) -> Path:
    old_npz = tmp_path / "old.npz"
    bad_npz = tmp_path / "bad.npz"
    _write_logits_npz(old_npz, 1.0)
    _write_bad_npz(bad_npz)
    state = tmp_path / f"state-bad-{'-'.join(order)}.db"
    conn = open_conn(state)
    rows = {
        "older": ("1.0.0", _OLDER_AT, _OLD_NPZ_REF),
        "newer": ("2.0.0", _NEWER_AT, _BAD_NPZ_REF),
    }
    try:
        for key in order:
            version, analyzed_at, npz_ref = rows[key]
            _insert_own_beatgrid(
                conn,
                stable_id=_LOGITS_SID,
                version=version,
                analyzed_at=analyzed_at,
                npz_ref=npz_ref,
            )
        conn.commit()
    finally:
        conn.close()
    return state


def _resolver_with_bad(tmp_path: Path, *, include_bad_mapping: bool) -> _MapNpz:
    mapping: dict[str, Path] = {_OLD_NPZ_REF: tmp_path / "old.npz"}
    if include_bad_mapping:
        mapping[_BAD_NPZ_REF] = tmp_path / "bad.npz"
    return _MapNpz(mapping)


def test_without_pointer_newest_analysis_supplies_activations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no canonical pointer exists [then] newest activations load, [else stop]."""
    _write_logits_npz(tmp_path / "old.npz", 1.0)
    _write_logits_npz(tmp_path / "new.npz", 9.0)
    state = _state_with_rows(tmp_path, ("older", "newer"))
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    logits = _beat_logits(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]
    assert logits is not None
    beat, fps = logits
    np.testing.assert_array_equal(beat, np.full(8, 9.0, dtype=np.float16))
    assert fps == 50.0


@pytest.mark.parametrize("order", (("older", "newer"), ("newer", "older")))
def test_without_pointer_reverse_insert_order_keeps_newest_activations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: tuple[str, str]
) -> None:
    """[if] own-beatgrid rows are inserted in reverse order [then] selection is unchanged, [else stop]."""
    _write_logits_npz(tmp_path / "old.npz", 1.0)
    _write_logits_npz(tmp_path / "new.npz", 9.0)
    state = _state_with_rows(tmp_path, order)
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    logits = _beat_logits(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]
    assert logits is not None
    beat, _fps = logits
    np.testing.assert_array_equal(beat, np.full(8, 9.0, dtype=np.float16))


@pytest.mark.parametrize("include_bad_mapping", (True, False), ids=("unreadable_npz", "unresolved_asset"))
@pytest.mark.parametrize("order", (("older", "newer"), ("newer", "older")))
def test_malformed_newest_activation_does_not_fall_back_to_older_row(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    order: tuple[str, str],
    include_bad_mapping: bool,
) -> None:
    """[if] newest own-beatgrid npz is unreadable [then] _beat_logits is None, [else stop]."""
    state = _state_with_malformed_newest(tmp_path, order)
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    resolver = _resolver_with_bad(tmp_path, include_bad_mapping=include_bad_mapping)
    assert _beat_logits(_LOGITS_SID, resolver) is None  # type: ignore[arg-type]
    # Older row alone is loadable; proves silence is fail-closed, not missing old data.
    only_older = tmp_path / "state-older-only.db"
    conn = open_conn(only_older)
    try:
        _insert_own_beatgrid(
            conn,
            stable_id=_LOGITS_SID,
            version="1.0.0",
            analyzed_at=_OLDER_AT,
            npz_ref=_OLD_NPZ_REF,
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", only_older)
    older_logits = _beat_logits(_LOGITS_SID, resolver)  # type: ignore[arg-type]
    assert older_logits is not None
    beat, _fps = older_logits
    np.testing.assert_array_equal(beat, np.full(8, 1.0, dtype=np.float16))


def test_no_own_beatgrid_row_returns_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no own-beatgrid row exists for the track [then] _beat_logits is None, [else stop]."""
    state = tmp_path / "state-empty.db"
    conn = open_conn(state)
    try:
        conn.execute(
            "INSERT INTO analysis (stable_id, backend, backend_version, analyzed_at, duration_s, "
            "sample_rate, bpm, bpm_confidence, key_camelot, key_openkey, key_confidence, energy, "
            "energy_source, record_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _LOGITS_SID,
                "librosa+madmom",
                "1",
                _NEWER_AT,
                180.0,
                44_100,
                120.0,
                1.0,
                "8A",
                "1m",
                1.0,
                5,
                "test",
                "{}",
            ),
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    assert _beat_logits(_LOGITS_SID, _resolver(tmp_path)) is None  # type: ignore[arg-type]
    bare = tmp_path / "state-no-table.db"
    sqlite3.connect(bare).close()
    monkeypatch.setattr(rb_config, "STATE_DB", bare)
    assert _beat_logits(_LOGITS_SID, _resolver(tmp_path)) is None  # type: ignore[arg-type]


def _point_to(state: Path, version: str, *, backend: str = "own_beatgrid.backfill") -> None:
    conn = open_conn(state)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO analysis_canonical "
            "(stable_id, lane, backend, backend_version, updated_at) VALUES (?, ?, ?, ?, ?)",
            (_LOGITS_SID, "beatgrid", backend, version, _NEWER_AT),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.mark.parametrize("order", (("older", "newer"), ("newer", "older")))
def test_canonical_older_row_supplies_activations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: tuple[str, str]
) -> None:
    """[if] canonical names the older row [then] its logits win over newer rows, [else stop]."""
    state = _state_with_rows(tmp_path, order)
    _point_to(state, "1.0.0")
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    logits = _beat_logits(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]
    assert logits is not None
    np.testing.assert_array_equal(logits[0], np.full(8, 1.0, dtype=np.float16))


def test_canonical_other_producer_supplies_activations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] canonical names another producer [then] its activations are used, [else stop]."""
    state = _state_with_rows(tmp_path, ("older", "newer"))
    conn = open_conn(state)
    try:
        conn.execute(
            "UPDATE analysis SET backend = ? WHERE backend_version = ?",
            ("own_beatgrid.inapp", "1.0.0"),
        )
        conn.commit()
    finally:
        conn.close()
    _point_to(state, "1.0.0", backend="own_beatgrid.inapp")
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    logits = _beat_logits(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]
    assert logits is not None
    np.testing.assert_array_equal(logits[0], np.full(8, 1.0, dtype=np.float16))


def test_canonical_without_activations_does_not_salvage_another_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] canonical has no retained logits [then] another row is never loaded, [else stop]."""
    state = _state_with_rows(tmp_path, ("older", "newer"))
    _point_to(state, "1.0.0")
    conn = open_conn(state)
    try:
        conn.execute("UPDATE analysis SET record_json = '{}' WHERE backend_version = ?", ("1.0.0",))
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    assert _beat_logits(_LOGITS_SID, _resolver(tmp_path)) is None  # type: ignore[arg-type]


def test_dangling_canonical_pointer_fails_explicitly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] canonical points to an absent row [then] corruption fails explicitly, [else stop]."""
    state = _state_with_rows(tmp_path, ("older", "newer"))
    _point_to(state, "9.0.0")
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    with pytest.raises(CanonicalError, match="no such analysis row"):
        _beat_logits(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]


@pytest.mark.parametrize("order", (("older", "newer"), ("newer", "older")))
@pytest.mark.parametrize("same_timestamp", (False, True), ids=("timestamp", "version_tie_break"))
def test_without_pointer_uses_timestamp_then_version(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    order: tuple[str, str],
    same_timestamp: bool,
) -> None:
    """[if] no pointer exists [then] timestamp wins and version breaks exact ties, [else stop]."""
    state = _state_with_rows(tmp_path, order)
    conn = open_conn(state)
    try:
        conn.execute(
            "UPDATE analysis SET analyzed_at = ? WHERE backend_version = ?",
            (_NEWER_AT if same_timestamp else "2026-12-01T00:00:00Z", "1.0.0"),
        )
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    logits = _beat_logits(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]
    assert logits is not None
    expected = 9.0 if same_timestamp else 1.0
    np.testing.assert_array_equal(logits[0], np.full(8, expected, dtype=np.float16))


def test_activation_identity_changes_with_arrival_pointer_reference_and_file_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] activation metadata changes [then] its cache identity changes, [else stop]."""
    state = tmp_path / "state-identity.db"
    open_conn(state).close()
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    resolver = _resolver(tmp_path)
    identities = [activation_snapshot(_LOGITS_SID, resolver).identity]  # type: ignore[arg-type]
    conn = open_conn(state)
    try:
        _insert_own_beatgrid(
            conn,
            stable_id=_LOGITS_SID,
            version="1.0.0",
            analyzed_at=_OLDER_AT,
            npz_ref=_OLD_NPZ_REF,
        )
        _insert_own_beatgrid(
            conn,
            stable_id=_LOGITS_SID,
            version="1.1.0",
            analyzed_at=_NEWER_AT,
            npz_ref=_NEW_NPZ_REF,
        )
        conn.commit()
    finally:
        conn.close()
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    _write_logits_npz(tmp_path / "new.npz", 9.0)
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    stat = (tmp_path / "new.npz").stat()
    os.utime(tmp_path / "new.npz", ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    with (tmp_path / "new.npz").open("ab") as stream:
        stream.write(b"extra")
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    _point_to(state, "1.0.0")
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    conn = open_conn(state)
    try:
        conn.execute(
            "UPDATE analysis SET record_json = ? WHERE backend_version = ?",
            (json.dumps({"features_blob": {"activations": {"npz": _NEW_NPZ_REF}}}), "1.0.0"),
        )
        conn.commit()
    finally:
        conn.close()
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    conn = open_conn(state)
    try:
        conn.execute("DELETE FROM analysis_canonical")
        conn.commit()
    finally:
        conn.close()
    identities.append(activation_snapshot(_LOGITS_SID, resolver).identity)  # type: ignore[arg-type]
    assert all(before != after for before, after in pairwise(identities))


def test_activation_snapshot_does_not_load_arrays_and_pins_the_chosen_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] canonical moves after snapshot [then] the captured row stays pinned, [else stop]."""
    state = _state_with_rows(tmp_path, ("older", "newer"))
    _point_to(state, "1.0.0")
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    real_load = np.load

    def forbid_load(*args: object, **kwargs: object) -> None:
        pytest.fail("metadata snapshot must not read activation arrays")

    monkeypatch.setattr(np, "load", forbid_load)
    snapshot = activation_snapshot(_LOGITS_SID, _resolver(tmp_path))  # type: ignore[arg-type]
    _point_to(state, "1.1.0")
    assert snapshot.identity != activation_snapshot(_LOGITS_SID, _resolver(tmp_path)).identity  # type: ignore[arg-type]
    monkeypatch.setattr(np, "load", real_load)
    logits = load_logits(snapshot)
    assert logits is not None
    np.testing.assert_array_equal(logits[0], np.full(8, 1.0, dtype=np.float16))
