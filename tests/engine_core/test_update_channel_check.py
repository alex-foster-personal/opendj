"""Update channel check, feed, route, and fault tests."""

from __future__ import annotations

import json
import re

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.build_info import (
    BUILD_IDENTITY_STATE_ATTR,
    BuildIdentity,
    BuildInfoOut,
    resolve_build_info,
)
from apps.engine_core.update_channel import (
    FEED_URL_ENV,
    UPDATE_CHECK_PATH,
    UPDATE_ENDPOINT,
    UPDATE_FEED_URL,
    UpdateCheckError,
    add_update_check_route,
    compare_versions,
    parse_version,
    platform_key,
    resolve_update_check,
    update_endpoint,
)

from tests.engine_core.test_update_channel_support import (
    ELECTRON_ENDPOINT,
    KEY,
    REPO_ROOT,
    RUNNING_SHA_FULL,
    RUNNING_VERSION,
    TAURI_CONF,
    TAURI_ENDPOINT,
    _bump_patch_version,
    _client,
    _electron_feed,
    _feed_ok,
    _identity,
    _json_ok,
    _manifest,
    _repo_identity,
)


# ----- the endpoint cannot drift from the shell ---------------------------
@pytest.mark.requirement("ELECTRON-8807")
def test_endpoint_matches_the_shell_configuration() -> None:
    """[if] the Tauri updater endpoint is not the latest.json in this check's feed directory [then] fail, [else stop]."""
    conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    endpoints = conf["plugins"]["updater"]["endpoints"]
    assert endpoints[0] == TAURI_ENDPOINT, (
        "the Tauri updater must read the latest.json in the directory this check reads; "
        f"conf={endpoints[0]!r} module dir={UPDATE_FEED_URL!r}"
    )


@pytest.mark.requirement("ELECTRON-8807")
def test_the_feed_directory_matches_the_electron_shell() -> None:
    """[if] the shell and this check read different directories, or the check reads anything but latest-mac.yml [then] fail, [else stop]."""
    updater_ts = (REPO_ROOT / "apps/desktop/electron/src/updater.ts").read_text(encoding="utf-8")
    match = re.search(r"export const UPDATE_FEED_URL = '([^']+)';", updater_ts)
    assert match is not None, "updater.ts no longer declares UPDATE_FEED_URL"
    assert match.group(1) == UPDATE_FEED_URL, f"updater.ts={match.group(1)!r} module={UPDATE_FEED_URL!r}"
    assert f"{UPDATE_FEED_URL}/latest-mac.yml" == UPDATE_ENDPOINT


def test_the_feed_override_moves_the_whole_directory() -> None:
    assert update_endpoint({}) == UPDATE_ENDPOINT
    assert (
        update_endpoint({FEED_URL_ENV: "https://proof-feed.invalid/feed/"})
        == "https://proof-feed.invalid/feed/latest-mac.yml"
    )
    assert update_endpoint({FEED_URL_ENV: "  "}) == UPDATE_ENDPOINT


def test_the_check_reads_the_override_feed(monkeypatch) -> None:
    monkeypatch.setenv(FEED_URL_ENV, "https://proof-feed.invalid/feed")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text=yaml.safe_dump(_electron_feed("9.9.9")))

    with _client(handler) as client:
        result = resolve_update_check(_identity(), client=client, key=KEY)
    assert seen == ["https://proof-feed.invalid/feed/latest-mac.yml"]
    assert result.status == "update-available" and result.available_version == "9.9.9"
    assert result.endpoint == "https://proof-feed.invalid/feed/latest-mac.yml"


def test_a_malformed_override_is_a_named_fault(monkeypatch) -> None:
    monkeypatch.setenv(FEED_URL_ENV, "http://[::1")
    with httpx.Client() as client:
        result = resolve_update_check(_identity(), client=client, key=KEY)
    assert result.status == "endpoint-unreachable"
    assert "http://[::1" in (result.detail or "")


# ----- the electron-updater feed (latest-mac.yml) -------------------------
def test_an_electron_feed_is_read_from_a_yml_endpoint() -> None:
    notes = f"built from {RUNNING_SHA_FULL}"
    with _client(_feed_ok(_electron_feed("9.9.9", notes=notes))) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key=KEY)
    assert result.status == "update-available" and result.available_version == "9.9.9"
    assert result.notes == notes and result.published_at == "2026-09-01T00:00:00.000Z"
    assert result.detail is not None and "OpenDJ-9.9.9-arm64-mac.zip" in result.detail


