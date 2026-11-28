"""[if] an agent runs `opendj browser_deselect_playlist` [then] the browser returns to no playlist selected, [else stop].

Regression one-liners:
  - if `browser_deselect_playlist` takes arguments then it is not the plain way back to a blank browser
  - if it is not confirmed against mirror browser.playlist being null then a no-op passes as success
"""

from __future__ import annotations

import pytest

from apps.opendj_cli.catalog import NULL, VERBS
from apps.opendj_cli.verbs import InvocationError, parse_invocation

pytestmark = pytest.mark.requirement("PARITY-15179")


def test_deselect_builds_a_bare_bus_command() -> None:
    """[if] browser_deselect_playlist runs [then] the command carries no fields, [else stop]."""
    assert parse_invocation(["browser_deselect_playlist"]).command == {"type": "browser_deselect_playlist"}
    with pytest.raises(InvocationError):
        parse_invocation(["browser_deselect_playlist", "playlist_id=all"])


def test_deselect_is_confirmed_by_a_null_mirror_playlist() -> None:
    """[if] the verb's observation is not browser.playlist == null [then] the CLI cannot confirm it, [else stop]."""
    observes = VERBS["browser_deselect_playlist"].observes
    assert [(o.path, o.expect) for o in observes] == [(("browser", "playlist"), NULL)]
