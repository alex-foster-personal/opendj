"""Packed waveform bands: lossless, small, old rows still read, old rows rewritten.

[if] a waveform record is stored [then] its bands are packed and read back as the same floats, [else stop].

-Claude
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from apps.analysis.backends.own_waveform import BACKEND_NAME, record_from_peaks
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import _record_to_json, open_conn, upsert_record
from apps.analysis_waveform import packed, packed_migrate
from apps.analysis_waveform.bands import _bands_payload_python, measured_peak_bands, pwv6_scaled_bands
from apps.analysis_waveform.lane_payload import build_waveform_payload
from apps.analysis_waveform.version import PRODUCER_VERSION

pytestmark = pytest.mark.requirement("ANALYSIS-17289")

FULL_TRACK_COLUMNS = 39_302


def _peaks(n: int, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, size=(n, 3), dtype=np.uint8)


def _record(stable_id: str, n: int, seed: int = 0) -> AnalysisRecord:
    return record_from_peaks(
        stable_id, _peaks(n, seed), duration_s=n / 150.0, sample_rate=44_100, decode_fingerprint="ab" * 32
    )


def _old_float_json(rec: AnalysisRecord) -> str:
    """What a row looked like before packing: AnalysisRecord.to_json as stored."""
    return rec.to_json()


@pytest.mark.parametrize("seed", range(8))
def test_round_trip_equals_todays_float_payload(seed: int) -> None:
    n = int(np.random.default_rng(seed + 100).integers(1, 3000))
    peaks = _peaks(n, seed)
    payload = build_waveform_payload(peaks)
    # Today's reference: the pure-Python payload, whichever path built `payload`.
    overview = _overview(peaks)
    reference = {
        "preview": _bands_payload_python(pwv6_scaled_bands(overview), int(overview.shape[0])),
        "detail": _bands_payload_python(measured_peak_bands(peaks), n),
    }
    packed_payload = packed.pack_payload(payload)
    for section in ("preview", "detail"):
        for band in ("low", "mid", "high"):
            assert packed.is_packed(packed_payload[section][band]), (section, band)
    expanded = packed.expand_payload(json.loads(json.dumps(packed_payload)))
    assert expanded == payload
    assert expanded["detail"] == reference["detail"]
    assert expanded["preview"] == reference["preview"]
    assert packed.expand_detail(packed_payload) == payload["detail"]


def _overview(peaks: np.ndarray) -> np.ndarray:
    from apps.analysis_waveform.bands import _downsample_max
    from apps.analysis_waveform.decode import OVERVIEW_COLUMNS

    return _downsample_max(peaks, OVERVIEW_COLUMNS)


def test_inexact_band_stays_a_list() -> None:
    block = {"length": 2, "low": [0.12345, 0.5], "mid": [0.0, 0.0], "high": [True, 0.0]}
    out = packed.pack_bands(block, 127.0)
    assert out["low"] == [0.12345, 0.5]
    assert out["high"] == [True, 0.0]
    assert packed.is_packed(out["mid"])
    assert packed.unpack_bands(out) == block


def test_full_track_record_packs_under_200_kb() -> None:
    rec = _record("sid-size", FULL_TRACK_COLUMNS)
    before = len(_old_float_json(rec))
    after = len(_record_to_json(rec))
    print(f"record_json bytes: floats {before}, packed {after}")
    assert before > 600_000
    assert after < 200_000


def test_store_reads_packed_and_old_rows_as_floats(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    open_conn(db).close()
    new = _record("sid-new", 5_000, seed=1)
    upsert_record(new, db_path=db)
    conn = sqlite3.connect(db)
    raw = conn.execute("SELECT record_json FROM analysis WHERE stable_id='sid-new'").fetchone()[0]
    assert '"enc":"u8b64"' in raw
    assert AnalysisRecord.from_json(raw).lanes["waveform"].payload == new.lanes["waveform"].payload
    old = _record("sid-old", 5_000, seed=2)
    assert AnalysisRecord.from_json(_old_float_json(old)).lanes["waveform"].payload == old.lanes["waveform"].payload
    conn.close()


def test_overlay_reader_serves_floats_from_a_packed_row(tmp_path: Path) -> None:
    from apps.webui.server.rb_vendor_pkg import own_waveform_overlay

    rec = _record("sid-overlay", 2_000, seed=3)
    stored = AnalysisRecord.from_json(_record_to_json(rec))
    block = own_waveform_overlay._waveform_block(stored.lanes["waveform"])
    assert block["detail"] == rec.lanes["waveform"].payload["detail"]
    assert block["preview"] == rec.lanes["waveform"].payload["preview"]
    old = AnalysisRecord.from_json(_old_float_json(rec))
    assert own_waveform_overlay._waveform_block(old.lanes["waveform"]) == block


def _seed_old_rows(db: Path) -> list[AnalysisRecord]:
    open_conn(db).close()
    conn = sqlite3.connect(db)
    recs = [_record(f"sid-{i}", FULL_TRACK_COLUMNS // 4 + i, seed=i) for i in range(3)]
    for rec in recs:
        conn.execute(
            "INSERT INTO analysis (stable_id, backend, backend_version, analyzed_at, duration_s, sample_rate,"
            " bpm, bpm_confidence, key_camelot, key_openkey, key_confidence, energy, energy_source, record_json)"
            " VALUES (?, ?, ?, '2026-12-01T00:00:00Z', 1.0, 44100, 0, 0, '', '', 0, 0, 'inferred', ?)",
            (rec.stable_id, BACKEND_NAME, PRODUCER_VERSION, _old_float_json(rec)),
        )
    conn.commit()
    conn.close()
    return recs


_SCALARS = (
    "SELECT stable_id, backend, backend_version, analyzed_at, duration_s, bpm, key_camelot,"
    " json_extract(record_json, '$.bpm'), json_extract(record_json, '$.key_camelot'),"
    " json_extract(record_json, '$.producer_version'), json_extract(record_json, '$.lanes.waveform.status'),"
    " json_extract(record_json, '$.lanes.waveform.payload.detail.length')"
    " FROM analysis ORDER BY stable_id"
)


def test_migration_rewrites_old_rows_and_keeps_scalars(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(packed_migrate.CFG, "MIN_BYTES", 10_000)
    db = tmp_path / "state.db"
    recs = _seed_old_rows(db)
    conn = sqlite3.connect(db)
    scalars_before = conn.execute(_SCALARS).fetchall()
    raw_before = conn.execute("SELECT record_json FROM analysis ORDER BY stable_id").fetchall()
    conn.close()

    dry = packed_migrate.pack_old_rows(db, dry_run=True)
    assert dry.rows == 3
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT record_json FROM analysis ORDER BY stable_id").fetchall() == raw_before
    conn.close()

    report = packed_migrate.pack_old_rows(db)
    assert report.rows == 3 and report.bytes_after < report.bytes_before / 3
    conn = sqlite3.connect(db)
    assert conn.execute(_SCALARS).fetchall() == scalars_before
    rows = dict(conn.execute("SELECT stable_id, record_json FROM analysis").fetchall())
    conn.close()
    for rec in recs:
        assert '"enc":"u8b64"' in rows[rec.stable_id]
        assert AnalysisRecord.from_json(rows[rec.stable_id]).lanes["waveform"].payload == rec.lanes["waveform"].payload
    assert packed_migrate.pack_old_rows(db).rows == 0
    assert packed_migrate.main([str(db), "--dry-run"]) == 0


def test_state_maintenance_packs_old_rows_gradually(tmp_path: Path, monkeypatch) -> None:
    from apps.webui.server import state_maintenance

    monkeypatch.setattr(packed_migrate.CFG, "MIN_BYTES", 10_000)
    monkeypatch.setattr(state_maintenance.CFG, "PACK_ROWS_PER_TICK", 2)
    db = tmp_path / "state.db"
    _seed_old_rows(db)
    m = state_maintenance.StateMaintenance(state_db_path=db)
    m.tick()
    conn = sqlite3.connect(db)
    count = "SELECT count(*) FROM analysis WHERE instr(record_json, 'u8b64') > 0"
    assert conn.execute(count).fetchone()[0] == 2
    m.tick()
    assert conn.execute(count).fetchone()[0] == 3
    conn.close()


def _legacy_band(n: int, scale: float, seed: int) -> list[float]:
    ks = np.random.default_rng(seed).integers(0, 256, size=n)
    return [round(int(k) / scale, 4) for k in ks]


def test_scale_255_band_packs_and_round_trips() -> None:
    # own_waveform.backfill 1.0.0 and 1.4.0 detail: round(k / 255, 4).
    band = _legacy_band(5_000, 255.0, 1)
    payload = {
        "kind": "tri",
        "preview": {"length": 0},
        "detail": {"length": 5_000, "low": band, "mid": band, "high": band},
    }
    out = packed.pack_payload(payload)
    assert packed.is_packed(out["detail"]["low"]) and out["detail"]["low"]["scale"] == 255.0
    assert packed.expand_payload(json.loads(json.dumps(out))) == payload


def test_mixed_record_packs_each_band_with_its_own_scale() -> None:
    scales = packed.section_scales()
    detail = {
        "length": 3_000,
        "low": _legacy_band(3_000, scales["detail"], 2),
        "mid": _legacy_band(3_000, 255.0, 3),
        "high": _legacy_band(3_000, 127.0, 4),
    }
    preview = {"length": 400, "low": _legacy_band(400, 127.0, 5), "mid": _legacy_band(400, 255.0, 6), "high": [0.12345]}
    payload = {"kind": "tri", "preview": preview, "detail": detail}
    out = packed.pack_payload(payload)
    assert [out["detail"][b]["scale"] for b in ("low", "mid", "high")] == [scales["detail"], 255.0, 127.0]
    assert out["preview"]["low"]["scale"] == 127.0 and out["preview"]["mid"]["scale"] == 255.0
    assert out["preview"]["high"] == [0.12345]
    assert packed.expand_payload(json.loads(json.dumps(out))) == payload


def test_migration_finds_short_track_rows(tmp_path: Path) -> None:
    # A 70 s track (10,526 columns) stored as floats is about 225 KB, under the
    # old 300 KB floor; 72 such 1.6.0 rows were skipped on the owner's library.
    db = tmp_path / "state.db"
    open_conn(db).close()
    rec = _record("sid-short", 10_526, seed=7)
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO analysis (stable_id, backend, backend_version, analyzed_at, duration_s, sample_rate,"
        " bpm, bpm_confidence, key_camelot, key_openkey, key_confidence, energy, energy_source, record_json)"
        " VALUES (?, ?, ?, '2026-12-01T00:00:00Z', 1.0, 44100, 0, 0, '', '', 0, 0, 'inferred', ?)",
        (rec.stable_id, BACKEND_NAME, PRODUCER_VERSION, _old_float_json(rec)),
    )
    conn.commit()
    conn.close()
    assert len(_old_float_json(rec)) < 300_000
    assert packed_migrate.candidate_keys(db) == [(rec.stable_id, BACKEND_NAME, PRODUCER_VERSION)]
    assert packed_migrate.pack_old_rows(db).rows == 1
    assert packed_migrate.candidate_keys(db) == []
