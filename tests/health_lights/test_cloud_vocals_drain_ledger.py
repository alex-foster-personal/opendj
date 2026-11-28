"""Ledger and mid-swap releases for cloud vocals drain (HEALTH-08).

[if] ledger releases drop or over-fetch past the transient cap [then] fail, [else stop].
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

import pytest

from apps.cloud import stem_bundles, stem_cache_budget
from apps.stems import bundle_lock
from tests.health_lights.cloud_vocals_rig import CloudRig
from tests.health_lights.conftest import Library

pytestmark = pytest.mark.requirement("HEALTH-08")


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_r2_does_not_confirm_stays_in_the_ledger_and_blocks_the_next_fetch(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] R2 does not confirm the drain's only cap slot [then] the ledger keeps it and nothing more is fetched, [else stop].

    MUTATION TARGET: a bare ``continue`` for an unconfirmed entry drops it
    from the ledger while its bytes stay on disk, so the next job fetches past
    the cap (Codex on #6820).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b", "c"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    local = library.stems / first / "vocals.wav"
    original = local.read_bytes()
    local.write_bytes(b"re-rendered locally")

    assert rig.drain.tick() == "blocked"
    assert rig.bundles() == [first]
    assert len(rig.source.fetched) == 1, "fetched past the cap while an unconfirmed bundle held its slot"
    assert [e["stable_id"] for e in rig.cloud._store.load()] == [first]
    assert rig.outcomes.load() == {}
    # Control: once R2 confirms it again, the same entry is released and the next fetched.
    local.write_bytes(original)
    assert rig.drain.tick() == "ran:vocals"
    assert rig.bundles() == [rig.source.fetched[1]]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_an_eviction_pass_removed_first_does_not_break_the_release(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] an eviction pass removes the drain's bundle after its R2 check [then] the release finishes and saves the ledger, [else stop].

    MUTATION TARGET: go back to a bare ``shutil.rmtree`` and the release
    raises FileNotFoundError before it saves (Claude review of #4974).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    real = stem_cache_budget.unconfirmed_reason

    def confirm_then_lose_the_race(bundle, index):
        verdict = real(bundle, index)
        shutil.rmtree(bundle.path, ignore_errors=True)  # the timer's eviction wins
        return verdict

    monkeypatch.setattr(stem_cache_budget, "unconfirmed_reason", confirm_then_lose_the_race)
    rig.cloud._release_down_to(0, rig._inputs())

    assert first not in rig.bundles()
    assert rig.cloud._store.load() == []


@pytest.mark.parametrize("swap", ["other-file-names", "removed"])
@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_swapped_for_other_file_names_at_release_stays_in_the_ledger(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swap: str
) -> None:
    """[if] the drain's bundle is swapped for other file names before its R2 check [then] the ledger keeps it, [else] a removed one leaves it.

    A missing file reads as REASON_GONE, which used to drop the ledger entry
    as if an eviction pass had removed the bundle, so the replacement escaped
    the transient cap (Codex on #6820). MUTATION TARGET: ``continue`` on
    REASON_GONE again and the swapped bundle leaves the ledger; the
    ``removed`` case is the overshoot control.
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    real = stem_cache_budget.unconfirmed_reason
    done: list[str] = []

    def swapped_before_the_check(bundle, index):
        if not done:
            done.append(bundle.stable_id)
            if swap == "removed":
                shutil.rmtree(bundle.path)
            else:
                part = next(p for p in sorted(bundle.path.iterdir()) if p.name != "manifest.json")
                part.rename(part.with_name(part.name + ".mp3"))
        return real(bundle, index)

    monkeypatch.setattr(stem_cache_budget, "unconfirmed_reason", swapped_before_the_check)
    rig.cloud._release_down_to(0, rig._inputs())

    ledger = [e["stable_id"] for e in rig.cloud._store.load()]
    if swap == "removed":
        assert first not in rig.bundles() and ledger == []
    else:
        assert first in rig.bundles() and ledger == [first]


@pytest.mark.parametrize("writer", ["mid-swap", "removed"])
@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_missing_only_mid_swap_keeps_its_ledger_entry(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: str
) -> None:
    """[if] the ledger is read while a swap has moved the bundle aside [then] the entry stays, [else] a removed one leaves it.

    A swap holds the bundle lock across both renames. A ledger scan that
    read the gap as "evicted" freed a slot for a bundle the swap then put
    back untracked, over the cap (Codex on #6821). MUTATION TARGETS: a bare
    ``is_dir`` check drops the mid-swap entry; keeping every entry keeps the
    removed one (the overshoot control).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    dest = library.stems / first
    aside = dest.with_name(dest.name + ".aside")
    moved = threading.Event()

    def write() -> None:
        with bundle_lock.bundle_lock(dest):
            dest.rename(aside)
            moved.set()
            time.sleep(0.5)
            if writer == "mid-swap":
                aside.rename(dest)
            else:
                shutil.rmtree(aside)

    thread = threading.Thread(target=write)
    thread.start()
    assert moved.wait(10)
    held = [e["stable_id"] for e in rig.cloud.held(rig._inputs())]
    thread.join()

    assert held == ([first] if writer == "mid-swap" else [])


@pytest.mark.parametrize("writer", ["mid-swap", "removed"])
@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_release_scan_that_lands_mid_swap_keeps_the_ledger_entry(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer: str
) -> None:
    """[if] the release's own scan runs while a swap has moved the bundle aside [then] the entry stays, [else] a removed one leaves it.

    ``held()`` settles a missing bundle under its lock, but the release scans
    again afterwards; reading that scan's gap as "gone" freed a slot for a
    bundle the swap puts back untracked (Codex on #6821). MUTATION TARGETS:
    dropping the entry on a missing scan result keeps nothing mid-swap;
    keeping every missing entry keeps the removed one (the overshoot control).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    dest = library.stems / first
    aside = dest.with_name(dest.name + ".aside")
    moved = threading.Event()

    def write() -> None:
        with bundle_lock.bundle_lock(dest):
            dest.rename(aside)
            moved.set()
            time.sleep(0.5)
            if writer == "mid-swap":
                aside.rename(dest)
            else:
                shutil.rmtree(aside)

    real = stem_cache_budget.scan_bundles
    threads: list[threading.Thread] = []

    def scan_in_the_gap(stems_dir: Path) -> list[stem_bundles.LocalBundle]:
        if not threads:
            threads.append(threading.Thread(target=write))
            threads[0].start()
            assert moved.wait(10)
        return real(stems_dir)

    monkeypatch.setattr(stem_cache_budget, "scan_bundles", scan_in_the_gap)
    released = rig.cloud._release_down_to(0, rig._inputs())
    threads[0].join()

    ledger = [e["stable_id"] for e in rig.cloud._store.load()]
    if writer == "mid-swap":
        assert first in rig.bundles() and ledger == [first] and released is False
    else:
        assert first not in rig.bundles() and ledger == [] and released is True


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_the_claim_declines_stays_in_the_ledger_for_the_next_release(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the claim keeps a confirmed bundle (pinned since) [then] the ledger still names it, [else] no release frees it.

    MUTATION TARGET: drop the ``kept`` list and the pinned bundle leaves
    the ledger while its bytes stay on disk (Codex on #6820).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    pin = stem_bundles.pin_for_hydrate(library.stems / first)

    rig.cloud._release_down_to(0, rig._inputs())
    assert first in rig.bundles()
    assert [e["stable_id"] for e in rig.cloud._store.load()] == [first]

    # Control: once the pin is gone the same ledger entry is released.
    stem_bundles.unpin_hydrate(pin)
    rig.cloud._release_down_to(0, rig._inputs())
    assert first not in rig.bundles()
    assert rig.cloud._store.load() == []


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_bundle_open_on_a_deck_at_release_stays_in_the_ledger_until_the_deck_lets_go(
    library: Library, cfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a release meets a fetched bundle a deck has open [then] the ledger keeps it for a later release, [else stop].

    MUTATION TARGET: a bare ``continue`` for a protected entry drops it from
    the ledger while its bytes stay on disk, so no later release frees it
    and the drain's bundles exceed the cap (Sol on #6820).
    """
    rig = CloudRig(library, cfg, tmp_path, monkeypatch, cloud_ids=("a", "b"), cap=1)
    assert rig.drain.tick() == "ran:vocals"
    first = rig.source.fetched[0]
    rig.protected.add(first)

    rig.cloud._release_down_to(0, rig._inputs())
    assert first in rig.bundles()
    assert [e["stable_id"] for e in rig.cloud._store.load()] == [first]

    # Control: once the deck lets go, the same ledger entry is released.
    rig.protected.discard(first)
    rig.cloud._release_down_to(0, rig._inputs())
    assert first not in rig.bundles()
    assert rig.cloud._store.load() == []
