"""ui-prefs extensions + settings AI routes (settings panel v1)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend


@pytest.fixture
def prefs_client(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    state_path = data_dir / "state" / "state.db"
    state_db.open_rw(state_path).close()
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        state_db_path=str(state_path),
    )
    assert isinstance(app.state.backend, SqliteBackend), (
        "ui-prefs requests must exercise the production SQLite backend composition"
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        yield client


def test_ui_prefs_defaults_include_sync_and_hide_todo(prefs_client: TestClient) -> None:
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 200
    body = r.json()
    assert body["theme"] == "dark"
    assert body["hide_todo_settings"] is False
    assert body["auto_sync"] == {
        "rekordbox": False,
        "djay": False,
        "open_dj": False,
    }
    assert body["technically_working_animate"] is True
    assert body["show_agent_pins"] is True


def test_ui_prefs_show_agent_pins_round_trips(prefs_client: TestClient, tmp_path: Path) -> None:
    r = prefs_client.put("/api/v1/ui-prefs", json={"show_agent_pins": False})
    assert r.status_code == 200
    assert r.json()["show_agent_pins"] is False
    assert (
        json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())["show_agent_pins"]
        is False
    )
    assert prefs_client.get("/api/v1/ui-prefs").json()["show_agent_pins"] is False


def test_ui_prefs_put_persists_technically_working_animate(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    r = prefs_client.put(
        "/api/v1/ui-prefs",
        json={"technically_working_animate": False},
    )
    assert r.status_code == 200
    assert r.json()["technically_working_animate"] is False

    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["technically_working_animate"] is False

    # Round-trips on a fresh GET too, not just the PUT response echo.
    r2 = prefs_client.get("/api/v1/ui-prefs")
    assert r2.json()["technically_working_animate"] is False


def test_ui_prefs_rejects_non_boolean_animate(prefs_client: TestClient, tmp_path: Path) -> None:
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(
        json.dumps({"technically_working_animate": "yes"})
    )
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"


@pytest.mark.requirement("DECKUX-02")
def test_ui_prefs_jog_radial_waveform_defaults_false(prefs_client: TestClient) -> None:
    """[if] ui-prefs are fetched with no stored value [then] jog_radial_waveform is false, [else stop]."""
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 200
    assert r.json()["jog_radial_waveform"] is False


@pytest.mark.requirement("DECKUX-02")
def test_ui_prefs_put_persists_jog_radial_waveform(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] ui-prefs puts jog_radial_waveform [then] GET and disk persist the value, [else stop]."""
    r = prefs_client.put("/api/v1/ui-prefs", json={"jog_radial_waveform": True})
    assert r.status_code == 200
    assert r.json()["jog_radial_waveform"] is True

    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["jog_radial_waveform"] is True

    r2 = prefs_client.get("/api/v1/ui-prefs")
    assert r2.json()["jog_radial_waveform"] is True


@pytest.mark.requirement("DECKUX-02")
def test_ui_prefs_rejects_non_boolean_jog_radial_waveform(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] jog_radial_waveform is not a boolean [then] GET returns 422 UI_PREFS_INVALID, [else stop]."""
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(
        json.dumps({"jog_radial_waveform": "yes"})
    )
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"


@pytest.mark.requirement("DECKUX-5917b")
def test_ui_prefs_deck_hover_link_defaults_on_and_persists_off(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] deck_hover_link is unset then PUT false [then] GET reads true then false, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_hover_link"] is True

    r = prefs_client.put("/api/v1/ui-prefs", json={"deck_hover_link": False})
    assert r.status_code == 200
    assert r.json()["deck_hover_link"] is False
    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["deck_hover_link"] is False
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_hover_link"] is False


@pytest.mark.requirement("DECKUX-5917b")
def test_ui_prefs_rejects_non_boolean_deck_hover_link(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] deck_hover_link on disk is not a boolean [then] GET returns 422, [else stop]."""
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(
        json.dumps({"deck_hover_link": "off"})
    )
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"


