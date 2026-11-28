"""Shared helpers for Polar entitlement source tests.

Used by sibling ``test_polar_source_*.py`` modules. Register with
``pytest_plugins`` in ``test_polar_source.py`` so fixtures and imports
stay on the public entry surface.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from apps.entitlements.polar import (
    POLAR_API_VERSION,
    PolarClient,
    PolarConfig,
    PolarEntitlementSource,
    standing_from_subscriptions,
)

FEATURE = "cloudsync.hosted_hub"
PRODUCT = "11111111-1111-4111-8111-111111111111"
OTHER_PRODUCT = "22222222-2222-4222-8222-222222222222"
NOW = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
SUBJECT = "zz-test-google-sub"

_FIXTURES = Path(__file__).resolve().parent / "fixtures"
CAPTURED = _FIXTURES / "polar-captured-2026-10-15"
#: Pinned so the real-provider evidence cannot drift byte by byte.
CAPTURED_SHA256 = "4f4a6f004455addf0bd75759abd38555de30e469595c8d413681c3d55e9ec557"

PORTAL_CAPTURED = _FIXTURES / "polar-captured-2026-10-16"
PORTAL_CAPTURED_SHA256 = "7ad5013b04986543e27775db004df1dfd76f2c9d4e7b13d9eebcac6d5689f391"

CONTRACT = PORTAL_CAPTURED / "polar-subscriptions-contract.json"
CONTRACT_SHA256 = "3ea1dee3c641877fef85ff17094c7f9c8b4a5ca5470627620030280c464ff114"


def _sub(status: str, *, product: str = PRODUCT, ended: datetime | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"sub-{status}",
        "status": status,
        "product_id": product,
        "ended_at": None if ended is None else ended.isoformat(),
        "current_period_end": (NOW + timedelta(days=20)).isoformat(),
        "canceled_at": None,
        **extra,
    }


def _standing(subs: list[dict[str, Any]], days: int = 90) -> Any:
    return standing_from_subscriptions(
        subs, feature_id=FEATURE, product_features={PRODUCT: FEATURE}, now=NOW, read_only_days=days
    )


class Clock:
    def __init__(self) -> None:
        self.now = NOW.timestamp()

    def __call__(self) -> float:
        return self.now


class Fetch:
    def __init__(self, answer: list[dict[str, Any]]) -> None:
        self.answer = answer
        self.calls = 0
        self.fail: Exception | None = None

    def __call__(self, subject: str) -> list[dict[str, Any]]:
        self.calls += 1
        if self.fail is not None:
            raise self.fail
        return self.answer


def _config(tmp_path: Path, **overrides: Any) -> PolarConfig:
    values: dict[str, Any] = {
        "access_token": "polar_oat_test",
        "server": "sandbox",
        "product_features": {PRODUCT: FEATURE},
        "read_only_days": 90,
        "success_url": "https://open-dj.com/thanks?checkout_id={CHECKOUT_ID}",
        "snapshot_path": tmp_path / "snap.sqlite",
    }
    values.update(overrides)
    return PolarConfig(**values)


def _source(tmp_path: Path, fetch: Fetch, clock: Clock) -> PolarEntitlementSource:
    return PolarEntitlementSource(_config(tmp_path), fetch=fetch, clock=clock)


def _portal_client(tmp_path: Path, status: int, body: bytes, seen: list[httpx.Request]) -> PolarClient:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, content=body, headers={"content-type": "application/json"})

    return PolarClient(_config(tmp_path, server="production"), transport=httpx.MockTransport(answer))


def _contract() -> dict[str, Any]:
    body = CONTRACT.read_bytes()
    assert hashlib.sha256(body).hexdigest() == CONTRACT_SHA256
    return json.loads(body)


def _paged_client(tmp_path: Path, pages: list[dict[str, Any]]) -> PolarClient:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages[int(request.url.params["page"]) - 1])

    return PolarClient(_config(tmp_path), transport=httpx.MockTransport(answer))


def _page(ids: list[str], total: int) -> dict[str, Any]:
    return {"items": [{"id": i} for i in ids], "pagination": {"total_count": total, "max_page": 2}}
