"""Multilingual Whisper boilerplate and the foreign-script repeat rule (LYRICS-13).

[if] an Arabic "subscribe" fill is cached [then] only its sung lines serve, [else stop].
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.lyrics import asr_hallucination
from apps.lyrics.asr_hallucination import (
    cached_entry_is_no_lyrics,
    classify_line,
    filter_asr_lines,
    foreign_script_repeats,
    servable_lyrics,
)
from apps.lyrics.cache import LyricLine, Lyrics, cache_path, load, write
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.routes import tracks as tracks_routes
from apps.webui.server.sqlite_backend import SqliteBackend

from tests.lyrics.lyrics_asr_fixtures import FIXTURES, synthetic_stable_id

pytestmark = pytest.mark.requirement("LYRICS-13")
# Every fixture here is invented (GB-5, #5989): it keeps the line count, timings, repeat
# pattern and scripts of a captured cache, with no real lyric text or library id.
ARABIC_FILL = FIXTURES / "hallucination_arabic_subscribe_fill_cache.json"
KATAKANA_FILL = FIXTURES / "hallucination_katakana_repeat_cache.json"
# LRCLIB-shaped (human-authored) timelines, re-labelled as ASR below so they run
# through the filter: repetitive or non-English hooks that must survive it.
REAL_CONTROLS = {
    "chant_syllables": FIXTURES / "invented_chant_syllables_lrclib_cache.json",
    "refrain_variant": FIXTURES / "invented_refrain_variant_lrclib_cache.json",
    "arabic_refrain": FIXTURES / "invented_arabic_refrain_lrclib_cache.json",
    "sparse_same_script_hook": FIXTURES / "invented_sparse_same_script_hook_lrclib_cache.json",
    "sparse_hook": FIXTURES / "invented_sparse_hook_lrclib_cache.json",
    "trilingual_mixed": FIXTURES / "invented_trilingual_mixed_lrclib_cache.json",
}
SUBSCRIBE_AR = "اشتركوا في القناة"


def _load(path: Path) -> Lyrics:
    lyrics = load(path)
    assert lyrics is not None
    return lyrics


def _as_asr(path: Path) -> Lyrics:
    return replace(_load(path), source="asr")


def test_arabic_fill_serves_only_its_sung_lines() -> None:
    """[if] the Arabic fill cache is read [then] subscribe/music/thanks lines go, [else stop]."""
    served = servable_lyrics(_load(ARABIC_FILL))
    assert served is not None
    texts = [line.text for line in served.lines]
    assert not any(SUBSCRIBE_AR in text for text in texts)
    assert "موسيقى" not in texts and "شكرا" not in texts
    assert "keep it floating" in texts
    assert len(texts) == 5


def test_arabic_fill_cache_file_is_not_rewritten(tmp_path: Path) -> None:
    """[if] the Arabic fill cache is read [then] it keeps lyrics, file unchanged, [else stop]."""
    stable_id = _load(ARABIC_FILL).stable_id
    target = cache_path(tmp_path, stable_id)
    target.parent.mkdir(parents=True)
    shutil.copyfile(ARABIC_FILL, target)
    before = target.read_bytes()
    assert cached_entry_is_no_lyrics(tmp_path, stable_id) is False
    assert target.read_bytes() == before


@pytest.mark.parametrize(
    "line",
    [
        "اشتركوا في القناة",
        "شكرا على المشاهدة",
        "¡Suscríbete al canal!",
        "Inscreva-se no canal",
        "Legenda Adriana Zanotto",
        "Подписывайтесь на канал",
        "Спасибо за просмотр!",
        "구독과 좋아요 부탁드립니다",
        "한글자막 by 한효정",
        "ご視聴ありがとうございました",
        "チャンネル登録お願いします",
        "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目",
        "谢谢观看",
        "Merci d'avoir regardé cette vidéo",
        "Sous-titres par Jérémy Diaz",
        "Danke fürs Zuschauen!",
        "Grazie per la visione",
        "Altyazı M.K.",
        "İzlediğiniz için teşekkür ederim.",
        "देखने के लिए धन्यवाद",
        "Terima kasih telah menonton!",
        "Bedankt voor het kijken",
        "Takk for watching!",
        "Música",
    ],
)
def test_multilingual_boilerplate_is_signature(line: str) -> None:
    """[if] a known Whisper outro line in any language is read [then] it is a signature, [else stop]."""
    assert classify_line(line) == "signature"


def test_spaced_cjk_filler_drops_only_when_repeated() -> None:
    """[if] spaced "お や す み な さい" repeats [then] it is dropped as filler, [else stop]."""
    assert classify_line("お や す み な さい") == "filler"
    assert classify_line("شكرا") == "filler"


@pytest.mark.parametrize("name", sorted(REAL_CONTROLS))
def test_real_repetitive_lyrics_survive_as_asr(name: str) -> None:
    """[if] a real repetitive or non-English lyric is filtered [then] no line drops, [else stop]."""
    lyrics = _as_asr(REAL_CONTROLS[name])
    result = filter_asr_lines(lyrics.lines)
    assert result.dropped == ()
    assert result.no_lyrics is False


def test_foreign_script_repeat_drops_katakana_fill() -> None:
    """[if] a repeated katakana line sits in silence in English lyrics [then] it drops, [else stop]."""
    result = filter_asr_lines(_load(KATAKANA_FILL).lines)
    reasons = {line.text: reason for line, reason in result.dropped}
    assert reasons["ア フ ヨ ソ?"] == "foreign-script-repeat"
    assert result.no_lyrics is False
    assert all("ア フ ヨ ソ" not in line.text for line in result.kept)


def test_same_script_sparse_hook_is_not_a_foreign_repeat() -> None:
    """[if] a hook repeats every ~30 s in its own script [then] it is not fill, [else stop]."""
    assert foreign_script_repeats(_as_asr(REAL_CONTROLS["sparse_same_script_hook"]).lines) == frozenset()


def test_mutation_without_script_check_would_drop_real_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the script check is disabled [then] a real sparse hook drops, [else stop]."""
    monkeypatch.setattr(asr_hallucination, "_dominant_script", lambda text: text)
    hook = filter_asr_lines(_as_asr(REAL_CONTROLS["sparse_hook"]).lines)
    assert any(reason == "foreign-script-repeat" for _, reason in hook.dropped)


