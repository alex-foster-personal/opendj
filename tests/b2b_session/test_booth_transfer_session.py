"""Booth session lifecycle and owned or local resolution tests.

[if] booth wipe or owned or local resolution regresses [then] these assertions fail, [else stop].
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.requirement(f"B2BBOOTH-{n}") for n in range(40, 49)]

import hashlib
import time
from pathlib import Path

import pytest

from apps.b2b_session import booth_transfer as bt
from apps.b2b_session import peer_usb_cache as cache
from tests.b2b_session.booth_transfer_support import (
    EPOCH_A,
    EPOCH_B,
    LENDER_ID,
    Lender,
    SID,
    _audio,
    _booth_files,
    _end,
    _load,
    _transfers,
    _wait,
)


@pytest.mark.parametrize("how", ["end", "epoch", "close"])
def test_booth_files_are_deleted_after_the_set_and_nothing_else(
    tmp_path: Path, lender: tuple[Lender, str], how: str
) -> None:
    state, base = lender
    body = _audio(400_000)
    state.files[SID] = body
    control = cache.cache_root(tmp_path) / LENDER_ID / "kept-usb-track" / "audio"
    control.parent.mkdir(parents=True)
    control.write_bytes(b"borrowed usb audio")
    library_file = tmp_path / "library" / "own.mp3"
    library_file.parent.mkdir()
    library_file.write_bytes(b"mine")
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 1, body)])
    assert _wait(transfers, 1)["state"] == "ready"
    during = _booth_files(tmp_path)
    assert any(p.name == "audio" for p in during) and any(p.name == "track.json" for p in during)
    assert all(p.exists() for p in during)
    if how == "end":
        transfers.observe(EPOCH_A, "joiner", [_end(2)])
    elif how == "epoch":
        transfers.observe(EPOCH_B, "joiner", [])
    else:
        transfers.close("unpair")
    assert [p for p in during if p.exists()] == [], "every path listed during the set is gone"
    assert not bt.booth_root(tmp_path).exists()
    assert control.read_bytes() == b"borrowed usb audio", "the borrowed-USB cache is not the booth cache"
    assert library_file.read_bytes() == b"mine"
    assert transfers.status()["last_wipe"]["files_deleted"] == len(during)
    assert transfers.deck_resolution(1) is None


def test_a_transfer_in_flight_is_stopped_and_its_partial_deleted(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(3_000_000)
    state.files[SID] = body
    state.drip_s = 0.05
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 1, body)])
    deadline = time.monotonic() + 10
    while state.served < 200_000 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert any(p.name == "audio.part" for p in _booth_files(tmp_path))
    transfers.observe(EPOCH_A, "joiner", [_end(2)])
    assert _booth_files(tmp_path) == []


# ---------------------------------------------------------------- owned, local and lent


def test_a_track_this_laptop_owns_is_never_transferred(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(300_000)
    state.files[SID] = body
    transfers = _transfers(tmp_path, base, owned={hashlib.sha256(body).hexdigest(): "my-own-copy"})
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 4, body)])
    assert _wait(transfers, 4) == {"state": "owned", "stable_id": "my-own-copy", "reason": None}
    assert [r for r in state.requests if "/audio" in r] == []
    assert _booth_files(tmp_path) == []


def test_my_own_load_plays_locally_and_is_lent_to_the_partner(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(300_000)
    transfers = _transfers(tmp_path, base)
    assert not transfers.lends(SID)
    transfers.observe(EPOCH_A, "inviter", [_load(1, "inviter", 2, body)])
    assert transfers.deck_resolution(2) == {"state": "local", "stable_id": SID, "reason": None}
    assert transfers.lends(SID)
    assert not transfers.lends("someone-else")
    assert state.requests == []
    transfers.observe(EPOCH_A, "inviter", [_end(2)])
    assert not transfers.lends(SID), "the lend ends with the set"


def test_the_lender_applying_the_commit_late_is_retried_not_failed(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(200_000)
    state.files[SID] = body
    state.not_found_until = time.monotonic() + 0.4
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 1, body)])
    assert _wait(transfers, 1)["state"] == "ready"


def test_a_track_the_partner_never_lends_reads_not_found(
    tmp_path: Path, lender: tuple[Lender, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _state, base = lender
    monkeypatch.setattr(bt.CFG, "GRANT_RACE_S", 0.3)
    body = _audio(200_000)
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 1, body)])
    res = _wait(transfers, 1)
    assert res == {"state": "failed", "stable_id": None, "reason": "not found"}


def test_ops_out_of_order_are_refused(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    _state, base = lender
    transfers = _transfers(tmp_path, base)
    with pytest.raises(ValueError, match="in order"):
        transfers.observe(EPOCH_A, "joiner", [_end(2)])
