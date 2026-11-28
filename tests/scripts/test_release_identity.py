"""[if] app release identity is constructed [then] tag and URL agree, [else stop].

[if] a deployed build-info SHA is not exactly the released clean SHA [then] the probe fails closed, [else stop].
"""

import json
import plistlib
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from apps.engine_core.build_info import resolve_build_info
from scripts.release_identity import (
    DeployedIdentityError,
    release_asset_url,
    release_tag,
    verify_deployed_identity,
)

pytestmark = pytest.mark.requirement("OPS-15")
ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / "apps/desktop/src-tauri/tauri.conf.json"


def test_shipping_identity_uses_the_canonical_launch_version() -> None:
    version = json.loads(CONF.read_text(encoding="utf-8"))["version"]
    assert resolve_build_info({}, ROOT).app_version == version
    assert release_tag(version) == f"app-v{version}"
    result = subprocess.run(
        [sys.executable, "-m", "scripts.release_identity", "--config", str(CONF)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == release_tag(version)


@pytest.mark.parametrize("version", ["1.0.0-alpha.1", "1.0.0-beta.1", "1.0.0"])
def test_public_download_url_names_the_same_tag(version: str) -> None:
    assert release_asset_url("owner/assets", version, "OpenDJ.app.tar.gz") == (
        f"https://github.com/owner/assets/releases/download/{release_tag(version)}/OpenDJ.app.tar.gz"
    )


def test_asset_url_encodes_metadata_and_names() -> None:
    assert release_asset_url("owner/assets", "1.0.0+build.1", "Open DJ.tar.gz").endswith(
        "/app-v1.0.0%2Bbuild.1/Open%20DJ.tar.gz"
    )


@pytest.mark.parametrize("version", ["app-v1.0.0", "v1.0.0", " 1.0.0", "1.0.0 ", "1.0", "garbage"])
def test_prefixed_or_invalid_config_versions_fail_explicitly(version: str) -> None:
    with pytest.raises(ValueError):
        release_tag(version)


def test_macos_platform_versions_match_the_canonical_semver_core() -> None:
    """Apple numeric bundle metadata preserves the prerelease app/update identity."""
    config = json.loads(CONF.read_text(encoding="utf-8"))
    version = config["version"]
    core = version.partition("-")[0].partition("+")[0]
    plist = plistlib.loads((CONF.parent / "Info.plist").read_bytes())
    short_version = plist["CFBundleShortVersionString"]
    build_version = config["bundle"]["macOS"]["bundleVersion"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", short_version)
    assert re.fullmatch(r"\d+\.\d+\.\d+", build_version)
    assert short_version == build_version == core
    assert resolve_build_info({}, ROOT).app_version == version
    assert release_tag(version) == f"app-v{version}"


# ----- post-deploy identity probe (PLATFORM-16053)

RELEASE_SHA = "a" * 40
OTHER_SHA = "b" * 40


@pytest.mark.requirement("PLATFORM-16053")
def test_matching_clean_deployment_is_verified() -> None:
    assert verify_deployed_identity({"git_sha_full": RELEASE_SHA, "git_dirty": False}, RELEASE_SHA) == RELEASE_SHA


@pytest.mark.requirement("PLATFORM-16053")
def test_different_deployed_sha_fails_naming_both() -> None:
    with pytest.raises(DeployedIdentityError, match=f"{OTHER_SHA} != requested {RELEASE_SHA}"):
        verify_deployed_identity({"git_sha_full": OTHER_SHA, "git_dirty": False}, RELEASE_SHA)


@pytest.mark.requirement("PLATFORM-16053")
@pytest.mark.parametrize("build_info", [{}, {"git_sha_full": ""}, {"git_sha_full": None}, None, [], "x"])
def test_missing_build_identity_fails_closed(build_info: object) -> None:
    with pytest.raises(DeployedIdentityError, match=r"no build identity|omits build identity"):
        verify_deployed_identity(build_info, RELEASE_SHA)


@pytest.mark.requirement("PLATFORM-16053")
@pytest.mark.parametrize(
    "build_info", [{"git_sha_full": RELEASE_SHA, "git_dirty": True}, {"git_sha_full": RELEASE_SHA}]
)
def test_dirty_or_undeclared_dirty_build_is_not_exact(build_info: dict[str, object]) -> None:
    with pytest.raises(DeployedIdentityError, match="not an exact build"):
        verify_deployed_identity(build_info, RELEASE_SHA)


@pytest.mark.requirement("PLATFORM-16053")
@pytest.mark.parametrize("expected", ["abc1234", RELEASE_SHA.upper(), f" {RELEASE_SHA}", ""])
def test_requested_sha_must_be_a_full_sha(expected: str) -> None:
    with pytest.raises(DeployedIdentityError, match="full 40-hex"):
        verify_deployed_identity({"git_sha_full": RELEASE_SHA, "git_dirty": False}, expected)


class _BuildInfoHandler(BaseHTTPRequestHandler):
    bodies: ClassVar[dict[str, bytes]] = {
        "/match": json.dumps({"git_sha_full": RELEASE_SHA, "git_dirty": False}).encode(),
        "/mismatch": json.dumps({"git_sha_full": OTHER_SHA, "git_dirty": False}).encode(),
        "/empty": b"{}",
        "/html": b"<html>not json</html>",
    }

    def do_GET(self) -> None:
        body = self.bodies.get(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def build_info_origin() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _BuildInfoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _probe(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "scripts.release_identity", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.requirement("PLATFORM-16053")
def test_probe_cli_passes_when_the_deployed_sha_is_the_release(build_info_origin: str) -> None:
    result = _probe("--probe-url", f"{build_info_origin}/match", "--expect-sha", RELEASE_SHA)
    assert result.returncode == 0, result.stderr
    assert f"[OK] deployed build {RELEASE_SHA} matches the requested release" in result.stdout


@pytest.mark.requirement("PLATFORM-16053")
@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("/mismatch", f"deployed {OTHER_SHA} != requested {RELEASE_SHA}"),
        ("/empty", "omits build identity"),
        ("/html", "is not JSON"),
        ("/missing", "HTTP 404"),
    ],
)
def test_probe_cli_fails_closed(build_info_origin: str, path: str, reason: str) -> None:
    result = _probe("--probe-url", f"{build_info_origin}{path}", "--expect-sha", RELEASE_SHA)
    assert result.returncode == 1
    assert "[ERROR]" in result.stderr
    assert reason in result.stderr
    assert "[OK]" not in result.stdout


@pytest.mark.requirement("PLATFORM-16053")
def test_probe_cli_fails_closed_when_the_deployment_is_unreachable() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _BuildInfoHandler)
    port = server.server_address[1]
    server.server_close()
    result = _probe("--probe-url", f"http://127.0.0.1:{port}/match", "--expect-sha", RELEASE_SHA)
    assert result.returncode == 1
    assert "build identity unreachable" in result.stderr


@pytest.mark.requirement("PLATFORM-16053")
def test_probe_cli_requires_the_expected_sha(build_info_origin: str) -> None:
    result = _probe("--probe-url", f"{build_info_origin}/match")
    assert result.returncode == 2
    assert "--probe-url requires --expect-sha" in result.stderr