def test_mutation_without_multilingual_list_serves_arabic_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the LYRICS-13 patterns are removed [then] Arabic fill is served again, [else stop]."""
    english_only = tuple(p for p in asr_hallucination._SIGNATURE_PATTERNS if p.pattern.isascii())
    monkeypatch.setattr(asr_hallucination, "_SIGNATURE_PATTERNS", english_only)
    served = servable_lyrics(_load(ARABIC_FILL))
    assert served is not None
    assert any(SUBSCRIBE_AR in line.text for line in served.lines)


def test_fixtures_are_synthetic_cache_entries() -> None:
    """[if] a fixture is loaded [then] it uses the synthetic stable-id recipe, [else stop]."""
    for path in [ARABIC_FILL, KATAKANA_FILL, *REAL_CONTROLS.values()]:
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["schema"] == 1
        assert raw["stable_id"] == synthetic_stable_id(path.name)


# Human-authored lines that LYRICS-13 would drop inside an ASR transcript.
HUMAN_WITH_ASR_SIGNATURES = (
    LyricLine(1000, "Ela dança na beira do rio"),
    LyricLine(5000, "Música"),
    LyricLine(9000, "Legenda por Sônia Ruberti"),
    LyricLine(13000, "E a noite inteira canta comigo"),
)


@pytest.fixture
def lyrics_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    state_db_path = tmp_path / "state" / "state.db"
    state_db_path.parent.mkdir()
    state_db.open_rw(state_db_path).close()
    monkeypatch.setattr(rb_config, "STATE_DB", state_db_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    app = create_app(
        backend=SqliteBackend(state_db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state_db_path),
        mount_frontend=False,
    )
    with TestClient(app) as client:
        yield client


def _route_texts(client: TestClient, data_dir: Path) -> list[str]:
    human = Lyrics("human-lrclib", "lrclib", HUMAN_WITH_ASR_SIGNATURES)
    write(cache_path(data_dir, "human-lrclib"), human)
    response = client.get("/api/v1/tracks/human-lrclib/lyrics")
    assert response.status_code == 200
    return [line["text"] for line in response.json()["lines"]]


def test_lrclib_musica_and_legenda_lines_survive_the_route(lyrics_client: TestClient, tmp_path: Path) -> None:
    """[if] GET /lyrics reads lrclib "Música"/"Legenda por" lines [then] both stay, [else stop]."""
    texts = _route_texts(lyrics_client, tmp_path)
    assert texts == [line.text for line in HUMAN_WITH_ASR_SIGNATURES]


def test_mutation_filter_on_every_source_drops_human_lines(
    lyrics_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the ASR-only gate is removed [then] lrclib lines drop, so the gate bites, [else stop]."""

    def filter_every_source(lyrics: Lyrics) -> Lyrics | None:
        result = filter_asr_lines(lyrics.lines)
        return None if result.no_lyrics else Lyrics(lyrics.stable_id, lyrics.source, result.kept)

    monkeypatch.setattr(tracks_routes, "servable_lyrics", filter_every_source)
    texts = _route_texts(lyrics_client, tmp_path)
    assert "Música" not in texts and "Legenda por Sônia Ruberti" not in texts
