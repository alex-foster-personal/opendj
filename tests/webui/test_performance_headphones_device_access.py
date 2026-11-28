"""GET /api/v1/performance/headphones carries the device list and its reason (IOPIN-14).

Split from test_performance_headphones.py, whose app factory and page opener
it reuses, to keep that module under the file-size limit.
"""

from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from tests.webui.test_performance_headphones import _DEFAULT_HEADPHONES, _app, _open_page


@pytest.mark.requirement("IOPIN-14")
def test_get_returns_the_device_list_and_why_it_is_short() -> None:
    """[if] GET drops device_access or the outputs [then] an agent reads a short list as a machine with few devices, [else stop]."""

    async def run() -> None:
        headphones = dict(_DEFAULT_HEADPHONES)
        headphones["outputs"] = [{"id": "default", "label": "System default output"}]
        headphones["device_access"] = {
            "status": "permission_denied",
            "action": "retry",
            "message": "Audio device access is blocked, so only the system default output can be listed.",
            "detail": None,
            "output_pinning": True,
            "notices": [],
        }
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://test"
        ) as client:
            await _open_page(client, headphones=headphones)
            got = await client.get("/api/v1/performance/headphones")
        assert got.status_code == 200
        body = got.json()
        # CUEOUT-26 shell fields serialize as null for a browser listing.
        shell_fields = {"physical_id": None, "muted_by_jack": None, "transport": None}
        assert body["outputs"] == [{**output, **shell_fields} for output in headphones["outputs"]]
        assert body["device_access"] == headphones["device_access"]

    asyncio.run(run())


def test_routing_refusal_is_structured_and_defaults_to_null() -> None:
    async def run() -> None:
        refusal = {
            "bus": "cue",
            "device_id": "room",
            "message": "MAIN and CUE are the same output (Room); pick another CUE device.",
            "code": "invalid",
        }
        headphones = {**_DEFAULT_HEADPHONES, "routing_refusal": refusal}
        async with AsyncClient(
            transport=ASGITransport(app=_app()), base_url="http://test"
        ) as client:
            await _open_page(client, headphones=headphones)
            got = await client.get("/api/v1/performance/headphones")
        assert got.status_code == 200
        assert got.json()["routing_refusal"] == refusal

        app = _app()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # An older snapshot omits the field; the read model normalizes it.
            await _open_page(client, headphones=_DEFAULT_HEADPHONES)
            omitted = await client.get("/api/v1/performance/headphones")
            assert omitted.status_code == 200
            assert omitted.json()["routing_refusal"] is None
            await _open_page(client, headphones={**_DEFAULT_HEADPHONES, "routing_refusal": refusal})
            refused = await client.get("/api/v1/performance/headphones")
            assert refused.json()["routing_refusal"] == refusal
            await _open_page(client, headphones={**_DEFAULT_HEADPHONES, "routing_refusal": None})
            cleared = await client.get("/api/v1/performance/headphones")
        assert cleared.status_code == 200
        assert cleared.json()["routing_refusal"] is None

    asyncio.run(run())
