"""GRID-MIK-01: Mixed In Key's BeatGrid as cross-check and fallback for the served grid.

Numbers mirror the Wed 4 Nov 2026 "Viva - The cut" measurements: Aria (ASCO)
own 132 BPM, 11 ms early of MIK; Capriccio D'inverno own 137.69 BPM at
confidence 0.0 against MIK 139.41; Bach to the Future, own confident and MIK
160 ms off it.

-Claude
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from apps.analysis_beatgrid import mik_grid
from apps.shared import id3v2
from apps.webui.server.rb_vendor_pkg import grid_phase_overlay


def _line(bpm: float, first: float, n: int) -> list[float]:
    return [first + i * 60.0 / bpm for i in range(n)]


def _own_block(bpm: float, first: float, n: int = 64, *, confidence: float = 0.91) -> dict:
    return {
        "source": "own", "status": "ok", "reason": None, "bpm": bpm, "bpm_confidence": confidence,
        "beat_count": n, "static_grid_untrusted": False,
        "beats": [{"n": i % 4 + 1, "bpm": bpm, "t": t} for i, t in enumerate(_line(bpm, first, n))],
    }


def _mik(bpm: float, first: float, n: int = 64) -> mik_grid.MikBeatGrid:
    return mik_grid.MikBeatGrid(tempo=bpm, beats=tuple(_line(bpm, first, n)))


def _geob(body: dict) -> tuple[str, str, str, bytes]:
    return ("application/json", "", "BeatGrid", base64.b64encode(json.dumps(body).encode()))


# ---------------------------------------------------------------- parse


def test_parse_reads_tempo_and_beats_from_a_mixedinkey_frame() -> None:
    grid = mik_grid.parse_mik_beatgrid([_geob({"source": "mixedinkey", "tempo": 132.0007, "beats": _line(132.0, 1.0076, 20)})])
    assert grid is not None, "if a mixedinkey BeatGrid is present but parse returns None then broken"
    assert grid.tempo == pytest.approx(132.0007) and len(grid.beats) == 20


@pytest.mark.parametrize(
    "body",
    [
        {"source": "serato", "tempo": 132.0, "beats": _line(132.0, 1.0, 20)},
        {"source": "mixedinkey", "tempo": 132.0, "beats": _line(132.0, 1.0, 5)},
        {"source": "mixedinkey", "tempo": 9.0, "beats": _line(132.0, 1.0, 20)},
        {"source": "mixedinkey", "tempo": 132.0, "beats": [2.0, 1.0, *_line(132.0, 3.0, 20)]},
        {"source": "mixedinkey", "tempo": "fast", "beats": []},
    ],
)
def test_parse_refuses_anything_that_is_not_a_mik_grid(body: dict) -> None:
    assert mik_grid.parse_mik_beatgrid([_geob(body)]) is None, "if a non-grid parses as a MIK grid then broken"


def test_parse_refuses_a_payload_that_is_not_base64_json() -> None:
    assert mik_grid.parse_mik_beatgrid([("application/json", "", "BeatGrid", b"%%%not base64")]) is None


# ---------------------------------------------------------------- policy


def test_confident_own_grid_11_ms_early_moves_onto_mik_phase() -> None:
    choice = mik_grid.choose_grid(_own_block(132.0, 0.99615), _mik(132.0007, 1.00764), own_confidence=0.91, has_tempo_changes=False)
    assert (choice.source, choice.phase) == ("own", "mik"), f"if an Aria-like 11 ms error is not snapped then broken: {choice.reason}"
    moved = choice.block["beats"][0]["t"] - 0.99615
    assert moved == pytest.approx(0.0115, abs=0.0005), "if the snap moves the grid by anything but MIK's offset then broken"
    assert [b["n"] for b in choice.block["beats"][:4]] == [1, 2, 3, 4], "if the snap renumbers bars then broken"


def test_low_confidence_wrong_tempo_own_grid_is_replaced_by_mik() -> None:
    choice = mik_grid.choose_grid(_own_block(137.69, 0.63297, confidence=0.0), _mik(139.413, 2.13824), own_confidence=0.0, has_tempo_changes=True)
    assert choice.source == "mik" and choice.replaced_by_mik, "if a Capriccio-like misfit keeps our grid then broken"
    assert choice.block["bpm"] == pytest.approx(139.41)
    assert {b["bpm"] for b in choice.block["beats"]} == {139.413}
    # Our downbeat 0.633 s sits before MIK's first beat (2.138 s): 3.5 beats
    # earlier on MIK's line, so bar 1 extrapolates to 4 beats after it.
    bar_one = next(b["t"] for b in choice.block["beats"] if b["n"] == 1)
    off_beats = (bar_one - 0.63297) * 139.413 / 60.0
    assert abs(off_beats - round(off_beats)) < 0.5 and round(off_beats) % 4 == 0, "if MIK's bars are not anchored on our downbeat then broken"


def test_confident_own_grid_far_from_mik_is_kept() -> None:
    block = _own_block(92.0, 2.34067, confidence=0.95)
    choice = mik_grid.choose_grid(block, _mik(92.0, 2.34067 - 0.1608), own_confidence=0.95, has_tempo_changes=False)
    assert choice.source == "own" and choice.block["beats"] == block["beats"], "if MIK's 160 ms error replaces a confident grid then broken"
    assert "beyond" in choice.reason


def test_rekordbox_grid_is_never_touched() -> None:
    block = {**_own_block(128.0, 0.5), "source": "rekordbox"}
    choice = mik_grid.choose_grid(block, _mik(128.0, 0.51), own_confidence=None, has_tempo_changes=False)
    assert choice.source == "rekordbox" and choice.block == block, "if MIK overrides rekordbox then broken"


def test_missing_own_grid_falls_back_to_mik_with_bar_phase_untrusted() -> None:
    block = {"source": "own", "status": "missing", "reason": "no own record", "beat_count": 0, "beats": []}
    choice = mik_grid.choose_grid(block, _mik(140.0, 0.3), own_confidence=None, has_tempo_changes=False)
    assert choice.source == "mik" and choice.block["status"] == "ok" and choice.block["beat_count"] == 64
    assert choice.block.get("bar_phase_untrusted") is True, "if a guessed bar 1 is served as trusted then broken"


def test_no_mik_grid_leaves_the_block_unchanged() -> None:
    block = _own_block(130.0, 0.04)
    choice = mik_grid.choose_grid(block, None, own_confidence=0.0, has_tempo_changes=False)
    assert choice.source == "own" and choice.block == block


def test_agreeing_grids_are_not_moved() -> None:
    block = _own_block(140.0, 0.5)
    choice = mik_grid.choose_grid(block, _mik(140.0, 0.502), own_confidence=0.85, has_tempo_changes=False)
    assert choice.source == "own" and choice.block["beats"] == block["beats"]


# ---------------------------------------------------------------- GRID-OCTAVE-01 (live Viva/OLTF survey, Thu 5 Nov 2026)


@pytest.mark.requirement("GRID-OCTAVE-01")
def test_half_tempo_mik_keeps_our_dnb_tempo_and_lends_its_phase() -> None:
    """Pray for Me x Persian March: ours 174.9 at low confidence, MIK 87.5 (every other beat of ours, 8 ms later).

    [if] a half-tempo MIK grid replaces our D&B tempo or fails to lend its phase [then] the deck BPM halves, [else stop].
    """
    block = _own_block(174.9, 0.40, n=128, confidence=0.2)
    on_ours = [b["t"] + 0.008 for b in block["beats"][::2]]
    mik = mik_grid.MikBeatGrid(tempo=87.5, beats=tuple(on_ours))
    choice = mik_grid.choose_grid(block, mik, own_confidence=0.2, has_tempo_changes=False)
    assert choice.source == "own" and not choice.replaced_by_mik, f"if MIK's half tempo replaces our D&B grid then broken: {choice.reason}"
    assert choice.block["bpm"] == 174.9 and choice.block["beat_count"] == 128, "if the deck BPM or beat density halves then broken"
    assert choice.phase == "mik" and choice.phase_shift_ms == pytest.approx(8.0, abs=0.5), "if MIK's phase does not align our lines then broken"
    assert [b["n"] for b in choice.block["beats"][:4]] == [1, 2, 3, 4], "if the octave phase snap renumbers bars then broken"
    assert "half" in choice.reason


@pytest.mark.requirement("GRID-OCTAVE-01")
def test_octave_mik_off_our_lines_keeps_ours_unmoved() -> None:
    """[if] an octave MIK grid off our beat lines moves our grid [then] a good grid is shifted wrongly, [else stop]."""
    block = _own_block(174.0, 0.40, n=128, confidence=0.1)
    mik = mik_grid.MikBeatGrid(tempo=87.0, beats=tuple(t + 0.17 for t in _line(87.0, 0.40, 64)))
    choice = mik_grid.choose_grid(block, mik, own_confidence=0.1, has_tempo_changes=False)
    assert (choice.source, choice.phase) == ("own", "fitted") and choice.block["beats"] == block["beats"]


@pytest.mark.parametrize(
    ("own", "mik"),
    [(129.59, 93.75), (126.0, 87.5), (137.3, 103.43), (100.0, 125.02), (110.17, 117.47), (115.38, 125.0)],
    ids=["grey", "good-times", "tank", "believer", "carmen", "perception"],
)
@pytest.mark.requirement("GRID-OCTAVE-01")
def test_non_octave_disagreement_over_6_percent_keeps_ours_flagged(own: float, mik: float) -> None:
    """[if] a non-octave MIK tempo over 6 percent away silently replaces ours [then] the deck plays a wrong tempo unflagged, [else stop]."""
    block = _own_block(own, 0.3, confidence=0.0)
    choice = mik_grid.choose_grid(block, _mik(mik, 0.31), own_confidence=0.0, has_tempo_changes=True)
    assert choice.source == "own_disputed", f"if {mik} silently replaces our {own} then broken: {choice.reason}"
    assert choice.block == block and not choice.replaced_by_mik
    assert choice.reason == f"Mixed In Key says {mik:.2f} BPM, our analysis {own:.2f} BPM; check the grid"


@pytest.mark.requirement("GRID-OCTAVE-01")
def test_confident_grid_far_from_mik_tempo_is_flagged_too() -> None:
    """[if] a confident own grid far from MIK's tempo is not flagged [then] the dispute is hidden, [else stop]."""
    choice = mik_grid.choose_grid(_own_block(129.59, 0.3), _mik(93.75, 0.31), own_confidence=0.9, has_tempo_changes=False)
    assert choice.source == "own_disputed"


