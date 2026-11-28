"""PERF16 round 11: contract_rev from a disk cache on an installed build.

[if] an installed build starts twice unchanged [then] the second start serves the cached rev without building the schema, and a changed route or file makes it recompute, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from apps.engine_core import contract_cache
from apps.engine_core.build_info import BUILD_IDENTITY_STATE_ATTR, BuildIdentity, BuildInfoOut
from apps.engine_core.contract import compute_contract_rev

pytestmark = pytest.mark.requirement("PERF-16132")


def _info(source: str = "payload", dirty: bool = False, sha: str = "a" * 40) -> BuildInfoOut:
    fields: dict[str, Any] = {}
    for name, field in BuildInfoOut.model_fields.items():
        if field.is_required():
            fields[name] = None
    sample = {
        "source": source,
        "engine_version": "1",
        "git_sha": sha[:8],
        "git_sha_full": sha,
        "git_branch": "main",
        "git_dirty": dirty,
        "built_at_utc": "2026-11-18T00:00:00Z",
        "built_at_kind": "payload-build",
        "lane_label": "",
        "product_name": "Open DJ",
        "bundle_identifier": "x",
        "app_version": "1",
        "manifest_path": "/m.json",
    }
    fields.update({k: v for k, v in sample.items() if k in BuildInfoOut.model_fields})
    return BuildInfoOut.model_construct(**fields)


def _app(info: BuildInfoOut | None, extra_route: bool = False) -> tuple[FastAPI, list[int]]:
    app = FastAPI()

    @app.get("/a")
    def route_a() -> dict[str, int]:
        return {"a": 1}

    if extra_route:

        @app.get("/b")
        def route_b() -> dict[str, int]:
            return {"b": 2}

    setattr(
        app.state, BUILD_IDENTITY_STATE_ATTR, BuildIdentity(info=info, failure=None if info is not None else "none")
    )
    calls: list[int] = []
    real = app.openapi

    def counting() -> dict[str, Any]:
        calls.append(1)
        return real()

    app.openapi = counting  # type: ignore[method-assign]
    return app, calls


def test_second_start_of_an_installed_build_uses_the_cache(tmp_path: Path) -> None:
    """[if] the same installed build starts twice [then] the second start builds no schema and serves the same rev, [else stop]."""
    first, first_calls = _app(_info())
    rev1, how1, _ = contract_cache.resolve_contract_rev(first, tmp_path)
    second, second_calls = _app(_info())
    rev2, how2, _ = contract_cache.resolve_contract_rev(second, tmp_path)
    assert (how1, how2) == ("computed", "cache")
    assert rev1 == rev2 == compute_contract_rev(FastAPI.openapi(second))
    assert len(first_calls) == 1 and len(second_calls) == 0


def test_a_changed_route_or_build_recomputes(tmp_path: Path) -> None:
    """[if] a route is added or the build sha moves [then] the key changes and the rev is computed, [else stop]."""
    contract_cache.resolve_contract_rev(_app(_info())[0], tmp_path)
    assert contract_cache.resolve_contract_rev(_app(_info(), extra_route=True)[0], tmp_path)[1] == "computed"
    assert (
        contract_cache.resolve_contract_rev(_app(_info(sha="b" * 40), extra_route=True)[0], tmp_path)[1] == "computed"
    )


def test_a_checkout_or_dirty_build_never_uses_the_cache(tmp_path: Path) -> None:
    """[if] the engine runs from a checkout or a dirty build [then] there is no key and nothing is written, [else stop]."""
    for info in (_info(source="repo"), _info(dirty=True), None):
        app, calls = _app(info)
        assert contract_cache.contract_cache_key(app) is None
        assert contract_cache.resolve_contract_rev(app, tmp_path)[1] == "computed"
    assert not (tmp_path / contract_cache.CONTRACT_CACHE_NAME).exists()


def test_verify_corrects_a_wrong_cached_rev(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """[if] the cache served a rev the schema does not hash to [then] verify logs an ERROR, corrects the running rev and rewrites the cache, [else stop]."""
    app, _ = _app(_info())
    key = contract_cache.contract_cache_key(app)
    assert key is not None
    corrected: list[str] = []
    assert contract_cache.verify_contract_rev(app, tmp_path, key, "000000000000", corrected.append) is False
    true_rev = compute_contract_rev(FastAPI.openapi(app))
    assert corrected == [true_rev]
    assert json.loads((tmp_path / contract_cache.CONTRACT_CACHE_NAME).read_text())["rev"] == true_rev
    assert any(r.levelname == "ERROR" for r in caplog.records)
    assert contract_cache.verify_contract_rev(app, tmp_path, key, true_rev, corrected.append) is True
