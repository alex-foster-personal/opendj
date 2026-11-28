"""Booth receive, verify, and resume tests.

[if] fetch, verify or resume behaviour regresses [then] these assertions fail, [else stop].
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.requirement(f"B2BBOOTH-{n}") for n in range(40, 49)]

import hashlib
import threading
import time
from pathlib import Path

import pytest

from apps.b2b_session import booth_transfer as bt
from apps.b2b_session.peer_usb import PeerUsbError
from apps.b2b_session import peer_usb_cache as cache
from tests.b2b_session.booth_transfer_support import (
    EPOCH_A,
    LENDER_ID,
    Lender,
    SID,
    _audio,
    _load,
    _transfers,
    _wait,
)

# ---------------------------------------------------------------- verify before ready


def test_a_partner_track_is_fetched_verified_and_resolves_to_the_borrower_id(
    tmp_path: Path, lender: tuple[Lender, str]
) -> None:
    state, base = lender
    body = _audio(3_000_001)
    state.files[SID] = body
    transfers = _transfers(tmp_path, base, pacing=False)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 1, body)])
    res = _wait(transfers, 1)
    assert res == {"state": "ready", "stable_id": f"usb-peer-{LENDER_ID}-{SID}", "reason": None}
    audio = cache.cached_audio(cache.entry_dir(bt.booth_root(tmp_path), LENDER_ID, SID))
    assert audio is not None and audio.verified
    assert audio.path.read_bytes() == body
    ranged = [r for r in state.requests if "/audio" in r]
    assert len(ranged) == 16, "unpaced: one Range request per stream (paced: window sub-ranges, tested below)"
    track = transfers.status()["tracks"][0]
    assert track["streams"] == 16 and track["percent"] == 100


def test_bytes_that_do_not_match_the_sha256_never_read_ready(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(500_000)
    state.files[SID] = body
    state.corrupt = True
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 2, body)])
    res = _wait(transfers, 2)
    assert res["state"] == "failed" and res["reason"] == "failed: VUSB_HASH_MISMATCH" and res["stable_id"] is None
    entry = cache.entry_dir(bt.booth_root(tmp_path), LENDER_ID, SID)
    assert cache.cached_audio(entry) is None
    assert not (entry / "audio.part").exists(), "a mismatched partial is dropped, never resumed"


def test_receiving_shows_progress_before_ready(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(2_000_000)
    state.files[SID] = body
    state.drip_s = 0.02
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 3, body)])
    seen: set[str] = set()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        res = transfers.deck_resolution(3)
        assert res is not None
        seen.add(res["reason"] or res["state"])
        if res["state"] == "ready":
            break
        time.sleep(0.01)
    assert any(r.startswith("receiving ") and r.endswith("%") for r in seen), seen
    assert "ready" in seen


# ---------------------------------------------------------------- resume


def test_broken_streams_reopen_from_their_last_byte(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    state, base = lender
    body = _audio(1_600_000)
    state.files[SID] = body
    state.cut_after = 40_000  # each range is 100 KB: every stream breaks twice or more
    transfers = _transfers(tmp_path, base)
    transfers.observe(EPOCH_A, "joiner", [_load(1, "inviter", 1, body)])
    assert _wait(transfers, 1)["state"] == "ready"
    assert state.served == len(body), "no byte is fetched twice across reopens"
    assert len([r for r in state.requests if "/audio" in r]) > 16


def test_an_interrupted_download_resumes_with_only_the_missing_bytes(
    tmp_path: Path, lender: tuple[Lender, str]
) -> None:
    state, base = lender
    body = _audio(2_000_000)
    state.files[SID] = body
    root = bt.booth_root(tmp_path)
    cancel = threading.Event()
    # The lender holds every stream at 500,000 bytes until the cancel is in, so the first fetch never finishes (#15983).
    state.hold_after = 500_000

    def cancel_soon() -> None:
        while state.served < 500_000:
            time.sleep(0.005)
        cancel.set()
        state.release.set()

    threading.Thread(target=cancel_soon, daemon=True).start()
    sha = hashlib.sha256(body).hexdigest()
    peer = lambda: (f"{base}/api/v1/b2b/usb/export/tracks/{SID}/audio", {})  # noqa: E731
    with pytest.raises(PeerUsbError) as first:
        cache.ensure_ranged_audio(
            root,
            LENDER_ID,
            SID,
            peer=peer,
            sha256=sha,
            size_bytes=len(body),
            max_bytes=10**9,
            control=cache.FetchControl(streams=16, cancel=cancel),
        )
    assert first.value.code == "VUSB_PEER_UNREACHABLE" and "kept for resume" in first.value.message
    entry = cache.entry_dir(root, LENDER_ID, SID)
    assert (entry / "audio.part").exists() and (entry / cache.RANGES_NAME).exists()
    served_first = state.served
    assert 0 < served_first < len(body)
    state.hold_after = None
    audio = cache.ensure_ranged_audio(
        root,
        LENDER_ID,
        SID,
        peer=peer,
        sha256=sha,
        size_bytes=len(body),
        max_bytes=10**9,
        control=cache.FetchControl(streams=16),
    )
    assert audio.path.read_bytes() == body
    # Only the missing bytes, plus at most one in-flight chunk per stream.
    assert state.served - served_first <= len(body) - served_first + 16 * 65536
    assert not (entry / cache.RANGES_NAME).exists()


def test_a_sidecar_for_another_split_is_not_trusted(tmp_path: Path) -> None:
    part = tmp_path / "audio.part"
    part.write_bytes(b"\0" * 100)
    cache._save_ranges(part, 100, [cache._Range(0, 99, 100)], "audio/mpeg")
    ranges, media = cache._load_ranges(part, 100, 4)
    assert [r.done for r in ranges] == [0, 0, 0, 0] and media is None
    cache._save_ranges(part, 100, [cache._Range(s, e, e - s + 1) for s, e in cache.plan_ranges(100, 4)], "audio/mpeg")
    ranges, media = cache._load_ranges(part, 100, 4)
    assert [r.done for r in ranges] == [25, 25, 25, 25] and media == "audio/mpeg"