@pytest.mark.requirement("LIBUX-11716")
def test_ui_prefs_compact_decks_defaults_off_and_persists_on(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] compact_decks is unset then PUT true [then] GET reads false then true, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["compact_decks"] is False

    r = prefs_client.put("/api/v1/ui-prefs", json={"compact_decks": True})
    assert r.status_code == 200
    assert r.json()["compact_decks"] is True
    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["compact_decks"] is True
    assert prefs_client.get("/api/v1/ui-prefs").json()["compact_decks"] is True


@pytest.mark.requirement("LIBUX-11716")
def test_ui_prefs_rejects_non_boolean_compact_decks(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] compact_decks on disk is not a boolean [then] GET returns 422, [else stop]."""
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(
        json.dumps({"compact_decks": "on"})
    )
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"


@pytest.mark.requirement("DECKUX-8360")
def test_ui_prefs_deck_right_mirror_round_trips_through_disk(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] PUT deck_right_mirror false [then] the next GET reads false, not the default, [else stop]."""
    r = prefs_client.put("/api/v1/ui-prefs", json={"deck_right_mirror": False})
    assert r.status_code == 200
    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["deck_right_mirror"] is False
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_right_mirror"] is False


@pytest.mark.requirement("DECKUX-15615")
def test_ui_prefs_deck_right_mirror_defaults_on(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] no prefs file stores deck_right_mirror [then] GET reads true, the mirrored house look, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_right_mirror"] is True
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(json.dumps({"theme": "dark"}))
    assert prefs_client.get("/api/v1/ui-prefs").json()["deck_right_mirror"] is True


@pytest.mark.requirement("DECKUX-8360")
def test_ui_prefs_rejects_non_boolean_deck_right_mirror(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] deck_right_mirror on disk is not a boolean [then] GET returns 422, [else stop]."""
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(json.dumps({"deck_right_mirror": "on"}))
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"


def test_ui_prefs_put_merges_sync_destinations(prefs_client: TestClient, tmp_path: Path) -> None:
    r = prefs_client.put(
        "/api/v1/ui-prefs",
        json={
            "hide_todo_settings": True,
            "auto_sync": {"rekordbox": True, "djay": False, "open_dj": True},
            "theme": "light",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["hide_todo_settings"] is True
    assert body["auto_sync"]["rekordbox"] is True
    assert body["auto_sync"]["open_dj"] is True
    assert body["theme"] == "light"

    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["auto_sync"]["rekordbox"] is True


@pytest.mark.requirement("CTRL-16281")
def test_midi_ignored_ports_round_trip_and_clear(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] MIDI ignored ports are PUT [then] GET and disk retain them, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_ignored_ports"] == []
    r = prefs_client.put(
        "/api/v1/ui-prefs",
        json={"midi_ignored_ports": ["X", "X", " Y "]},
    )
    assert r.status_code == 200
    assert r.json()["midi_ignored_ports"] == ["X", " Y "]
    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["midi_ignored_ports"] == ["X", " Y "]
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_ignored_ports"] == ["X", " Y "]
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_ignored_ports": []}).status_code == 200
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_ignored_ports"] == []


@pytest.mark.requirement("CTRL-16281")
def test_midi_ignored_ports_updates_are_independent(prefs_client: TestClient) -> None:
    """[if] either MIDI port list is updated [then] the other list is preserved, [else stop]."""
    assert prefs_client.put(
        "/api/v1/ui-prefs",
        json={"midi_setup_dismissed_ports": ["setup"], "midi_ignored_ports": ["ignored"]},
    ).status_code == 200
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_ignored_ports": ["new"]}).status_code == 200
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["midi_ignored_ports"] == ["new"]
    assert body["midi_setup_dismissed_ports"] == ["setup"]
    assert prefs_client.put(
        "/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": ["updated"]}
    ).status_code == 200
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["midi_ignored_ports"] == ["new"]
    assert body["midi_setup_dismissed_ports"] == ["updated"]


@pytest.mark.requirement("CTRL-16281")
@pytest.mark.parametrize(
    "bad",
    ["X", {}, 1, None, [1], ["ok", None], ["ok", True], [""], [" "]],
)
def test_midi_ignored_ports_reject_invalid_values(
    prefs_client: TestClient, bad: object
) -> None:
    """[if] an ignored-port value is invalid [then] PUT returns 422, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_ignored_ports": ["saved"]}).status_code == 200
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_ignored_ports": bad})
    assert r.status_code == 422
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_ignored_ports"] == ["saved"]


