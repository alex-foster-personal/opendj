"""PERF16 round 11: contract_rev from a disk cache on an installed build.

``contract_rev`` hashes the engine's own ``app.openapi()``, and building that
schema is the largest single cost in ``create_app`` (0.6 s idle, 3.1 s under
load on silver, Wed 18 Nov 2026). An installed payload serves the same schema
on every start until its code or plugins change, so the rev is kept in
``state/contract-rev-cache.json`` under a key that changes with everything
the schema is built from:

- the payload's build identity (``git_sha_full``; a hot fix moves it),
- every mounted route: path, methods, endpoint module and name, response model,
- the size and mtime of every module file that defines a route endpoint
  (catches a file changed under an unchanged manifest, and plugin code),
- the WS schema version.

A developer checkout (``source="repo"``) or a dirty build never uses the
cache. A cache hit is checked once in the background after start
(:func:`verify_contract_rev_later`): a mismatch is logged as an ERROR, the
running rev is corrected, and the cache is rewritten.

-Claude
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute

from apps.engine_core.build_info import BUILD_IDENTITY_STATE_ATTR, BuildIdentity
from apps.engine_core.contract import WS_SCHEMA_VERSION, compute_contract_rev

CONTRACT_CACHE_NAME = Path("state") / "contract-rev-cache.json"
CONTRACT_VERIFY_DELAY_S = 90.0
_log = logging.getLogger(__name__)


def _endpoint_file(endpoint: Callable[..., Any]) -> str | None:
    try:
        return inspect.getsourcefile(endpoint)
    except TypeError:
        return None


def contract_cache_key(app: FastAPI) -> str | None:
    """The key, or None when this build must compute its rev every start."""
    identity: BuildIdentity | None = getattr(app.state, BUILD_IDENTITY_STATE_ATTR, None)
    info = identity.info if identity is not None else None
    if info is None or info.source != "payload" or info.git_dirty:
        return None
    routes: list[list[Any]] = []
    files: set[str] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        endpoint = route.endpoint
        model = route.response_model
        routes.append(
            [
                route.path,
                sorted(route.methods or ()),
                f"{getattr(endpoint, '__module__', '')}.{getattr(endpoint, '__qualname__', '')}",
                getattr(model, "__qualname__", repr(model)),
                route.include_in_schema,
            ]
        )
        source = _endpoint_file(endpoint)
        if source is not None:
            files.add(source)
    stats: list[list[Any]] = []
    for name in sorted(files):
        try:
            st = os.stat(name)
            stats.append([name, st.st_size, st.st_mtime_ns])
        except OSError:
            stats.append([name, None, None])
    blob = json.dumps(
        {"sha": info.git_sha_full, "ws": WS_SCHEMA_VERSION, "routes": sorted(routes), "files": stats},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _read_cache(path: Path) -> dict[str, str] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(value, dict) and isinstance(value.get("key"), str) and isinstance(value.get("rev"), str):
        return {"key": value["key"], "rev": value["rev"]}
    return None


def _write_cache(path: Path, key: str, rev: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"key": key, "rev": rev}), encoding="utf-8")
    os.replace(tmp, path)


def resolve_contract_rev(app: FastAPI, data_dir: Path) -> tuple[str, str, str | None]:
    """``(rev, how, key)``; ``how`` is ``cache`` or ``computed``."""
    key = contract_cache_key(app)
    path = Path(data_dir) / CONTRACT_CACHE_NAME
    if key is not None:
        cached = _read_cache(path)
        if cached is not None and cached["key"] == key:
            return cached["rev"], "cache", key
    rev = compute_contract_rev(app.openapi())
    if key is not None:
        _write_cache(path, key, rev)
    return rev, "computed", key


def verify_contract_rev(
    app: FastAPI, data_dir: Path, key: str, cached_rev: str, on_corrected: Callable[[str], None]
) -> bool:
    """Recompute the rev a cache hit served; True when it held."""
    true_rev = compute_contract_rev(app.openapi())
    if true_rev == cached_rev:
        return True
    _log.error(
        "contract_rev cache served %s but this engine's schema hashes to %s; corrected and rewritten",
        cached_rev,
        true_rev,
    )
    _write_cache(Path(data_dir) / CONTRACT_CACHE_NAME, key, true_rev)
    on_corrected(true_rev)
    return False


def verify_contract_rev_later(
    app: FastAPI,
    data_dir: Path,
    key: str,
    cached_rev: str,
    on_corrected: Callable[[str], None],
    delay_s: float = CONTRACT_VERIFY_DELAY_S,
) -> threading.Timer:
    """Run :func:`verify_contract_rev` once, ``delay_s`` after start, off the boot path."""
    timer = threading.Timer(delay_s, verify_contract_rev, args=(app, data_dir, key, cached_rev, on_corrected))
    timer.daemon = True
    timer.name = "contract-rev-verify"
    timer.start()
    return timer
