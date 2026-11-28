"""Tests for :class:`apps.shared.platform_paths.AssetResolver`.

Split out of ``test_platform_paths.py`` (pin ad59ac's per-row perf fix, not a
trim of that file's own content -- see ``ops/quality/README.md``'s 600-line
review threshold for why this lives in its own module rather than shrinking
any test or comment).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.shared import platform_paths as pp

# ----- AssetResolver: per-call containment memo (pin ad59ac) --------------
#
# A prior fix cached the containment verdict for 30s ACROSS REQUESTS and was
# reverted on review: a directory under SHARE_ROOT can become a symlink to
# outside it between two requests, and a cached "safe" verdict would then be
# served without rerunning the check. AssetResolver carries no time
# dimension and no module-level state -- a caller constructs one, threads it
# through the calls making up ONE bulk-hydration pass, and lets it go out of
# scope when that call returns. These tests pin both properties: real
# dedup within one resolver, and no leakage across two separate ones.


def test_asset_resolver_dedupes_repeat_lookup_within_one_instance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[if] the same candidate is resolved twice through one AssetResolver
    [then ⛔️] the real filesystem walk (Path.resolve) runs once."""
    target = tmp_path / "share" / "PIONEER" / "USB" / "ANLZ0000.DAT"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"dat")
    expected = target.resolve()  # captured BEFORE patching, so uncounted

    real_resolve = Path.resolve
    calls = {"n": 0}

    def counting_resolve(self: Path, strict: bool = False) -> Path:
        calls["n"] += 1
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", counting_resolve)
    mapped = pp.MappedPath(original="/PIONEER/USB/ANLZ0000.DAT", resolved=target, mapped=True, reason="native")
    resolver = pp.AssetResolver()

    first = resolver.resolve_asset_sibling(mapped, target)
    second = resolver.resolve_asset_sibling(mapped, target)

    assert first.resolved == second.resolved == expected
    assert calls["n"] == 1, (
        f"expected exactly one real Path.resolve() call across two identical "
        f"lookups on one AssetResolver, got {calls['n']}"
    )


def test_asset_resolver_is_keyed_per_candidate(tmp_path: Path) -> None:
    """[if] two different candidates go through one AssetResolver
    [then ⛔️] one path's resolution leaks into the other's result."""
    first_path = tmp_path / "share" / "PIONEER" / "USB" / "a.DAT"
    second_path = tmp_path / "share" / "PIONEER" / "USB" / "b.DAT"
    first_path.parent.mkdir(parents=True)
    first_path.write_bytes(b"a")
    second_path.write_bytes(b"b")
    mapped = pp.MappedPath(original="/PIONEER/USB/x.DAT", resolved=None, mapped=True, reason="native")
    resolver = pp.AssetResolver()

    first = resolver.resolve_asset_sibling(mapped, first_path)
    second = resolver.resolve_asset_sibling(mapped, second_path)

    assert first.resolved == first_path.resolve()
    assert second.resolved == second_path.resolve()
    assert first.resolved != second.resolved


def test_asset_resolver_does_not_survive_across_two_instances(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] a symlink swap happens BETWEEN two separate AssetResolver
    instances (i.e. two separate build_track_rows calls) [then ⛔️] the
    second must not reuse the first's verdict -- this is the exact property
    the reverted 30s TTL cache violated."""
    share_root = tmp_path / "share"
    target = share_root / "PIONEER" / "USB" / "ANLZ0000.DAT"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"dat")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ANLZ0000.DAT").write_bytes(b"outside")
    monkeypatch.setattr(pp, "SHARE_ROOT", share_root)
    mapped = pp.MappedPath(original="/PIONEER/USB/ANLZ0000.DAT", resolved=target, mapped=True, reason="share")

    first_resolver = pp.AssetResolver()
    first = first_resolver.resolve_asset_sibling(mapped, target)

    replaced_directory = target.parent
    replaced_directory.rename(tmp_path / "USB-before-replacement")
    replaced_directory.symlink_to(outside, target_is_directory=True)

    second_resolver = pp.AssetResolver()
    second = second_resolver.resolve_asset_sibling(mapped, target)

    assert first.resolved == target
    assert second.resolved is None
    assert second.reason == "unsafe:share-symlink"


def test_resolve_asset_path_without_a_resolver_is_uncached(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] no AssetResolver is passed [then ⛔️] every lookup re-walks the
    filesystem -- the default, unchanged for every call site but the
    listing hydration path."""
    target = tmp_path / "share" / "PIONEER" / "USB" / "ANLZ0000.DAT"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"dat")

    real_resolve = Path.resolve
    calls = {"n": 0}

    def counting_resolve(self: Path, strict: bool = False) -> Path:
        calls["n"] += 1
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", counting_resolve)
    mapped = pp.MappedPath(original="/PIONEER/USB/ANLZ0000.DAT", resolved=target, mapped=True, reason="native")

    pp.resolve_asset_sibling(mapped, target)
    pp.resolve_asset_sibling(mapped, target)

    assert calls["n"] == 2, f"expected a real Path.resolve() call on every lookup with no resolver, got {calls['n']}"


# ----- AssetResolver: per-instance default path-map memo (#16254) ---------


def _count_path_map_loads(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, int]:
    """Isolate the map source and count every ``pp.load_path_map`` call."""
    monkeypatch.delenv("MDT_PATH_MAP", raising=False)
    monkeypatch.setattr(pp, "DATA_DIR", tmp_path / "data-does-not-exist")
    real_load = pp.load_path_map
    calls = {"n": 0}

    def counting_load(data_dir: Path | None = None) -> pp.PathMap:
        calls["n"] += 1
        return real_load(data_dir)

    monkeypatch.setattr(pp, "load_path_map", counting_load)
    return calls


def test_asset_resolver_loads_default_path_map_once_per_instance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[if] one AssetResolver with no path_map resolves 60 distinct paths
    [then ⛔️] the default path map is loaded more than once."""
    calls = _count_path_map_loads(monkeypatch, tmp_path)
    resolver = pp.AssetResolver()

    for i in range(60):
        resolver.resolve_asset_path(str(tmp_path / "music" / f"track{i}.mp3"))

    assert calls["n"] == 1, f"expected one default path-map load for 60 distinct paths, got {calls['n']}"


def test_asset_resolver_default_path_map_is_not_shared_across_instances(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[if] a second AssetResolver reuses the first one's default map
    [then ⛔️] (the memo must not outlive one bulk pass)."""
    calls = _count_path_map_loads(monkeypatch, tmp_path)

    pp.AssetResolver().resolve_asset_path(str(tmp_path / "music" / "a.mp3"))
    pp.AssetResolver().resolve_asset_path(str(tmp_path / "music" / "b.mp3"))

    assert calls["n"] == 2, f"expected one default path-map load per resolver, got {calls['n']}"


def test_asset_resolver_explicit_path_map_skips_default_load(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] a constructor or per-call path_map is given
    [then ⛔️] the default path map is still loaded."""
    calls = _count_path_map_loads(monkeypatch, tmp_path)
    explicit = pp.PathMap(entries=())

    pp.AssetResolver(path_map=explicit).resolve_asset_path(str(tmp_path / "music" / "a.mp3"))
    pp.AssetResolver().resolve_asset_path(str(tmp_path / "music" / "b.mp3"), path_map=explicit)

    assert calls["n"] == 0, f"expected no default path-map load with an explicit map, got {calls['n']}"