@pytest.mark.requirement("CTRL-16893")
def test_midi_deck_offsets_round_trip_and_clear(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] MIDI deck offsets are PUT [then] GET and disk retain them and {} clears, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_deck_offsets"] == {}
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_deck_offsets": {"DDJ-FLX4": 2, "DDJ-400": 0}})
    assert r.status_code == 200
    assert r.json()["midi_deck_offsets"] == {"DDJ-FLX4": 2, "DDJ-400": 0}
    disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text())
    assert disk["midi_deck_offsets"] == {"DDJ-FLX4": 2, "DDJ-400": 0}
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_deck_offsets"] == {"DDJ-FLX4": 2, "DDJ-400": 0}
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_deck_offsets": {}}).status_code == 200
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_deck_offsets"] == {}


@pytest.mark.requirement("CTRL-16893")
def test_midi_deck_offsets_updates_are_independent(prefs_client: TestClient) -> None:
    """[if] deck offsets or ignored ports are updated [then] the other is preserved, [else stop]."""
    assert prefs_client.put(
        "/api/v1/ui-prefs",
        json={"midi_ignored_ports": ["ignored"], "midi_deck_offsets": {"DDJ-FLX4": 2}},
    ).status_code == 200
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_ignored_ports": ["new"]}).status_code == 200
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_deck_offsets"] == {"DDJ-FLX4": 2}
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_deck_offsets": {"DDJ-400": 2}}).status_code == 200
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["midi_deck_offsets"] == {"DDJ-400": 2}
    assert body["midi_ignored_ports"] == ["new"]


@pytest.mark.requirement("CTRL-16893")
@pytest.mark.parametrize(
    "bad",
    [[], "X", None, {"X": 1}, {"X": 4}, {"X": True}, {"X": "2"}, {"X": None}, {"": 2}, {" ": 2}],
)
def test_midi_deck_offsets_reject_invalid_values(prefs_client: TestClient, bad: object) -> None:
    """[if] a deck-offset value is invalid [then] PUT returns 422 and the saved value stays, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={"midi_deck_offsets": {"saved": 2}}).status_code == 200
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_deck_offsets": bad})
    assert r.status_code == 422
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_deck_offsets"] == {"saved": 2}


@pytest.mark.requirement("CTRL-16281")
def test_midi_ignored_ports_reject_malformed_disk_value(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] stored ignored ports are malformed [then] GET returns UI_PREFS_INVALID, [else stop]."""
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text(
        json.dumps({"midi_ignored_ports": {"port": "X"}})
    )
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "UI_PREFS_INVALID"


def test_settings_dump_still_intact(prefs_client: TestClient) -> None:
    r = prefs_client.get("/api/v1/settings")
    assert r.status_code == 200
    assert any(g["group"] == "Network" for g in r.json()["groups"])


