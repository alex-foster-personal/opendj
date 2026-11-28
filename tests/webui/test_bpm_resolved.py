"""BPM-RESOLVED-01: the library row shows the tempo `/anlz` serves the deck.

Capriccio D'inverno on "Viva - The cut" (Wed 4 Nov 2026): our own fit was
137.69 BPM at confidence 0.0, so `/anlz` served Mixed In Key's 139.41 grid
(GRID-MIK-01) while the BPM column still read 137.69.

[if] our own fit is low-confidence and the file has a MIK tempo [then] the row lists the tempo /anlz serves the deck, [else stop].

Regression lines:
  if a low-confidence own BPM with a MIK tempo does not list the MIK tempo then broken
  if the listed BPM differs from the tempo /anlz serves the deck then broken
  if a rekordbox or user-edited BPM changes then broken
  if a confident own BPM changes then broken
  if a track with a stored grid edit changes (the deck serves it as edited) then broken

-Claude
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from apps.analysis import selection
from apps.shared import id3v2
from apps.shared.mik_tags import MikTagValues
from apps.shared.state import db as state_db
from apps.shared.state import grid_edit, tempo_pick
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server import mik_tag_cache
from apps.webui.server.backend import Provenance, Track
from apps.webui.server.rb_vendor_pkg import grid_phase_overlay, track_rows

pytestmark = pytest.mark.requirement("BPM-RESOLVED-01")

OWN_BPM, MIK_TEMPO = 137.69, 139.413


def _line(bpm: float, first: float, n: int) -> list[float]:
    return [round(first + i * 60.0 / bpm, 5) for i in range(n)]


def _capriccio_file(tmp_path: Path) -> Path:
    path = tmp_path / "capriccio.mp3"
    path.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 64)
    tag = id3v2.load_or_new(path)
    body = {"source": "mixedinkey", "tempo": MIK_TEMPO, "beats": _line(MIK_TEMPO, 2.13824, 64)}
    tag.set_geob("BeatGrid", base64.b64encode(json.dumps(body).encode()), mime="application/json")
    id3v2.save(path, tag)
    return path


def _track(path: Path, *, source: str, confidence: float | None, sid: str = "c" * 40) -> Track:
    prov = Provenance(
        value=OWN_BPM, source=source, confidence=confidence, modified_at="2026-11-04T00:00:00Z", status="ok"
    )
    return Track(stable_id=sid, title="Capriccio D'inverno", bpm=OWN_BPM, file_path=str(path), provenance={"bpm": prov})


def _row(tmp_path: Path, track: Track) -> dict:
    mik_tag_cache._memo.clear()
    selection.reset_toggles()
    state = tmp_path / "state" / "state.db"
    state.parent.mkdir(exist_ok=True)
    return track_rows.build_track_rows([track], data_dir=tmp_path, state_db_path=state)[0]


def _deck_bpm(tmp_path: Path, path: Path, monkeypatch: pytest.MonkeyPatch) -> float:
    """The tempo `/anlz` serves for the same own fit and the same file."""
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: path)
    block = {
        "source": "own",
        "status": "ok",
        "reason": None,
        "bpm": OWN_BPM,
        "bpm_confidence": 0.0,
        "beat_count": 64,
        "beats": [{"n": i % 4 + 1, "bpm": OWN_BPM, "t": t} for i, t in enumerate(_line(OWN_BPM, 0.63297, 64))],
    }
    out = grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []},
        "sid",
        share=False,
        user_edit_stored=False,
        state_db_path=tmp_path / "state.db",
    )
    assert out["grid_source"] == "mik", out["grid_source_reason"]
    return float(out["beatgrid"]["bpm"])


def test_low_confidence_own_bpm_lists_the_mik_tempo_the_deck_plays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _capriccio_file(tmp_path)
    row = _row(tmp_path, _track(path, source="own_beatgrid.backfill", confidence=0.0))
    assert row["bpm"] == pytest.approx(139.41), (
        f"if a low-confidence own BPM with a MIK tempo does not list MIK's then broken: {row['bpm']}"
    )
    assert row["bpm"] == _deck_bpm(tmp_path, path, monkeypatch), (
        "if the library BPM differs from what /anlz serves the deck then broken"
    )
    assert row["bpm_source"] == "mik_beatgrid"
    assert row["bpm_method"] == "BPM from Mixed In Key (our analysis was low-confidence)"


@pytest.mark.parametrize(
    ("source", "confidence"),
    [("rekordbox", None), ("webui", None), ("own_beatgrid.backfill", 0.91)],
    ids=["rekordbox", "user-edit", "confident-own"],
)
def test_rekordbox_user_edited_and_confident_bpms_are_unchanged(
    tmp_path: Path, source: str, confidence: float | None
) -> None:
    row = _row(tmp_path, _track(_capriccio_file(tmp_path), source=source, confidence=confidence))
    assert (row["bpm"], row["bpm_source"]) == (OWN_BPM, source), f"if a {source} BPM changes then broken"


def test_a_stored_grid_edit_keeps_our_bpm(tmp_path: Path) -> None:
    track = _track(_capriccio_file(tmp_path), source="own_beatgrid.backfill", confidence=0.0)
    state = tmp_path / "state" / "state.db"
    state.parent.mkdir()
    conn = state_db.open_rw(state)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        writer.upsert_track(
            stable_id=track.stable_id,
            stable_id_tier="inferred",
            title=track.title,
            artists=["Viva"],
            album=None,
            isrc=None,
            duration_ms=None,
            file_path=track.file_path,
        )
        edits = {"own": grid_edit.make_edit(12.0, 0)}
        writer.set_field(
            track.stable_id,
            grid_edit.FIELD,
            grid_edit.blob(edits),
            source=grid_edit.OWN_SOURCE,
            modified_at="2026-11-04T00:00:00Z",
        )
    finally:
        writer.close()
        conn.close()
    row = _row(tmp_path, track)
    assert row["bpm"] == OWN_BPM, "if a grid-edited track (served as edited) lists MIK's tempo then broken"


def test_a_mapped_track_on_the_rekordbox_grid_lane_keeps_our_bpm(tmp_path: Path) -> None:
    """The deck serves rekordbox's grid there (lane default rbx), so MIK never stands in."""
    selection.reset_toggles()
    wire = {"bpm_source": "own_beatgrid.backfill", "bpm_confidence": 0.0}
    mik = MikTagValues(key=None, bpm=139.41)
    absent = tmp_path / "absent.db"
    mapped = track_rows.deck_resolved_bpm(
        wire, mik, own_bpm=OWN_BPM, stable_id="m", has_rb_mapping=True, state_db_path=absent
    )
    unmapped = track_rows.deck_resolved_bpm(
        wire, mik, own_bpm=OWN_BPM, stable_id="u", has_rb_mapping=False, state_db_path=absent
    )
    assert mapped == {}, "if MIK relabels a track whose deck serves the rekordbox grid then broken"
    assert unmapped["bpm"] == 139.41


