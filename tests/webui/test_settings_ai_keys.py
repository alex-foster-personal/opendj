"""Settings AI proposals name keys the client can apply (Codex P2 4130868880, PR #3896).

POST /api/v1/settings/ai-apply returns a proposal whose ``key`` the settings
overlay hands to ``applySettingChange``, which accepts only the ids in
``ALLOWED_SETTING_KEYS`` (apps/webui/frontend/src/lib/settings/apply.ts), the
settings catalog's ids. The server once proposed ``midi_enabled`` (the ui-prefs
disk field) while the catalog id is ``rb.midi_enabled``, so an accepted MIDI
proposal could never apply.

No fakes: the server allowlist is imported, the client allowlist is read from
its source, and the validator is a pure function.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from apps.webui.server.routes import settings_ai

_REPO = Path(__file__).resolve().parents[2]
_FRONTEND = _REPO / "apps" / "webui" / "frontend" / "src" / "lib" / "settings"


def _client_keys() -> set[str]:
    src = (_FRONTEND / "apply.ts").read_text(encoding="utf-8")
    start = src.index("export const ALLOWED_SETTING_KEYS = [")
    block = src[start : src.index("] as const;", start)]
    keys = set(re.findall(r"^\t'([^']+)',?$", block, flags=re.MULTILINE))
    # Instrument check: a parse that finds nothing (or only a few keys) would
    # make every subset claim below vacuously true.
    assert {"theme", "rb.midi_enabled", "auto_sync.rekordbox"} <= keys, keys
    return keys


def _catalog_ids() -> set[str]:
    # The catalog composes rows declared in sibling modules (the MIDI row lives
    # in midi-enabled-setting.ts), so read catalog.ts plus every local module it
    # imports; reading catalog.ts alone misses those ids.
    catalog = (_FRONTEND / "catalog.ts").read_text(encoding="utf-8")
    siblings = re.findall(r"from '\./([\w-]+)';", catalog)
    assert "midi-enabled-setting" in siblings, siblings
    src = catalog + "".join((_FRONTEND / f"{name}.ts").read_text(encoding="utf-8") for name in siblings)
    ids = set(re.findall(r"\bid: '([^']+)'", src)) | set(re.findall(r"_todo\('([^']+)'", src))
    assert "rb.midi_enabled" in ids, "catalog parse found no MIDI setting"
    return ids


def test_every_server_proposal_key_is_one_the_client_applies() -> None:
    missing = set(settings_ai.ALLOWED_KEYS) - _client_keys()
    assert missing == set(), f"server proposes keys the client rejects: {sorted(missing)}"


def test_the_midi_proposal_key_is_the_catalog_id() -> None:
    assert "rb.midi_enabled" in _catalog_ids()
    assert "rb.midi_enabled" in settings_ai.ALLOWED_KEYS
    # Control: the disk field name is not a settings id, so it must not be proposed.
    assert "midi_enabled" not in _catalog_ids()
    assert "midi_enabled" not in settings_ai.ALLOWED_KEYS


@pytest.mark.parametrize(("raw", "expected"), [(True, True), ("off", False)])
def test_a_midi_proposal_validates_as_a_boolean(raw: object, expected: bool) -> None:
    assert settings_ai._validate_proposal("rb.midi_enabled", raw) is expected


def test_the_disk_field_name_is_refused() -> None:
    with pytest.raises(ValueError, match="disallowed"):
        settings_ai._validate_proposal("midi_enabled", True)


@pytest.mark.parametrize("raw", ["ask", "add", "move"])
def test_a_drop_mode_proposal_validates_as_its_enum(raw: str) -> None:
    """Pin 36e2e2a7ccff: the remembered playlist-drop choice is resettable."""
    assert "confirm.playlist_drop_mode" in _client_keys()
    assert settings_ai._validate_proposal("confirm.playlist_drop_mode", raw) == raw


def test_a_drop_mode_proposal_outside_the_enum_is_refused() -> None:
    with pytest.raises(ValueError, match="must be one of"):
        settings_ai._validate_proposal("confirm.playlist_drop_mode", "copy")
    with pytest.raises(ValueError, match="must be one of"):
        settings_ai._validate_proposal("confirm.playlist_drop_mode", True)


@pytest.mark.parametrize(
    ("key", "good", "bad"),
    [("analysis_bpm_range", "85-170", "60-120"), ("analysis_grid_mode", "fixed", "tempo_map")],
)
def test_the_analysis_settings_are_settable_as_their_enums(key: str, good: str, bad: str) -> None:
    """[if] the settings AI proposes an Analysis setting (#10256) [then] its presets validate, others are refused, and the catalog has the id, [else stop]."""
    assert key in _client_keys()
    assert key in _catalog_ids()
    assert settings_ai._validate_proposal(key, good) == good
    with pytest.raises(ValueError, match=key):
        settings_ai._validate_proposal(key, bad)