def test_ai_search_fails_loud_without_key(
    prefs_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    r = prefs_client.post(
        "/api/v1/settings/ai-search",
        json={"query": "dark mode", "catalog_ids": ["theme"]},
    )
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "XAI_API_KEY_MISSING"


def _fake_xai_response(payload: dict[str, Any]) -> Any:
    content = json.dumps(payload)

    class _Resp(io.BytesIO):
        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _urlopen(req: object, timeout: float = 0) -> _Resp:
        envelope = {
            "model": "mock-grok",
            "choices": [{"message": {"content": content}}],
        }
        return _Resp(json.dumps(envelope).encode("utf-8"))

    return _urlopen


def test_ai_search_filters_to_catalog(
    prefs_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XAI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(
        "apps.webui.server.settings_xai.urllib.request.urlopen",
        _fake_xai_response({"ids": ["theme", "theme", "nope", "beat_sync_max"]}),
    )
    r = prefs_client.post(
        "/api/v1/settings/ai-search",
        json={
            "query": "make it dark",
            "catalog_ids": ["theme", "beat_sync_max", "hide_broken_links"],
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ids"] == ["theme", "beat_sync_max"]
    assert body["model"] == "mock-grok"


def test_ai_apply_allowlist_and_refuse(
    prefs_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XAI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(
        "apps.webui.server.settings_xai.urllib.request.urlopen",
        _fake_xai_response(
            {
                "key": "theme",
                "value": "dark",
                "rationale": "user asked for dark mode",
            }
        ),
    )
    r = prefs_client.post(
        "/api/v1/settings/ai-apply",
        json={"instruction": "turn on dark mode"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["proposal"]["key"] == "theme"
    assert body["proposal"]["value"] == "dark"

    monkeypatch.setattr(
        "apps.webui.server.settings_xai.urllib.request.urlopen",
        _fake_xai_response({"key": "rb.vinyl_mode", "value": True, "rationale": "nope"}),
    )
    r2 = prefs_client.post(
        "/api/v1/settings/ai-apply",
        json={"instruction": "enable vinyl mode"},
    )
    assert r2.status_code == 200
    assert r2.json()["ok"] is False
    assert "disallowed" in (r2.json()["error"] or "")


# ----- eval set (JSONL-driven) ---------------------------------------------

_EVAL_PATH = Path(__file__).with_name("settings_ai_apply_evals.jsonl")


def _load_evals() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw_line in _EVAL_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        rows.append(json.loads(line))
    return rows


@pytest.mark.parametrize("case", _load_evals(), ids=lambda c: c["id"])
def test_ai_apply_eval_cases(
    prefs_client: TestClient, monkeypatch: pytest.MonkeyPatch, case: dict[str, Any]
) -> None:
    monkeypatch.setenv("XAI_API_KEY", "test-key-not-real")
    monkeypatch.setattr(
        "apps.webui.server.settings_xai.urllib.request.urlopen",
        _fake_xai_response(case["model_json"]),
    )
    r = prefs_client.post(
        "/api/v1/settings/ai-apply",
        json={"instruction": case["instruction"]},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is case["expect_ok"]
    if case["expect_ok"]:
        assert body["proposal"]["key"] == case["expect_key"]
        assert body["proposal"]["value"] == case["expect_value"]
    else:
        assert body["proposal"] is None


def test_ai_apply_live_optional(prefs_client: TestClient) -> None:
    """Optional live call - skipped unless RUN_LIVE_XAI=1 and key present."""
    import os

    if os.environ.get("RUN_LIVE_XAI") != "1":
        pytest.skip("set RUN_LIVE_XAI=1 to exercise live xAI")
    if not (os.environ.get("XAI_API_KEY") or "").strip():
        pytest.skip("XAI_API_KEY not set")
    r = prefs_client.post(
        "/api/v1/settings/ai-apply",
        json={"instruction": "turn on dark mode"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["proposal"]["key"] == "theme"
    assert body["proposal"]["value"] in ("dark", "light")


pytestmark = pytest.mark.rb_parity


# --- level calibration ------------------------------------------------------
#
# The meter shipped with a fixed red band at -3 dBFS, calibrated for a mixing
# desk where the operator rides trim. Measured against the real library at
# unity gain, 11 of 12 tracks lit all ten segments, so the meter carried no
# information. These pin the by-ear calibration that replaces that guess.
#
# Regression lines:
# - if defaults stop being "unset and disabled" then an install with no
#   calibration silently changes behaviour under the user
# - if an out-of-range level is accepted then a typo can put red past any
#   reachable level and the meter never lights again
# - if enabling a toggle without a captured level is accepted then the user
#   believes a calibration is applied when nothing was ever measured


def test_level_calibration_defaults_to_unset_and_disabled(prefs_client: TestClient) -> None:
    cal = prefs_client.get("/api/v1/ui-prefs").json()["level_calibration"]
    assert cal == {
        "red_dbfs": None,
        "red_enabled": False,
        "ceiling_dbfs": None,
        "ceiling_enabled": False,
    }


def test_level_calibration_round_trips(prefs_client: TestClient) -> None:
    body = {
        "level_calibration": {
            "red_dbfs": -6.5,
            "red_enabled": True,
            "ceiling_dbfs": -1.0,
            "ceiling_enabled": True,
        }
    }
    assert prefs_client.put("/api/v1/ui-prefs", json=body).status_code == 200
    cal = prefs_client.get("/api/v1/ui-prefs").json()["level_calibration"]
    assert cal["red_dbfs"] == -6.5
    assert cal["red_enabled"] is True
    assert cal["ceiling_dbfs"] == -1.0
    assert cal["ceiling_enabled"] is True


def test_r_and_m_are_independent(prefs_client: TestClient) -> None:
    body = {"level_calibration": {"red_dbfs": -8.0, "red_enabled": True}}
    assert prefs_client.put("/api/v1/ui-prefs", json=body).status_code == 200
    cal = prefs_client.get("/api/v1/ui-prefs").json()["level_calibration"]
    assert cal["red_enabled"] is True
    assert cal["ceiling_enabled"] is False, "enabling R must not enable M"
    assert cal["ceiling_dbfs"] is None


@pytest.mark.parametrize("bad", [-120.0, 40.0])
def test_out_of_range_level_is_refused(prefs_client: TestClient, bad: float) -> None:
    body = {"level_calibration": {"red_dbfs": bad}}
    r = prefs_client.put("/api/v1/ui-prefs", json=body)
    assert r.status_code == 422
    assert "dBFS" in json.dumps(r.json())


def test_a_ceiling_above_0_dbfs_is_refused(prefs_client: TestClient) -> None:
    # min(1, 10**(dbfs/20)) is a no-op attenuation for any dbfs above 0, so
    # accepting one here would let M read as enabled while the master gain
    # stays untouched -- the same "toggle lit, nothing changed" defect the
    # enabled-requires-a-level check above exists to prevent.
    r = prefs_client.put(
        "/api/v1/ui-prefs",
        json={"level_calibration": {"ceiling_dbfs": 2.0, "ceiling_enabled": True}},
    )
    assert r.status_code == 422
    assert "ceiling_dbfs" in json.dumps(r.json())
    # Red keeps the wider range: a meter anchor above 0 dBFS is a real anchor,
    # not a no-op, so the same value is fine there.
    r = prefs_client.put(
        "/api/v1/ui-prefs",
        json={"level_calibration": {"red_dbfs": 2.0, "red_enabled": True}},
    )
    assert r.status_code == 200


def test_enabling_without_a_captured_level_is_refused(prefs_client: TestClient) -> None:
    # Silently accepting this would show the toggle lit while nothing changed.
    r = prefs_client.put(
        "/api/v1/ui-prefs", json={"level_calibration": {"red_enabled": True}}
    )
    assert r.status_code == 422
    assert "requires red_dbfs" in json.dumps(r.json())


def test_calibration_survives_an_unrelated_pref_write(prefs_client: TestClient) -> None:
    prefs_client.put(
        "/api/v1/ui-prefs",
        json={"level_calibration": {"ceiling_dbfs": -2.5, "ceiling_enabled": True}},
    )
    prefs_client.put("/api/v1/ui-prefs", json={"hide_todo_settings": True})
    cal = prefs_client.get("/api/v1/ui-prefs").json()["level_calibration"]
    assert cal["ceiling_dbfs"] == -2.5, "an unrelated write dropped the calibration"
    assert cal["ceiling_enabled"] is True


def test_capturing_r_does_not_wipe_an_already_captured_m(prefs_client: TestClient) -> None:
    # A PUT naming only ceiling_* must not silently reset red_* to the
    # LevelCalibrationOut per-field defaults, and vice versa: an agent driving
    # the API directly (rather than the frontend, which happens to always
    # round-trip all four fields together) would otherwise corrupt the half
    # it never mentioned. Regression for a bug caught live while verifying
    # #1475's agent-native parity requirement.
    prefs_client.put(
        "/api/v1/ui-prefs",
        json={"level_calibration": {"red_dbfs": -6.5, "red_enabled": True}},
    )
    prefs_client.put(
        "/api/v1/ui-prefs",
        json={"level_calibration": {"ceiling_dbfs": -1.0, "ceiling_enabled": True}},
    )
    cal = prefs_client.get("/api/v1/ui-prefs").json()["level_calibration"]
    assert cal["red_dbfs"] == -6.5, "capturing M wiped R's already-captured level"
    assert cal["red_enabled"] is True
    assert cal["ceiling_dbfs"] == -1.0
    assert cal["ceiling_enabled"] is True


# --- atomic persistence (issue #1034, PARITY-13) -----------------------------


def _fire_together(calls: list) -> list:
    barrier = threading.Barrier(len(calls))

    def _run(fn):
        barrier.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        futures = [pool.submit(_run, fn) for fn in calls]
        return [f.result() for f in futures]


@pytest.mark.requirement("PARITY-13")
def test_ui_prefs_replace_failure_preserves_prior_document(
    prefs_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] replace fails after temp write [then] prior ui-prefs bytes stay intact, [else stop]."""
    prefs_path = tmp_path / "data" / "state" / "ui-prefs.json"
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    seeded = {"theme": "dark", "hide_todo_settings": True}
    prefs_path.write_text(json.dumps(seeded, indent=2) + "\n", encoding="utf-8")
    before = prefs_path.read_bytes()
    real_replace = os.replace

    def failing_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if str(src).endswith(".tmp"):
            raise OSError("simulated crash before rename")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_replace)
    with TestClient(prefs_client.app, raise_server_exceptions=False) as client:
        response = client.put("/api/v1/ui-prefs", json={"theme": "light"})
    assert response.status_code == 500
    assert prefs_path.read_bytes() == before
    assert list(prefs_path.parent.glob(".ui-prefs.json.*.tmp")) == []


@pytest.mark.requirement("PARITY-13")
def test_ui_prefs_torn_temp_file_leaves_committed_document_readable(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] a crash left a torn temp beside committed prefs [then] GET and PUT use the committed doc, [else stop]."""
    prefs_path = tmp_path / "data" / "state" / "ui-prefs.json"
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs_path.write_text(json.dumps({"theme": "dark"}, indent=2) + "\n", encoding="utf-8")
    torn = prefs_path.parent / ".ui-prefs.json.crash123.tmp"
    torn.write_text('{"theme": "li', encoding="utf-8")
    got = prefs_client.get("/api/v1/ui-prefs")
    assert got.status_code == 200, got.text
    assert got.json()["theme"] == "dark"
    put = prefs_client.put("/api/v1/ui-prefs", json={"hide_todo_settings": True})
    assert put.status_code == 200, put.text
    disk = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert disk["theme"] == "dark"
    assert disk["hide_todo_settings"] is True
    assert torn.read_text(encoding="utf-8") == '{"theme": "li'


@pytest.mark.requirement("PARITY-13")
def test_ui_prefs_valid_write_after_interrupted_write_completes(
    prefs_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a write is interrupted before replace [then] the next valid PUT commits cleanly, [else stop]."""
    prefs_path = tmp_path / "data" / "state" / "ui-prefs.json"
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs_path.write_text(json.dumps({"theme": "dark"}, indent=2) + "\n", encoding="utf-8")
    real_replace = os.replace
    failures = {"left": 1}

    def replace_fails_once(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        """Fail the first temp-file replace, then behave like the real os.replace."""
        if str(src).endswith(".tmp") and failures["left"]:
            failures["left"] -= 1
            raise OSError("simulated crash before rename")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace_fails_once)
    with TestClient(prefs_client.app, raise_server_exceptions=False) as client:
        assert client.put("/api/v1/ui-prefs", json={"theme": "light"}).status_code == 500
        assert json.loads(prefs_path.read_text(encoding="utf-8"))["theme"] == "dark"
        second = client.put("/api/v1/ui-prefs", json={"theme": "light"})
    assert second.status_code == 200, second.text
    assert second.json()["theme"] == "light"
    assert json.loads(prefs_path.read_text(encoding="utf-8"))["theme"] == "light"
    assert list(prefs_path.parent.glob(".ui-prefs.json.*.tmp")) == []


@pytest.mark.requirement("PARITY-13")
def test_ui_prefs_unavailable_directory_fails_without_fake_success(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] the prefs directory cannot be created [then] PUT fails loud and writes nothing, [else stop]."""
    blocked_root = tmp_path / "blocked"
    blocked_root.mkdir()
    blocker = blocked_root / "state"
    blocker.write_text("not a directory", encoding="utf-8")
    prefs_client.app.state.data_dir = blocked_root
    with TestClient(prefs_client.app, raise_server_exceptions=False) as client:
        response = client.put("/api/v1/ui-prefs", json={"theme": "light"})
    assert response.status_code == 500
    assert blocker.is_file()
    assert blocker.read_text(encoding="utf-8") == "not a directory"
    assert sorted(p.name for p in blocked_root.iterdir()) == ["state"]


@pytest.mark.requirement("PARITY-13")
def test_ui_prefs_concurrent_puts_merge_both_updates(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] two PUTs race [then] disk holds one merged document with both keys, [else stop]."""
    prefs_path = tmp_path / "data" / "state" / "ui-prefs.json"

    def _put_theme_light():
        return prefs_client.put("/api/v1/ui-prefs", json={"theme": "light"})

    def _put_hide_todo():
        return prefs_client.put("/api/v1/ui-prefs", json={"hide_todo_settings": True})

    responses = _fire_together([_put_theme_light, _put_hide_todo])
    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    disk = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert disk["theme"] == "light"
    assert disk["hide_todo_settings"] is True
    assert prefs_client.get("/api/v1/ui-prefs").status_code == 200


@pytest.mark.requirement("PARITY-13")
def test_ui_prefs_put_uses_mdt_data_dir(tmp_path: Path) -> None:
    """[if] MDT_DATA_DIR selects data root [then] ui-prefs.json lands under it, [else stop]."""
    mdt_root = tmp_path / "mdt-data"
    repo = Path(__file__).resolve().parents[2]
    code = f"""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend

mdt_root = Path({str(mdt_root)!r})
state_path = mdt_root / "state" / "state.db"
state_db.open_rw(state_path).close()
app = create_app(
    backend=SqliteBackend(state_path),
    bind_host="127.0.0.1",
    hostname="test-host",
    mount_frontend=False,
    state_db_path=str(state_path),
)
with TestClient(app, base_url="http://test-host") as client:
    response = client.put("/api/v1/ui-prefs", json={{"theme": "light"}})
    assert response.status_code == 200, response.text
prefs_path = mdt_root / "state" / "ui-prefs.json"
assert prefs_path.is_file()
assert json.loads(prefs_path.read_text(encoding="utf-8"))["theme"] == "light"
"""
    env = {**os.environ, "MDT_DATA_DIR": str(mdt_root), "PYTHONPATH": str(repo)}
    subprocess.run([sys.executable, "-c", code], env=env, check=True, cwd=repo)


def _ui_prefs_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "state" / "ui-prefs.json"


def test_ui_prefs_defaults_include_empty_midi_setup_dismissed_ports(
    prefs_client: TestClient,
) -> None:
    """[if] fresh GET [then] midi_setup_dismissed_ports is [], [else stop]."""
    body = prefs_client.get("/api/v1/ui-prefs").json()
    assert body["midi_setup_dismissed_ports"] == []


@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_midi_setup_dismissed_ports_round_trips_to_disk(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] ports are PUT [then] they persist in ui-prefs.json, [else stop]."""
    ports = ["DDJ-FLX4", "Acme Pad MIDI 1"]
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": ports})
    assert r.status_code == 200
    assert r.json()["midi_setup_dismissed_ports"] == ports
    on_disk = json.loads(_ui_prefs_path(tmp_path).read_text())
    assert on_disk["midi_setup_dismissed_ports"] == ports
    assert prefs_client.get("/api/v1/ui-prefs").json()["midi_setup_dismissed_ports"] == ports


@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_midi_setup_dismissed_put_preserves_sibling_prefs(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] dismissed ports are PUT [then] unrelated prefs remain, [else stop]."""
    path = _ui_prefs_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "theme": "light",
                "show_stems": False,
                "midi_setup_dismissed_ports": [],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    ports = ["DDJ-FLX4"]
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": ports})
    assert r.status_code == 200
    body = r.json()
    assert body["midi_setup_dismissed_ports"] == ports
    assert body["theme"] == "light"
    assert body["show_stems"] is False
    on_disk = json.loads(path.read_text())
    assert on_disk["midi_setup_dismissed_ports"] == ports
    assert on_disk["theme"] == "light"


@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_midi_setup_dismissed_clear_round_trips(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] list is cleared with [] [then] GET returns [], [else stop]."""
    prefs_client.put(
        "/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": ["DDJ-FLX4"]}
    )
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": []})
    assert r.status_code == 200
    assert r.json()["midi_setup_dismissed_ports"] == []
    on_disk = json.loads(_ui_prefs_path(tmp_path).read_text())
    assert on_disk["midi_setup_dismissed_ports"] == []


@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_midi_setup_dismissed_unrelated_put_keeps_list(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] an unrelated key is PATCHed [then] dismissed list stays, [else stop]."""
    ports = ["DDJ-FLX4"]
    prefs_client.put("/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": ports})
    r = prefs_client.put("/api/v1/ui-prefs", json={"show_stems": True})
    assert r.status_code == 200
    assert r.json()["midi_setup_dismissed_ports"] == ports
    assert json.loads(_ui_prefs_path(tmp_path).read_text())["midi_setup_dismissed_ports"] == ports


@pytest.mark.parametrize(
    "bad",
    (
        [1],
        ["ok", None],
        ["ok", True],
        "",
        [""],
        None,
    ),
)
@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_rejects_bad_midi_setup_dismissed_ports_put(
    prefs_client: TestClient, tmp_path: Path, bad: Any
) -> None:
    """[if] a non-string entry is PUT [then] 422 and disk unchanged, [else stop]."""
    path = _ui_prefs_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"theme": "dark", "midi_setup_dismissed_ports": ["kept"]}) + "\n",
        encoding="utf-8",
    )
    r = prefs_client.put("/api/v1/ui-prefs", json={"midi_setup_dismissed_ports": bad})
    assert r.status_code == 422
    assert json.loads(path.read_text())["midi_setup_dismissed_ports"] == ["kept"]


@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_midi_setup_dismissed_dedupes_on_put(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] duplicates are PUT [then] only one copy is stored, [else stop]."""
    r = prefs_client.put(
        "/api/v1/ui-prefs",
        json={"midi_setup_dismissed_ports": ["A", "A", "B", "A"]},
    )
    assert r.status_code == 200
    assert r.json()["midi_setup_dismissed_ports"] == ["A", "B"]
    assert json.loads(_ui_prefs_path(tmp_path).read_text())["midi_setup_dismissed_ports"] == [
        "A",
        "B",
    ]


@pytest.mark.requirement("CTRL-10514")
def test_ui_prefs_rejects_malformed_midi_setup_dismissed_on_disk(
    prefs_client: TestClient, tmp_path: Path
) -> None:
    """[if] on-disk list has a non-string [then] GET is UI_PREFS_INVALID, [else stop]."""
    path = _ui_prefs_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"theme": "dark", "midi_setup_dismissed_ports": ["a", 3]}) + "\n",
        encoding="utf-8",
    )
    r = prefs_client.get("/api/v1/ui-prefs")
    assert r.status_code == 422
    detail = r.json()["detail"]
    if isinstance(detail, list):
        detail = detail[0]
    assert detail["code"] == "UI_PREFS_INVALID"
