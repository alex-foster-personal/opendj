"""Construct the shipping app tag and immutable updater asset identity, and verify a deployed build.

Supersedes: duplicated v-version tag and URL spelling in scripts/release.sh.

Acceptance:
- [if] the deployed git_sha_full equals the requested release SHA [then] the probe
  does not exit 0 -> broken.
- [if] the deployed git_sha_full differs from the requested release SHA [then] the
  probe exits 0 -> broken.
- [if] the deployment omits build identity (no git_sha_full, no git_dirty, or no
  JSON at all) [then] the probe exits 0 -> broken.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen

from scripts.release_semver import parse_semver, read_configured_version

PROBE_TIMEOUT_S: float = 10.0
_FULL_SHA = re.compile(r"[0-9a-f]{40}")


class DeployedIdentityError(ValueError):
    """The deployed build cannot be proven to be the requested release."""


def release_tag(version: str) -> str:
    """Use the independent app namespace with the configured SemVer intact."""
    parse_semver(version, source="shipping app version")
    if version != version.strip() or version.startswith(("v", "app-v")):
        raise ValueError("shipping app version must be an unprefixed SemVer")
    return f"app-v{version}"


def release_asset_url(repository: str, version: str, asset: str) -> str:
    """Name the same immutable tag used to upload the signed updater asset."""
    tag = quote(release_tag(version), safe="")
    return f"https://github.com/{repository}/releases/download/{tag}/{quote(asset, safe='')}"


# ----- post-deploy identity probe


def verify_deployed_identity(build_info: object, expected_sha: str) -> str:
    """Return the verified deployed full SHA, or raise DeployedIdentityError (fail closed)."""
    if not _FULL_SHA.fullmatch(expected_sha):
        raise DeployedIdentityError(f"requested release SHA must be a full 40-hex git SHA, got {expected_sha!r}")
    if not isinstance(build_info, dict):
        raise DeployedIdentityError("deployment returned no build identity")
    deployed_sha = build_info.get("git_sha_full")
    if not isinstance(deployed_sha, str) or not deployed_sha:
        raise DeployedIdentityError("deployment omits build identity (git_sha_full)")
    if deployed_sha != expected_sha:
        raise DeployedIdentityError(f"deployed {deployed_sha} != requested {expected_sha}")
    if build_info.get("git_dirty") is not False:
        raise DeployedIdentityError("deployed build is dirty or does not declare git_dirty; not an exact build")
    return deployed_sha


def fetch_build_info(url: str, timeout_s: float) -> object:
    """GET url and parse its JSON body; raise DeployedIdentityError on HTTP, network or JSON failure."""
    try:
        with urlopen(url, timeout=timeout_s) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise DeployedIdentityError(f"build identity request failed for {url}: HTTP {exc.code}") from exc
    except (URLError, OSError) as exc:
        raise DeployedIdentityError(f"build identity unreachable at {url}: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise DeployedIdentityError(f"build identity at {url} is not JSON: {exc}") from exc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--config")
    mode.add_argument("--probe-url", help="deployed GET /api/v1/build-info URL to verify")
    parser.add_argument("--expect-sha", help="full git SHA the deployment must report (with --probe-url)")
    args = parser.parse_args()
    if args.config is not None:
        print(release_tag(read_configured_version(args.config)))
        return
    if args.expect_sha is None:
        parser.error("--probe-url requires --expect-sha")
    try:
        sha = verify_deployed_identity(fetch_build_info(args.probe_url, PROBE_TIMEOUT_S), args.expect_sha)
    except DeployedIdentityError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(f"[OK] deployed build {sha} matches the requested release")


if __name__ == "__main__":
    main()
