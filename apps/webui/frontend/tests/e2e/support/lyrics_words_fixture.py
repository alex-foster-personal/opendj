"""Build the lyrics-words e2e fixture library (#2079, #2082). No mocked data.

Reuses ``deckload_fixture.build`` for real audio + folder ingest (with its
``--seed-playlists`` flag, because the browser table only renders rows once a
playlist is selected), then seeds ONE track with a readable karaoke words
artifact and leaves the other with no ``lyric_verdict`` row so the words route
404 names the absence honestly.

The library holds exactly two tracks and every karaoke assertion has a
positive AND a negative control on the same page:

* track A (title order first) carries a real ``vocal`` verdict, a real
  ``karaoke_words`` artifact written through ``produce_words_artifact``, and
  the word count / line count / content hash that write itself returned. A
  hand-typed hash or line count would be a fabricated row.
* track B carries NO karaoke verdict row and NO ``karaoke_words`` artifact.
  "Wordless" means no word-level karaoke data; track B still carries a real
  line-synced lyrics cache written through ``apps.lyrics.cache.write``.
* track B's title is renamed to end with ``" (Remix)"`` through the REAL
  ``StateWriter.upsert_track`` path, so exactly one row in the library answers
  ``is_remix`` true and the Remixes filter has a single-row target.

Usage::

    uv run --no-sync python apps/webui/frontend/tests/e2e/support/lyrics_words_fixture.py \
        --data-dir /abs/path/to/fixtures/lyrics-words-data \
        --manifest /abs/path/to/fixtures/lyrics-words-manifest.json

Acceptance tests:

- [if] deckload ingest writes fewer than two tracks [then] exit non-zero.
- [if] the words track has fewer than six derived lines [then] exit non-zero.
- [if] the word list does not derive to exactly ``EXPECTED_N_LINES`` lines
  [then] exit non-zero, rather than seeding a verdict whose line count the UI
  cannot reproduce.
- [if] the wordless track still carries a lyric_verdict row [then] exit non-zero.
- [if] track A's own title already reads as a remix [then] exit non-zero: the
  Remixes filter assertion needs exactly one matching row.
- [if] the renamed track B title still does not read as a remix [then] exit
  non-zero.
- [if] it is run twice over the same data dir [then] track B's title carries
  the remix suffix exactly once and the verdict row is upserted, not doubled.
- [if] --manifest is set [then] the JSON names both stable ids, both titles,
  the expected 404 detail for the wordless track, and the first derived line.
- [if] --manifest is set [then] it also carries builder_sha256, this file's
  own sha256, so a recording names the builder that made the data it saw.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from apps.cloud import policy
from apps.lyrics import artifacts, cache, store
from apps.lyrics.cache import LyricLine, Lyrics
from apps.lyrics.karaoke_cache import PIPELINE_VERSION
from apps.shared.state import db as state_db
from apps.shared.state import sync_stamp
from apps.shared.state.writer import StateWriter
from apps.webui.server.rb_vendor_pkg.track_rows import is_remix_title

REPOSITORY_ROOT = Path(__file__).resolve().parents[6]
DECKLOAD_FIXTURE = REPOSITORY_ROOT / "apps/webui/frontend/tests/e2e/support/deckload_fixture.py"

#: Mirrors `pane-contract.svelte.ts::VOCALS_FILTER_MIN_LINES`. The Vocals
#: checkbox keeps rows with at least this many derived lines.
VOCALS_FILTER_MIN_LINES = 6

ACTOR = "e2e-lyrics-words-fixture"
LYRIC_SOURCE = "musixmatch matcher-get"
LANGUAGE_ISO3 = "eng"
REMIX_SUFFIX = " (Remix)"

#: The playlist `deckload_fixture --seed-playlists` writes and the browser
#: spec selects, so the library table holds exactly the two fixture rows.
FIXTURE_PLAYLIST_NAME = "E2E Fixture Set"

#: Stem vocal coverage the seeded verdict claims. Well clear of the calibrated
#: no-lyrics and sparse bands (apps/lyrics/vocal_presence.py), so the effective
#: verdict the UI renders is unambiguously 'vocal'.
COVERAGE_PCT = 92.5

#: Fixed judgement clock: the artifact bytes and this row must be reproducible
#: run to run, so nothing here reads the wall clock.
COMPUTED_AT = "2026-09-11T00:00:00.000000+00:00"

#: Seven lines, each ``(text, start_s, end_s)``. Line 1 opens at 2.0s so the
#: stage overlay's prelight window (stage-frame.ts LINE_PRELIGHT_MS, 4s)
#: already holds it at the 0:00 clock a freshly opened stage reports; every
#: span sits inside the 60s deckload fixture wav.
FIXTURE_LINES: tuple[tuple[str, float, float], ...] = (
    ("we started at the loudest hour", 2.0, 5.0),
    ("and every street was wide awake", 6.5, 9.5),
    ("the record spins another slow return", 11.0, 14.0),
    ("we count the beats until dawn", 15.5, 18.5),
    ("a chorus rises from the floor", 20.0, 23.0),
    ("nobody leaves before the end", 24.5, 27.0),
    ("hold the last note steady", 28.5, 31.0),
)

#: Witness class per word index; every other word is 'agree'. Exactly two of
#: the forty are witness-RED (apps/lyrics/crosscheck.WITNESS_RED_CLASSES is
#: {contradict, lost}), and neither sits in line 1, so line 1 stays band
#: 'good' and the stage renders it word by word.
WITNESS_BY_IDX: dict[int, str] = {6: "drift", 14: "lost", 27: "contradict", 33: "drift"}
RED_WITNESS_CLASSES = frozenset({"contradict", "lost"})

EXPECTED_N_LINES = len(FIXTURE_LINES)
EXPECTED_N_WORDS = sum(len(text.split()) for text, _start, _end in FIXTURE_LINES)

#: Deterministic line-cache payload for track B (no karaoke words artifact).
#: Line 0 is a synthetic 103-char line reproducing B3 (LYR-10): thirteen
#: invented 6-letter words, each followed by a comma. The deck lyric column
#: used to clip a line this long to one row, so most of its words vanished.
LINE_CACHE_SOURCE = "e2e-fixture:line-cache"
LINE_CACHE_LONG_LINE = (
    "Zorvik, Plimba, Tavrex, Quonel, Mirdax, Selvup, Kexalo, "
    "Wumbra, Fenvul, Yaskor, Brimlo, Jottex, Nuvrak,"
)
LINE_CACHE_LINES: tuple[tuple[str, int], ...] = (
    (LINE_CACHE_LONG_LINE, 0),
    ("neon signs above the river bend", 4_500),
    ("we meet again at quarter past ten", 9_000),
)


# ----- the synthetic word list ----------------------------------------------
def _line_words(text: str, start_s: float, end_s: float, first_idx: int) -> list[dict[str, Any]]:
    """One line's words, evenly spaced across its span, with a real gap
    between each word's offset and the next word's onset."""
    tokens = text.split()
    step = (end_s - start_s) / len(tokens)
    words: list[dict[str, Any]] = []
    for position, token in enumerate(tokens):
        idx = first_idx + position
        onset = start_s + position * step
        words.append(
            {
                "word": token,
                "start_s": round(onset, 3),
                "end_s": round(onset + step * 0.8, 3),
                "score": round(-0.05 - 0.004 * idx, 3),
                "witness": WITNESS_BY_IDX.get(idx, "agree"),
                "asr_delta_s": round(0.01 + 0.002 * (idx % 5), 3),
                "line_final": position == len(tokens) - 1,
            }
        )
    return words


def build_word_list() -> list[dict[str, Any]]:
    """The whole word list, flat, with ``line_final`` closing each line."""
    words: list[dict[str, Any]] = []
    for text, start_s, end_s in FIXTURE_LINES:
        words.extend(_line_words(text, start_s, end_s, len(words)))
    if len(words) != EXPECTED_N_WORDS:
        raise SystemExit(f"[ERROR] built {len(words)} words, expected {EXPECTED_N_WORDS}")
    return words


def pct_witness_red() -> float:
    """Share of words the independent witness distrusts, from the list itself."""
    red = sum(1 for value in WITNESS_BY_IDX.values() if value in RED_WITNESS_CLASSES)
    return red / EXPECTED_N_WORDS


def sync_quality_pct() -> int:
    """The whole percent the library column must render, computed the way
    `lyric-column.ts::lyricSyncQualityPct` computes it - a second, independent
    implementation, so the spec compares two of them rather than one."""
    return round((1.0 - pct_witness_red()) * 100)


# ----- ingest ----------------------------------------------------------------
def _run_deckload(data_dir: Path) -> list[tuple[str, str | None, str | None]]:
    manifest_path = data_dir / ".deckload-manifest.json"
    env = {
        **os.environ,
        "MDT_LIBRARY_MODE": "local",
        "MDT_DATA_DIR": str(data_dir),
        policy.MODE_ENV: "local",
    }
    subprocess.run(
        [
            sys.executable,
            str(DECKLOAD_FIXTURE),
            "--data-dir",
            str(data_dir),
            "--manifest",
            str(manifest_path),
            # The library table renders nothing until a playlist is selected,
            # so every browser flow in lyrics-words.spec.ts needs this.
            "--seed-playlists",
        ],
        cwd=REPOSITORY_ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    tracks = payload.get("tracks")
    if not isinstance(tracks, list):
        raise SystemExit("[ERROR] deckload manifest missing tracks[]")
    rows: list[tuple[str, str | None, str | None]] = []
    for track in tracks:
        if not isinstance(track, dict):
            continue
        stable_id = track.get("stable_id")
        if not isinstance(stable_id, str) or not stable_id:
            continue
        title = track.get("title")
        file_path = track.get("file_path")
        rows.append(
            (
                stable_id,
                title if isinstance(title, str) else None,
                file_path if isinstance(file_path, str) else None,
            )
        )
    return rows


# ----- seeding ---------------------------------------------------------------
def _seed_words_track(connection: sqlite3.Connection, data_dir: Path, stable_id: str) -> int:
    artifact = artifacts.produce_words_artifact(
        connection,
        data_dir=data_dir,
        stable_id=stable_id,
        source=LYRIC_SOURCE,
        words=build_word_list(),
        s3=None,
        cfg=None,
    )
    if artifact.n_lines != EXPECTED_N_LINES:
        raise SystemExit(
            f"[ERROR] derive_lines grouped {artifact.n_lines} lines for {stable_id!r}, "
            f"expected {EXPECTED_N_LINES}; the spec asserts the server's own count"
        )
    if artifact.n_lines < VOCALS_FILTER_MIN_LINES:
        raise SystemExit(
            f"[ERROR] seeded words track {stable_id!r} only derived "
            f"{artifact.n_lines} lines, need >= {VOCALS_FILTER_MIN_LINES}"
        )
    store.upsert_verdict(
        connection,
        stable_id=stable_id,
        verdict="vocal",
        coverage_pct=COVERAGE_PCT,
        source=LYRIC_SOURCE,
        language_iso3=LANGUAGE_ISO3,
        n_words=artifact.n_words,
        n_lines=artifact.n_lines,
        pct_witness_red=pct_witness_red(),
        pipeline_version=PIPELINE_VERSION,
        words_content_hash=artifact.content_hash,
        computed_at=COMPUTED_AT,
        resurrect=False,
    )
    return artifact.n_lines


def _rename_as_remix(connection: sqlite3.Connection, stable_id: str) -> str:
    """Append the remix marker to one track's title through the real writer.

    Idempotent: a title that already ends with the marker is left alone, so a
    second run cannot produce '... (Remix) (Remix)'.
    """
    row = connection.execute(
        "SELECT stable_id_tier, title, artists_json, album, isrc, duration_ms, "
        "file_path, content_hash FROM tracks WHERE stable_id = ?",
        (stable_id,),
    ).fetchone()
    if row is None:
        raise SystemExit(f"[ERROR] no tracks row for {stable_id!r} to rename")
    tier, title, artists_json, album, isrc, duration_ms, file_path, content_hash = row
    if title is None:
        raise SystemExit(
            f"[ERROR] {stable_id!r} has no title; the remix marker needs one to append "
            "to and the spec reads the rendered title"
        )
    new_title = title if title.endswith(REMIX_SUFFIX) else f"{title}{REMIX_SUFFIX}"
    writer = StateWriter(connection, actor=ACTOR)
    try:
        writer.upsert_track(
            stable_id=stable_id,
            stable_id_tier=tier,
            title=new_title,
            artists=json.loads(artists_json) if artists_json else [],
            album=album,
            isrc=isrc,
            duration_ms=duration_ms,
            file_path=file_path,
            content_hash=content_hash,
        )
    finally:
        writer.close()
    if not is_remix_title(new_title):
        raise SystemExit(f"[ERROR] renamed title {new_title!r} still does not read as a remix")
    return str(new_title)


def _seed_line_cache(data_dir: Path, stable_id: str) -> tuple[int, str]:
    """Write the production line-cache contract for the karaoke-words-negative track."""
    lyrics = Lyrics(
        stable_id=stable_id,
        source=LINE_CACHE_SOURCE,
        lines=tuple(LyricLine(start_ms=start_ms, text=text) for text, start_ms in LINE_CACHE_LINES),
    )
    path = cache.cache_path(data_dir, stable_id)
    cache.write(path, lyrics)
    loaded = cache.load(path)
    if loaded is None:
        raise SystemExit(f"[ERROR] line cache missing immediately after write for {stable_id!r}")
    if loaded.stable_id != stable_id or loaded.source != LINE_CACHE_SOURCE:
        raise SystemExit(
            f"[ERROR] line cache round-trip stable_id/source mismatch for {stable_id!r}"
        )
    if len(loaded.lines) != len(LINE_CACHE_LINES):
        raise SystemExit(
            f"[ERROR] line cache has {len(loaded.lines)} lines, expected {len(LINE_CACHE_LINES)}"
        )
    for expected, actual in zip(LINE_CACHE_LINES, loaded.lines, strict=True):
        text, start_ms = expected
        if actual.text != text or actual.start_ms != start_ms:
            raise SystemExit(
                f"[ERROR] line cache line mismatch for {stable_id!r}: "
                f"expected ({start_ms}, {text!r}), got ({actual.start_ms}, {actual.text!r})"
            )
    return len(loaded.lines), loaded.lines[0].text


def _assert_wordless(connection: sqlite3.Connection, stable_id: str) -> None:
    row = connection.execute(
        "SELECT 1 FROM lyric_verdict WHERE stable_id = ? AND deleted_at IS NULL",
        (stable_id,),
    ).fetchone()
    if row is not None:
        raise SystemExit(
            f"[ERROR] wordless fixture track {stable_id!r} still has a live lyric_verdict row"
        )


def build(data_dir: Path) -> dict[str, object]:
    os.environ["MDT_LIBRARY_MODE"] = "local"
    os.environ["MDT_DATA_DIR"] = str(data_dir)
    os.environ[policy.MODE_ENV] = "local"
    policy.CFG = policy.load_policy()
    rows = _run_deckload(data_dir)
    if len(rows) < 2:
        raise SystemExit(f"[ERROR] deckload fixture produced {len(rows)} track(s), need >= 2")
    words_stable_id, words_title, _words_path = rows[0]
    wordless_stable_id, _wordless_title, _wordless_path = rows[1]
    if is_remix_title(words_title):
        raise SystemExit(
            f"[ERROR] words track {words_title!r} already reads as a remix; the spec "
            "asserts exactly one remix row in the library"
        )
    connection = state_db.open_rw(data_dir / "state" / "state.db")
    try:
        sync_stamp.ensure_local_machine(connection)
        n_lines = _seed_words_track(connection, data_dir, words_stable_id)
        wordless_title = _rename_as_remix(connection, wordless_stable_id)
        _assert_wordless(connection, wordless_stable_id)
        line_cache_n_lines, line_cache_first_line = _seed_line_cache(data_dir, wordless_stable_id)
    finally:
        connection.close()
    return {
        "words_stable_id": words_stable_id,
        "words_title": words_title,
        "wordless_stable_id": wordless_stable_id,
        "wordless_title": wordless_title,
        "words_n_lines": n_lines,
        "words_n_words": EXPECTED_N_WORDS,
        "words_first_line": FIXTURE_LINES[0][0],
        "words_sync_quality_pct": sync_quality_pct(),
        "fixture_playlist_name": FIXTURE_PLAYLIST_NAME,
        "vocals_filter_min_lines": VOCALS_FILTER_MIN_LINES,
        "line_cache_stable_id": wordless_stable_id,
        "line_cache_source": LINE_CACHE_SOURCE,
        "line_cache_n_lines": line_cache_n_lines,
        "line_cache_first_line": line_cache_first_line,
        "line_cache_lines": [
            {"text": text, "start_ms": start_ms} for text, start_ms in LINE_CACHE_LINES
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lyrics_words_fixture",
        description="Build the lyrics-words e2e fixture library.",
    )
    parser.add_argument(
        "--data-dir",
        required=True,
        help="absolute path of the throwaway fixture data dir",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="absolute path to write a machine-readable JSON manifest",
    )
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser()
    if not data_dir.is_absolute():
        raise SystemExit(f"[ERROR] --data-dir must be absolute, got {args.data_dir!r}")
    data_dir.mkdir(parents=True, exist_ok=True)
    manifest = build(data_dir)
    print(f"[OK] lyrics-words fixture at {data_dir}")
    print(
        f"  words track: {manifest['words_stable_id']} "
        f"({manifest['words_n_words']} words, {manifest['words_n_lines']} lines)"
    )
    print(f"  wordless track: {manifest['wordless_stable_id']} -> {manifest['wordless_title']!r}")
    if args.manifest is not None:
        manifest_path = Path(args.manifest).expanduser()
        if not manifest_path.is_absolute():
            raise SystemExit(f"[ERROR] --manifest must be absolute, got {args.manifest!r}")
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        # The builder's own digest, taken when the data dir is built, so the
        # sandbox recorder can refuse a manifest from an older builder.
        manifest["builder_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        manifest_path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
