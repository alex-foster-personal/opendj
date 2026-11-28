"""Shell-command routes mounted on the webui app.

Window capture, set-notes pad controls and the SoundCloud browser all ride
the same shell command bus. ``create_app`` calls :func:`install_shell_routes`
so ``apps.webui.server.app`` does not import each installer itself.
"""

from __future__ import annotations

from fastapi import FastAPI

from apps.webui.server.shell_capture import add_shell_capture_routes
from apps.webui.server.shell_commands import install_shell_command_broker
from apps.webui.server.shell_set_notes import add_shell_set_notes_routes
from apps.webui.server.shell_soundcloud_browser import add_shell_soundcloud_browser_routes


def install_shell_routes(app: FastAPI) -> None:
    """Install the shell command broker and the routes that ride it."""

    install_shell_command_broker(app)
    # Window capture (`opendj capture`) rides the same shell command bus.
    add_shell_capture_routes(app)
    # Set notes pad controls use the same shell poll and typed result contract.
    add_shell_set_notes_routes(app)
    # OJ's SoundCloud browser steps (SC-16798) ride it too.
    add_shell_soundcloud_browser_routes(app)
