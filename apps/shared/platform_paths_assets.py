"""Share-root asset containment and per-call memo for :mod:`apps.shared.platform_paths`."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from apps.shared import fd_anchored_walk
from apps.shared.platform_paths_resolve import (
    MappedPath,
    PathMap,
    resolve_library_path,
)

import apps.shared.platform_paths as _pp


# ----- fd-anchored share-root containment (TOCTOU fix, packet 9h-T1) ------
#
# The prior guard called ``candidate.resolve(strict=False)`` and THEN
# checked ``is_relative_to(SHARE_ROOT)`` -- a directory inside SHARE_ROOT
# could be replaced by a symlink pointing outside it between those two
# filesystem-observing steps, or between the check and whatever opens the
# file for real (the actual TOCTOU; PR #1271's ``AssetResolver`` memo only
# narrowed that window to one request's lifetime). What replaces it, and
# exactly how far it narrows that window (it does NOT close it for every
# consumer -- see this PR's Residual Risk section), is documented in
# :mod:`apps.shared.fd_anchored_walk`'s own docstring (split there to keep
# this module under its own file-size ratchet -- Amendment 17: extraction,
# never a shrink).


def _share_root_forms() -> Iterator[Path]:
    """SHARE_ROOT as configured, then resolved, the second only when asked for.

    Resolving it up front cost one full ``Path.resolve()`` walk per asset path
    for a root the common case never used (LIBM-137).
    """
    yield _pp.SHARE_ROOT
    yield _pp.SHARE_ROOT.resolve()


def _contained_asset_path(mapped: MappedPath, candidate: Path) -> MappedPath:
    """Resolve an asset candidate and reject a share-root symlink escape."""
    if mapped.reason == "share" and fd_anchored_walk.FD_ANCHORED_WALK_SUPPORTED:
        # Try the lexical SHARE_ROOT first (what every first-call candidate
        # is composed from, so the common case pays for no extra
        # .resolve() walk); fall back to the resolved form only for a
        # derived-sibling candidate built from a prior fd-walk's canonical
        # result, which can differ lexically when SHARE_ROOT itself sits
        # behind a symlink.
        for root in _share_root_forms():
            try:
                resolved = fd_anchored_walk.resolve_under_root(candidate, root)
            except ValueError:
                continue
            except fd_anchored_walk.RootIdentityChanged as exc:
                fd_anchored_walk.log_root_identity_changed(exc)
                return MappedPath(mapped.original, None, False, "unsafe:root-identity-changed")
            except OSError:
                break
            return MappedPath(
                original=mapped.original,
                resolved=resolved,
                mapped=mapped.mapped,
                reason=mapped.reason,
            )
        return MappedPath(
            original=mapped.original,
            resolved=None,
            mapped=False,
            reason="unsafe:share-symlink",
        )

    try:
        resolved = candidate.resolve(strict=False)
    except OSError:
        return MappedPath(
            original=mapped.original,
            resolved=None,
            mapped=False,
            reason="unsafe:resolution-error",
        )
    if mapped.reason == "share":
        root = _pp.SHARE_ROOT.resolve()
        if not resolved.is_relative_to(root):
            return MappedPath(
                original=mapped.original,
                resolved=None,
                mapped=False,
                reason="unsafe:share-symlink",
            )
    return MappedPath(
        original=mapped.original,
        resolved=resolved,
        mapped=mapped.mapped,
        reason=mapped.reason,
    )


def resolve_asset_path(asset_path: str, *, path_map: PathMap | None = None) -> MappedPath:
    """Map one vendor asset path and enforce symlink-aware containment.

    An explicit ``path_map`` keeps callers bound to their selected data root
    instead of silently consulting the process-default configuration.
    """
    mapped = resolve_library_path(asset_path, path_map=path_map)
    if mapped.resolved is None:
        return mapped
    return _contained_asset_path(mapped, mapped.resolved)


def resolve_asset_sibling(mapped: MappedPath, candidate: Path) -> MappedPath:
    """Contain a derived sibling of an already-mapped vendor asset path."""
    return _contained_asset_path(mapped, candidate)


class AssetResolver:
    """Per-call memo for asset containment resolution (pin ad59ac).

    One row's preview strip, vocals lookup and artwork check frequently
    resolve the exact same ``AnalysisDataPath`` independently, and a page of
    rows repeats that across rows too -- ``candidate.resolve(strict=False)``
    walks and lstats every path component, so this was measured costing 50
    listing rows 507 ``resolve()`` calls / 4,251 lstats for what is really a
    handful of distinct paths (cProfile,
    ``apps/webui/server/rb_vendor_pkg/track_rows.py`` harness).

    A prior fix cached the containment verdict for 30s across REQUESTS (the
    ``FILE_EXISTS_TTL_S`` pattern in ``apps/adapters/rekordbox/config.py``)
    and was rejected on review: a directory inside ``SHARE_ROOT`` can be
    replaced by a symlink to outside it between two requests, and a cached
    "safe" verdict would then be served without rerunning the containment
    check. This class carries no time dimension and no module-level state at
    all -- a caller constructs one, threads it through the handful of calls
    that make up ONE bulk-hydration pass (e.g. one
    :func:`~apps.webui.server.rb_vendor_pkg.track_rows.build_track_rows`
    call), and lets it go out of scope when that call returns. Nothing it
    resolves can ever be read back by a later, separate request, because
    nothing outlives the object.

    Every call site that does not pass one still gets the always-uncached
    :func:`resolve_asset_path` / :func:`resolve_asset_sibling` behaviour
    unchanged -- this is additive, not a replacement.

    ``path_map`` pins one loaded map for the whole pass, so a bulk pass over
    many distinct paths loads the map once instead of once per path
    (PERF-RB-01).
    """

    def __init__(self, *, path_map: PathMap | None = None) -> None:
        self._path_map = path_map
        #: Lazily loaded default map for calls with no explicit one, so a bulk
        # pass loads the map once per resolver, not once per path (#16254).
        self._default_map: PathMap | None = None
        self._cache: dict[tuple[str, str, bool, str], MappedPath] = {}
        #: First-step memo: ``resolve_library_path`` per distinct vendor string
        # (pin ad59ac). Containment still runs through :meth:`_contained`; this
        # only dedupes the mapping pass repeated for every row on a page.
        self._library: dict[tuple[str, int | None], MappedPath] = {}

    def resolve_asset_path(self, asset_path: str, *, path_map: PathMap | None = None) -> MappedPath:
        """Memoised counterpart of the module-level :func:`resolve_asset_path`."""
        explicit = path_map if path_map is not None else self._path_map
        pm_id = id(explicit) if explicit is not None else None
        lib_key = (asset_path, pm_id)
        mapped = self._library.get(lib_key)
        if mapped is None:
            mapped = _pp.resolve_library_path(asset_path, path_map=self._pass_map(explicit))
            self._library[lib_key] = mapped
        if mapped.resolved is None:
            return mapped
        return self._contained(mapped, mapped.resolved)

    def _pass_map(self, path_map: PathMap | None) -> PathMap:
        """The explicit map when given, else the default loaded once per resolver."""
        if path_map is not None:
            return path_map
        if self._default_map is None:
            self._default_map = _pp.load_path_map()
        return self._default_map

    def resolve_asset_sibling(self, mapped: MappedPath, candidate: Path) -> MappedPath:
        """Memoised counterpart of the module-level :func:`resolve_asset_sibling`."""
        return self._contained(mapped, candidate)

    def _contained(self, mapped: MappedPath, candidate: Path) -> MappedPath:
        # Keyed on every field the result is derived from (pin ad59ac review,
        # P2): ``original`` and ``reason``/``mapped`` are echoed straight
        # through to the returned MappedPath by ``_contained_asset_path``, so
        # omitting ``original`` would let two callers with the same
        # (reason, mapped, candidate) but a different input path receive
        # back someone else's ``original``. On the actual hot path this pin
        # targets, every caller sharing a candidate also shares the same
        # ``analysis_data_path`` string as ``original``, so this changes
        # nothing about the achieved dedup.
        key = (mapped.original, mapped.reason, mapped.mapped, str(candidate))
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        result = _contained_asset_path(mapped, candidate)
        self._cache[key] = result
        return result