def test_an_electron_feed_from_a_different_build_is_surfaced() -> None:
    body = _electron_feed(RUNNING_VERSION, notes="built from cafe1234")
    with _client(_feed_ok(body)) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key=KEY)
    assert result.status == "up-to-date" and result.same_version_different_build is True


def test_an_electron_feed_without_this_macs_zip_is_unsupported() -> None:
    body = _electron_feed("0.2.0", zip_suffix="-x64-mac.zip")
    with _client(_feed_ok(body)) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key=KEY)
    assert result.status == "platform-unsupported"
    assert "-arm64-mac.zip" in (result.detail or "") and "x64" in (result.detail or "")


def test_the_mac_feed_has_nothing_for_another_os() -> None:
    with _client(_feed_ok(_electron_feed("0.2.0"))) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key="windows-x86_64")
    assert result.status == "platform-unsupported"
    assert "windows-x86_64" in (result.detail or "")


def test_an_electron_feed_file_without_a_sha512_is_refused() -> None:
    body = _electron_feed("0.2.0")
    body["files"][0].pop("sha512")  # type: ignore[index]
    with _client(_feed_ok(body)) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key=KEY)
    assert result.status == "manifest-malformed"
    assert "sha512" in (result.detail or "")


def test_an_electron_feed_without_files_or_as_non_yaml_is_malformed() -> None:
    body = _electron_feed("0.2.0")
    body.pop("files")
    with _client(_feed_ok(body)) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key=KEY)
    assert result.status == "manifest-malformed"
    with _client(lambda r: httpx.Response(200, text="version: [unclosed")) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=ELECTRON_ENDPOINT, key=KEY)
    assert result.status == "manifest-malformed" and "not YAML" in (result.detail or "")


@pytest.mark.requirement("ELECTRON-8807")
def test_endpoint_uses_the_public_release_host() -> None:
    """[if] the default endpoint leaves the public host's latest-mac.yml [then] fail, [else stop].

    An unauthenticated updater cannot read assets from the private repo.
    """
    assert UPDATE_ENDPOINT == (
        "https://github.com/maintainer/issue-assets/releases/latest/download/latest-mac.yml"
    )


def test_the_shell_carries_a_public_key() -> None:
    conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    pubkey = conf["plugins"]["updater"]["pubkey"]
    assert isinstance(pubkey, str) and len(pubkey) > 40, (
        "without a pubkey the updater cannot verify a package and check() fails"
    )


def test_updater_artifacts_are_produced_by_the_bundler() -> None:
    # Without this the dmg builds but no .app.tar.gz exists to serve, so the
    # channel could only ever offer a package that was never created.
    conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    assert conf["bundle"]["createUpdaterArtifacts"] is True


# ----- semver -------------------------------------------------------------
def test_a_higher_channel_version_is_an_update() -> None:
    assert compare_versions("0.1.0", "0.2.0") == "update-available"


def test_an_equal_version_is_up_to_date() -> None:
    assert compare_versions("0.1.0", "0.1.0") == "up-to-date"


def test_a_build_newer_than_the_channel_says_so() -> None:
    assert compare_versions("0.9.0", "0.1.0") == "ahead-of-channel"


def test_a_leading_v_is_tolerated() -> None:
    assert compare_versions("0.1.0", "v0.2.0") == "update-available"


def test_an_unorderable_version_is_refused_rather_than_guessed() -> None:
    with pytest.raises(UpdateCheckError) as caught:
        parse_version("nightly", "the channel manifest's 'version'")
    assert caught.value.status == "manifest-malformed"
    assert "nightly" in caught.value.message


# ----- platform key -------------------------------------------------------
def test_the_platform_key_is_tauris_os_arch_shape() -> None:
    assert platform_key("Darwin", "arm64") == "darwin-aarch64"
    assert platform_key("Windows", "AMD64") == "windows-x86_64"


def test_an_unmappable_platform_is_refused() -> None:
    with pytest.raises(UpdateCheckError) as caught:
        platform_key("Plan9", "risc-v")
    assert caught.value.status == "platform-unsupported"


# ----- the happy path -----------------------------------------------------
def test_the_checkout_identity_orders_a_future_release_as_newer() -> None:
    """Compare real configured identity without a mocked update channel."""
    info = resolve_build_info({}, REPO_ROOT)
    assert info.app_version is not None
    future = _bump_patch_version(info.app_version)
    assert compare_versions(info.app_version, future) == "update-available"
    assert compare_versions(future, info.app_version) == "ahead-of-channel"


def test_the_same_release_is_up_to_date() -> None:
    notes = f"built from {RUNNING_SHA_FULL}"
    with _client(_json_ok(_manifest(RUNNING_VERSION, notes=notes))) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=TAURI_ENDPOINT, key=KEY)
    assert result.status == "up-to-date"
    assert result.same_version_different_build is False