# ---------------------------------------------------------------- GRID-OCTAVE-01


def _tagged(tmp_path: Path, tempo: float, first: float) -> Path:
    path = tmp_path / f"t{tempo}.mp3"
    path.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 64)
    tag = id3v2.load_or_new(path)
    body = {"source": "mixedinkey", "tempo": tempo, "beats": _line(tempo, first, 64)}
    tag.set_geob("BeatGrid", base64.b64encode(json.dumps(body).encode()), mime="application/json")
    id3v2.save(path, tag)
    return path


def _anlz(tmp_path: Path, path: Path, own_bpm: float, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: path)
    block = {
        "source": "own",
        "status": "ok",
        "reason": None,
        "bpm": own_bpm,
        "bpm_confidence": 0.0,
        "beat_count": 128,
        "beats": [{"n": i % 4 + 1, "bpm": own_bpm, "t": t} for i, t in enumerate(_line(own_bpm, 0.5, 128))],
    }
    return grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []},
        "sid",
        share=False,
        user_edit_stored=False,
        state_db_path=tmp_path / "state.db",
    )


@pytest.mark.requirement("GRID-OCTAVE-01")
@pytest.mark.parametrize(
    ("own", "mik", "listed", "grid_source"),
    [(174.9, 87.5, 174.9, "own"), (129.59, 93.75, 129.59, "own_disputed"), (137.69, 139.413, 139.41, "mik")],
    ids=["dnb-half-tempo", "grey-non-octave", "capriccio-near"],
)
def test_library_bpm_equals_the_anlz_tempo_for_octave_disputed_and_near(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own: float, mik: float, listed: float, grid_source: str
) -> None:
    path = _tagged(tmp_path, mik, 0.5)
    prov = Provenance(
        value=own, source="own_beatgrid.backfill", confidence=0.0, modified_at="2026-11-05T00:00:00Z", status="ok"
    )
    row = _row(tmp_path, Track(stable_id="d" * 40, title="t", bpm=own, file_path=str(path), provenance={"bpm": prov}))
    out = _anlz(tmp_path, path, own, monkeypatch)
    assert out["grid_source"] == grid_source, out["grid_source_reason"]
    assert row["bpm"] == pytest.approx(listed), (
        f"if the library lists {row['bpm']} for a {own} vs MIK {mik} track then broken"
    )
    assert row["bpm"] == pytest.approx(float(out["beatgrid"]["bpm"])), (
        "if the library BPM differs from what /anlz serves the deck then broken"
    )
    if grid_source == "own_disputed":
        assert f"Mixed In Key says {mik:.2f} BPM, our analysis {own:.2f} BPM; check the grid" in row["bpm_method"]
        assert row["bpm_status"] == "ok", "if a disputed tempo shows as failed in the cell then broken"


