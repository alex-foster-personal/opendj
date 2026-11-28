"""PLUG-6522..07 end to end: store API, install, restart, load, UI slots.

"Restart" is modeled exactly as the engine does it: a NEW app built over the
same data dir, which is when :func:`mount_plugins` loads enabled modules.

[if] a module is installed through the API and the engine restarts [then] it loads and its UI slot is served, [else stop].

Tests are split across sibling modules; this file re-exports shared helpers.
"""

from .test_plugin_store_api_support import (
    BASE,
    MANIFEST_FILENAME,
    RUNTIME_STATE_ATTR,
    StoreConfig,
    TestClient,
    _UI_STREAM_CAPPED,
    _boot,
    _install,
    _installed,
    _shown_build,
    _sideload,
    core,
    data_plugin,
    load_state,
    module_plugin,
    mount_plugins,
    plugins_dir,
    png_bytes,
    save_state,
    symlink_or_skip,
)

__all__ = [
    "BASE",
    "MANIFEST_FILENAME",
    "RUNTIME_STATE_ATTR",
    "StoreConfig",
    "TestClient",
    "_UI_STREAM_CAPPED",
    "_boot",
    "_install",
    "_installed",
    "_shown_build",
    "_sideload",
    "core",
    "data_plugin",
    "load_state",
    "module_plugin",
    "mount_plugins",
    "plugins_dir",
    "png_bytes",
    "save_state",
    "symlink_or_skip",
]