@pytest.mark.parametrize(("own", "mik"), [(137.69, 139.413), (107.6, 108.85)], ids=["capriccio", "fifth-of-beethoven"])
@pytest.mark.requirement("GRID-OCTAVE-01")
def test_within_6_percent_low_confidence_serves_mik(own: float, mik: float) -> None:
    """[if] a near MIK tempo is not served over a low-confidence own grid [then] the deck keeps a worse grid, [else stop]."""
    choice = mik_grid.choose_grid(_own_block(own, 0.63, confidence=0.0), _mik(mik, 2.13), own_confidence=0.0, has_tempo_changes=True)
    assert choice.source == "mik", f"if a near MIK tempo is not served then broken: {choice.reason}"
    assert choice.block["bpm"] == pytest.approx(mik, abs=0.005)


@pytest.mark.parametrize(
    ("own", "mik", "verdict"),
    [
        (174.9, 87.5, "octave"), (79.0, 158.0, "octave"), (129.59, 93.75, "disputed"),
        (137.69, 139.41, "near"), (140.0, 140.0, "near"), (None, 128.0, "near"),
    ],
)
@pytest.mark.requirement("GRID-OCTAVE-01")
def test_compare_tempo(own: float | None, mik: float, verdict: str) -> None:
    """[if] compare_tempo misclassifies octave, near or disputed tempos [then] grid choice goes wrong, [else stop]."""
    assert mik_grid.compare_tempo(own, mik) == verdict


