"""[if] the paired phone reads for the Requests tab (issue #10448) break CROWDREQ-10761 [then] fail, [else stop].

Covers the listener allowlist entries the phone Requests tab reads and writes:
GET /remote/api/requests, GET/PUT /remote/api/requests/session and POST {id}:dismiss / :loaded.
"""

from __future__ import annotations

import httpx
import pytest

from tests.webui.test_remote_control_phone_requests import (  # noqa: F401
    REQUESTS,
    SESSION,
    Stack,
    _engine_add,
    _engine_open,
    _pair,
    stack,
)

pytestmark = pytest.mark.requirement("CROWDREQ-10761")


def test_paired_phone_reads_new_requests(stack: Stack) -> None:  # noqa: F811
    """[if] a paired phone asks /remote/api/requests [then] it gets the new list with names and votes, [else stop]."""
    _engine_open(stack)
    track = _engine_add(stack, stable_id="trk-1", requester_name="Sam", requester_key="k1")
    text = _engine_add(stack, text="something funky", requester_name="Kim", requester_key="k2")
    headers = _pair(stack)
    listed = httpx.get(stack.url(REQUESTS), headers=headers, timeout=10)
    assert listed.status_code == 200, listed.text
    rows = {row["id"]: row for row in listed.json()["requests"]}
    assert set(rows) == {track["id"], text["id"]}
    assert rows[track["id"]]["requester_name"] == "Sam"
    assert rows[text["id"]]["requester_name"] == "Kim"
    assert all("votes" in row for row in rows.values())
    assert all("requester_key" not in row for row in rows.values())


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", REQUESTS),
        ("GET", SESSION),
        ("PUT", SESSION),
        ("POST", f"{REQUESTS}/x:dismiss"),
        ("POST", f"{REQUESTS}/x:loaded"),
    ],
)
@pytest.mark.parametrize("authorization", [None, "Bearer nope"])
def test_unpaired_phone_is_401(stack: Stack, method: str, path: str, authorization: str | None) -> None:  # noqa: F811
    """[if] an unpaired phone (no token or an unknown one) calls a Requests route [then] 401, [else stop]."""
    headers = stack.host_headers()
    if authorization is not None:
        headers["authorization"] = authorization
    body = None if method == "GET" else {}
    response = httpx.request(method, stack.url(path), headers=headers, json=body, timeout=10)
    assert response.status_code == 401, response.text


def test_loaded_request_leaves_the_read_list(stack: Stack) -> None:  # noqa: F811
    """[if] a paired phone posts :loaded for a request [then] the next read no longer lists it, [else stop]."""
    _engine_open(stack)
    created = _engine_add(stack, stable_id="trk-2", requester_name="Ash", requester_key="k3")
    headers = _pair(stack)
    loaded = httpx.post(stack.url(f"{REQUESTS}/{created['id']}:loaded"), headers=headers, json={}, timeout=10)
    assert loaded.status_code == 200, loaded.text
    listed = httpx.get(stack.url(REQUESTS), headers=headers, timeout=10)
    assert listed.status_code == 200, listed.text
    assert all(row["id"] != created["id"] for row in listed.json()["requests"])