def test_the_same_version_from_a_different_build_is_surfaced() -> None:
    # The case semver cannot see. The updater will not act; the human is told.
    with _client(_json_ok(_manifest(RUNNING_VERSION, notes="built from cafe1234"))) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=TAURI_ENDPOINT, key=KEY)
    assert result.status == "up-to-date"
    assert result.same_version_different_build is True


# ----- every fault is named, and none of them says up-to-date -------------
def test_an_unreachable_endpoint_is_a_named_fault() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with _client(refuse) as client:
        result = resolve_update_check(_identity(), client=client, key=KEY)
    assert result.status == "endpoint-unreachable"
    assert result.detail is not None and UPDATE_ENDPOINT in result.detail


def test_a_404_is_refused_not_reassuring() -> None:
    with _client(lambda r: httpx.Response(404, text="Not Found")) as client:
        result = resolve_update_check(_identity(), client=client, key=KEY)
    assert result.status == "endpoint-refused"
    assert "404" in (result.detail or "")
    assert "public release host" in (result.detail or "")


def test_a_non_json_body_is_malformed() -> None:
    with _client(lambda r: httpx.Response(200, text="<html>hi</html>")) as client:
        result = resolve_update_check(_identity(), client=client, key=KEY)
    assert result.status == "manifest-malformed"


def test_a_manifest_without_this_platform_is_unsupported() -> None:
    body = _manifest("0.2.0", key="windows-x86_64")
    with _client(_json_ok(body)) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=TAURI_ENDPOINT, key=KEY)
    assert result.status == "platform-unsupported"
    assert "windows-x86_64" in (result.detail or "")


def test_a_platform_entry_without_a_signature_is_refused() -> None:
    body = _manifest("0.2.0")
    body["platforms"][KEY].pop("signature")  # type: ignore[index]
    with _client(_json_ok(body)) as client:
        result = resolve_update_check(_identity(), client=client, endpoint=TAURI_ENDPOINT, key=KEY)
    assert result.status == "manifest-malformed"
    assert "signature" in (result.detail or "")


def test_a_build_that_cannot_name_its_version_is_not_compared() -> None:
    with _client(_json_ok(_manifest("0.2.0"))) as client:
        result = resolve_update_check(_identity(app_version=None), client=client, key=KEY)
    assert result.status == "identity-unavailable"


def test_an_unidentified_build_is_not_compared() -> None:
    unresolved = BuildIdentity(info=None, failure="no manifest at /nope")
    with _client(_json_ok(_manifest("0.2.0"))) as client:
        result = resolve_update_check(unresolved, client=client, key=KEY)
    assert result.status == "identity-unavailable"
    assert "no manifest" in (result.detail or "")


# ----- the route ----------------------------------------------------------
# route helpers


def _app(identity: BuildIdentity) -> FastAPI:
    app = FastAPI()
    setattr(app.state, BUILD_IDENTITY_STATE_ATTR, identity)
    add_update_check_route(app)
    return app


def _route_response(monkeypatch, handler, *, identity: BuildIdentity | None = None):
    """Drive the mounted route with a transport that opens no socket.

    The mock client is built BEFORE httpx.Client is patched: patching first
    and constructing inside the patch makes the helper call its own stub.
    """
    import apps.engine_core.update_channel as module

    mock_client = _client(handler)
    monkeypatch.setattr(module.httpx, "Client", lambda: mock_client)
    monkeypatch.setattr(module, "platform_key", lambda *a, **k: KEY)
    resolved = identity if identity is not None else _identity()
    with TestClient(_app(resolved)) as client:
        return client.get(UPDATE_CHECK_PATH)


def test_the_route_answers_200_when_the_channel_answered(monkeypatch) -> None:
    response = _route_response(monkeypatch, _feed_ok(_electron_feed(RUNNING_VERSION)))
    assert response.status_code == 200
    assert response.json()["status"] == "up-to-date"


def test_the_route_answers_502_on_a_payload_fault(monkeypatch) -> None:
    response = _route_response(monkeypatch, lambda r: httpx.Response(404, text="nope"))
    # A fault is an HTTP fault. 200-with-a-sad-field is how a broken channel
    # gets read as a working one.
    assert response.status_code == 502
    assert response.json()["status"] == "endpoint-refused"


def test_a_repo_checkout_returns_200_when_the_channel_faults(monkeypatch) -> None:
    response = _route_response(
        monkeypatch,
        lambda r: httpx.Response(404, text="nope"),
        identity=_repo_identity(),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "endpoint-refused"
    assert "error" not in body