# ---------------------------------------------------------------- overlay (real file, real ID3 tag)


def _tagged_file(tmp_path: Path, body: dict) -> Path:
    path = tmp_path / "aria.mp3"
    path.write_bytes(b"\xff\xfb\x90\x00" + b"\x00" * 64)
    tag = id3v2.load_or_new(path)
    tag.set_geob("BeatGrid", base64.b64encode(json.dumps(body).encode()), mime="application/json")
    id3v2.save(path, tag)
    return path


def test_overlay_serves_snapped_grid_and_names_grid_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _tagged_file(tmp_path, {"source": "mixedinkey", "tempo": 132.0007, "beats": _line(132.0007, 1.00764, 64)})
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: path)
    payload = {"beatgrid": _own_block(132.0, 0.99615), "tempo_changes": []}
    out = grid_phase_overlay.apply_grid_phase(payload, "sid", share=False, user_edit_stored=False, state_db_path=tmp_path / "state.db")
    # The stub file has no audio, so the kick cannot be measured: MIK's phase stands, and the reason says why.
    assert (out["grid_source"], out["grid_phase"]) == ("own", "mik") and out["beatgrid"]["grid_source"] == "own"
    assert "kick not measured" in out["grid_source_reason"]
    assert out["beatgrid"]["source"] == "own", "if the lane source changes, grid edits stop applying: broken"
    assert out["beatgrid"]["beats"][0]["t"] == pytest.approx(1.00764, abs=0.0005)