# ---------------------------------------------------------------- GRID-OCTAVE-02


def _store_pick(state: Path, track: Track, pick: str | None) -> None:
    conn = state_db.open_rw(state)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test")
    try:
        writer.upsert_track(
            stable_id=track.stable_id,
            stable_id_tier="inferred",
            title=track.title,
            artists=["Viva"],
            album=None,
            isrc=None,
            duration_ms=None,
            file_path=track.file_path,
        )
        writer.set_field(
            track.stable_id,
            tempo_pick.FIELD,
            tempo_pick.blob(pick),
            source=tempo_pick.OWN_SOURCE,
            modified_at="2026-11-05T00:00:00Z",
        )
    finally:
        writer.close()
        conn.close()


def _grey(tmp_path: Path) -> Track:
    path = _tagged(tmp_path, 93.75, 0.5)
    prov = Provenance(
        value=129.59, source="own_beatgrid.backfill", confidence=0.0, modified_at="2026-11-05T00:00:00Z", status="ok"
    )
    return Track(stable_id="e" * 40, title="Grey", bpm=129.59, file_path=str(path), provenance={"bpm": prov})


@pytest.mark.requirement("GRID-OCTAVE-02")
def test_a_disputed_row_carries_the_flag_and_both_tempos(tmp_path: Path) -> None:
    row = _row(tmp_path, _grey(tmp_path))
    assert row["bpm"] == 129.59 and row["bpm_disputed"] is True and row["bpm_pick"] is None
    assert row["bpm_alternatives"] == [{"source": "own", "bpm": 129.59}, {"source": "mik", "bpm": 93.75}]


@pytest.mark.requirement("GRID-OCTAVE-02")
def test_picking_mik_moves_the_library_and_the_deck_together(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    track = _grey(tmp_path)
    state = tmp_path / "state" / "state.db"
    state.parent.mkdir()
    _store_pick(state, track, "mik")
    row = _row(tmp_path, track)
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: Path(track.file_path))
    block = {
        "source": "own",
        "status": "ok",
        "reason": None,
        "bpm": 129.59,
        "bpm_confidence": 0.0,
        "beat_count": 128,
        "beats": [{"n": i % 4 + 1, "bpm": 129.59, "t": t} for i, t in enumerate(_line(129.59, 0.5, 128))],
    }
    out = grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []},
        "sid",
        share=False,
        user_edit_stored=False,
        state_db_path=state,
        tempo_pick="mik",
    )
    assert (row["bpm"], row["bpm_disputed"], row["bpm_pick"]) == (93.75, False, "mik"), (
        "if a MIK pick does not stick in the row then broken"
    )
    assert row["bpm"] == pytest.approx(float(out["beatgrid"]["bpm"])), (
        "if the picked library BPM differs from the deck's then broken"
    )
    _store_pick(state, track, None)
    assert _row(tmp_path, track)["bpm_disputed"] is True, (
        "if clearing the pick does not bring the dispute back then broken"
    )
