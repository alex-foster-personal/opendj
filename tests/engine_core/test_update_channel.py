"""Engine update-channel tests for `apps.engine_core.update_channel` (issue #10997, parent #1390).

Sibling modules hold the tests; this file is the public helper import surface only.
Do not re-import ``test_*`` names here or pytest will collect every case twice.

Split across ``test_update_channel_support.py``, ``test_update_channel_check.py``,
and ``test_update_channel_apply.py``.
"""

from __future__ import annotations

from tests.engine_core.test_update_channel_support import (  # noqa: F401
    ELECTRON_ENDPOINT,
    KEY,
    NEW_ENGINE_PORT,
    OLD_ENGINE_PORT,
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