def test_overlay_replacing_a_grid_drops_its_tempo_markers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _tagged_file(tmp_path, {"source": "mixedinkey", "tempo": 139.413, "beats": _line(139.413, 2.13824, 64)})
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: path)
    payload = {"beatgrid": _own_block(137.69, 0.63297, confidence=0.0), "tempo_changes": [{"at_s": 30.0, "bpm": 139.0}],
               "performance_hints": {"dynamic_tempo": True}}
    out = grid_phase_overlay.apply_grid_phase(payload, "sid", share=False, user_edit_stored=False, state_db_path=tmp_path / "state.db")
    assert out["grid_source"] == "mik" and out["tempo_changes"] == [], "if a constant MIK grid keeps our tempo markers then broken"
    assert "performance_hints" not in out


def test_overlay_leaves_a_user_edited_grid_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda *_: pytest.fail("a stored edit must not read MIK"))
    block = _own_block(132.0, 0.99615)
    out = grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []}, "sid", share=False, user_edit_stored=True, state_db_path=tmp_path / "state.db"
    )
    assert out["grid_source"] == "own" and out["beatgrid"]["beats"] == block["beats"]


@pytest.mark.requirement("GRID-OCTAVE-01")
def test_overlay_names_a_disputed_grid_and_still_refines_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the overlay does not name a disputed own grid or skips its kick refinement [then] the deck hides the dispute, [else stop]."""
    path = _tagged_file(tmp_path, {"source": "mixedinkey", "tempo": 93.75, "beats": _line(93.75, 0.31, 64)})
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: path)
    block = _own_block(129.59, 0.3, confidence=0.0)
    out = grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []}, "sid", share=False, user_edit_stored=False, state_db_path=tmp_path / "state.db"
    )
    assert out["grid_source"] == "own_disputed" and out["beatgrid"]["grid_source"] == "own_disputed"
    assert out["grid_source_reason"].startswith("Mixed In Key says 93.75 BPM, our analysis 129.59 BPM; check the grid")
    assert "kick not measured" in out["grid_source_reason"], "if a disputed own grid skips the kick refinement then broken"
    assert out["beatgrid"]["bpm"] == 129.59 and out["beatgrid"]["source"] == "own"


# ---------------------------------------------------------------- GRID-OCTAVE-02: the dispute marker and the pick


@pytest.mark.requirement("GRID-OCTAVE-02")
@pytest.mark.parametrize(("own", "mik"), [(129.59, 93.75), (174.9, 87.5)], ids=["non-octave", "octave"])
def test_a_disagreement_is_disputed_with_both_tempos_until_picked(own: float, mik: float) -> None:
    """[if] a tempo disagreement is not marked with both tempos [then] the user cannot pick one, [else stop]."""
    block = _own_block(own, 0.3, n=128, confidence=0.0)
    choice = mik_grid.choose_grid(block, _mik(mik, 0.31), own_confidence=0.0, has_tempo_changes=False)
    assert choice.disputed, "if a tempo disagreement is not marked then broken"
    assert choice.alternatives == (("own", own), ("mik", mik)), "if the alternatives do not list ours then MIK's then broken"
    assert choice.block["bpm"] == own


@pytest.mark.requirement("GRID-OCTAVE-02")
@pytest.mark.parametrize(("own", "mik"), [(129.59, 93.75), (174.9, 87.5)], ids=["non-octave", "octave"])
def test_picking_mik_serves_its_grid_and_settles_the_dispute(own: float, mik: float) -> None:
    """[if] picking MIK does not serve its grid, settle the dispute and keep the alternatives [then] the pick is lost, [else stop]."""
    block = _own_block(own, 0.3, n=128, confidence=0.9)
    choice = mik_grid.choose_grid(block, _mik(mik, 0.31), own_confidence=0.9, has_tempo_changes=False, tempo_pick="mik")
    assert (choice.source, choice.replaced_by_mik, choice.disputed) == ("mik", True, False), choice.reason
    assert choice.block["bpm"] == pytest.approx(mik, abs=0.005) and "you chose" in choice.reason
    assert choice.alternatives, "if the alternatives vanish after a pick, the user cannot switch back: broken"


@pytest.mark.requirement("GRID-OCTAVE-02")
def test_picking_ours_keeps_our_grid_unflagged() -> None:
    """[if] picking ours does not keep our grid unflagged [then] the pick is ignored, [else stop]."""
    block = _own_block(129.59, 0.3, confidence=0.0)
    choice = mik_grid.choose_grid(block, _mik(93.75, 0.31), own_confidence=0.0, has_tempo_changes=False, tempo_pick="own")
    assert (choice.source, choice.disputed) == ("own", False) and choice.block == block


@pytest.mark.requirement("GRID-OCTAVE-02")
def test_agreeing_tempos_carry_no_dispute_and_ignore_a_pick() -> None:
    """[if] agreeing tempos carry a dispute or honour a pick [then] the hover card offers a meaningless choice, [else stop]."""
    block = _own_block(137.69, 0.63, confidence=0.0)
    choice = mik_grid.choose_grid(block, _mik(139.413, 2.13), own_confidence=0.0, has_tempo_changes=False, tempo_pick="own")
    assert choice.source == "mik" and not choice.disputed and choice.alternatives == ()


@pytest.mark.requirement("GRID-OCTAVE-02")
def test_overlay_stamps_the_dispute_for_the_deck(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the overlay does not stamp bpm_disputed and the alternatives for the deck [then] the BPM hover card cannot show the choice, [else stop]."""
    path = _tagged_file(tmp_path, {"source": "mixedinkey", "tempo": 93.75, "beats": _line(93.75, 0.31, 64)})
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda _sid, _share: path)

    def serve(pick: str | None) -> dict:
        payload = {"beatgrid": _own_block(129.59, 0.3, confidence=0.0), "tempo_changes": []}
        return grid_phase_overlay.apply_grid_phase(
            payload, "sid", share=False, user_edit_stored=False, state_db_path=tmp_path / "state.db", tempo_pick=pick
        )

    open_dispute = serve(None)
    assert open_dispute["bpm_disputed"] is True
    assert open_dispute["bpm_alternatives"] == [{"source": "own", "bpm": 129.59}, {"source": "mik", "bpm": 93.75}]
    picked = serve("mik")
    assert (picked["bpm_disputed"], picked["grid_source"], picked["beatgrid"]["bpm"]) == (False, "mik", 93.75)
