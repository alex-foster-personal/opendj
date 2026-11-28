"""SQLite FTS5 search index derived from state.db (global-fts5-search node).

Constraint: never mutate state.db's own schema. The index lives in a
separate sqlite file next to the source DB (``ensure_index`` derives the
name), rebuilt lazily whenever the indexed content changes. The freshness
label has two parts. The file part covers ``state.db`` and its active
``state.db-wal`` sidecar, so committed WAL writes are noticed before a
checkpoint updates the main file; an unchanged file part costs only file
metadata reads. The content part is only read when the file part moved: the
``sync_write_tokens`` of the tables the index reads (re-randomised by trigger
on every insert, update and delete), an in-SQL digest of the genre tables that
carry no token, and the rekordbox database's file metadata. A write elsewhere
in state.db (analysis, jobs, play history) then only relabels the index; a
full re-ingest happens only when indexed content changed (or the index does
not exist yet, or its schema version is stale, or the library predates the
write tokens).

Metadata FTS5 lives here only; audio-reference, free-text and hybrid semantic
retrieval are separate HTTP routes via ``semantic_search.py`` (issue #11247).

Indexed columns: title, artist (joined from ``tracks.artists_json``), album
from ``tracks.album``, the precedence-selected genre shown by the Library, plus
comments / notes / tags / label pulled from the ``track_fields`` EAV table
(apps/shared/state/schema.py). label is the file's record label (issue #10029).
EAV is sparse by design, so absent fields simply contribute empty text. Query
tokenisation mirrors the launcher's Tauri
search command (apps/launcher/src-tauri/src/commands/search.rs
build_fts_query): strip double quotes, then prefix-match every
whitespace-split term. Terms are wrapped in a quoted FTS5 phrase before the
trailing ``*`` (``"term"*``) rather than a bare ``term*`` so stray
punctuation in the input (``:``, ``-``, ``(``) cannot be parsed as FTS5
query syntax.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from apps.adapters.rekordbox import config as rb_config
from apps.genre_infer import display as genre_display
from apps.genre_infer import library_tags
from apps.shared.state.db import DEFAULT_BUSY_TIMEOUT_S, is_sqlite_busy
from apps.webui.soft_deletes import has_soft_deletes

_SCHEMA_VERSION = 7
_EAV_FIELDS: tuple[str, ...] = ("comments", "notes", "tags", "label")
_SOURCE_READ_ATTEMPTS = 3
# Tables ``_read_source`` reads that carry a write token (schema v21+).
_TOKENED_SOURCE_TABLES: tuple[str, ...] = ("track_fields", "track_user_value", "track_vendor_ids", "tracks")
# Tables ``_read_source`` reads with no write token: digested whole, in SQL.
_UNTOKENED_SOURCE_DIGEST_SQL: dict[str, str] = {
    "genre_findings": (
        "SELECT group_concat(r, char(30)) FROM (SELECT quote(stable_id) || quote(provider) "
        "|| quote(status) || quote(genre) || quote(confidence) || quote(reason) "
        "|| quote(evidence_json) || quote(model) || quote(version) || quote(request_digest) "
        "|| quote(cost_usd) || quote(created_at) AS r FROM genre_findings ORDER BY stable_id, provider)"
    ),
    "genre_config": (
        "SELECT group_concat(r, char(30)) FROM (SELECT quote(key) || quote(value_json) AS r "
        "FROM genre_config ORDER BY key)"
    ),
}


class SearchIndexUnavailable(RuntimeError):
    """Raised when the source state.db does not exist on disk."""


class SearchQueryError(ValueError):
    """Malformed FTS5 query syntax (not SQLite busy/locked)."""


@dataclass(frozen=True, slots=True)
class MetadataHit:
    stable_id: str
    match_context: str
    title: str
    artist: str


def index_path_for(state_db_path: Path) -> Path:
    """Sibling index file for ``state_db_path`` (e.g. state.db -> state-fts.db)."""
    return state_db_path.with_name(f"{state_db_path.stem}-fts{state_db_path.suffix}")


def build_fts_query(q: str) -> str | None:
    """Sanitise + tokenise ``q`` into an FTS5 MATCH expression, or None if empty.

    Every whitespace-split term becomes a quoted prefix query (``"term"*``);
    terms are implicitly ANDed by FTS5 when space-joined.
    """
    cleaned = q.strip().replace("\x00", "").replace('"', "")
    terms = [t for t in cleaned.split() if t]
    if not terms:
        return None
    return " ".join(f'"{t}"*' for t in terms)


def _open_index(index_db_path: Path) -> sqlite3.Connection:
    index_db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(index_db_path), timeout=DEFAULT_BUSY_TIMEOUT_S)
    try:
        _enable_wal(conn)
    except Exception:
        conn.close()
        raise
    conn.execute(f"PRAGMA busy_timeout = {round(DEFAULT_BUSY_TIMEOUT_S * 1000)}")
    return conn


def _enable_wal(conn: sqlite3.Connection) -> None:
    # Two connections switching a brand-new file to WAL at once: SQLite answers
    # the loser SQLITE_BUSY at once, without calling the busy handler (its lock
    # upgrade would deadlock). Retry within the same busy budget, then raise.
    deadline = time.monotonic() + DEFAULT_BUSY_TIMEOUT_S
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.OperationalError as exc:
            if not is_sqlite_busy(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
        else:
            return


def _source_fingerprint(state_db_path: Path) -> str:
    """Return a cheap fingerprint of the SQLite main database and live WAL.

    SQLite commits into ``-wal`` without changing the main database file until
    checkpointing. Both files therefore comprise the committed source state
    visible to a read-only SQLite connection.
    """
    return json.dumps(
        (_file_fingerprint(state_db_path), _file_fingerprint(Path(f"{state_db_path}-wal"))),
        separators=(",", ":"),
    )


def _content_fingerprint(state_db_path: Path) -> str | None:
    """Exact change marker for everything ``_read_source`` reads; None if state.db has no write tokens."""
    conn = sqlite3.connect(f"file:{state_db_path}?mode=ro", uri=True)
    try:
        conn.execute("BEGIN")
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "sync_write_tokens" not in tables:
            return None
        placeholders = ",".join("?" * len(_TOKENED_SOURCE_TABLES))
        tokens = conn.execute(
            f"SELECT table_name, token FROM sync_write_tokens WHERE table_name IN ({placeholders}) "
            "ORDER BY table_name",
            _TOKENED_SOURCE_TABLES,
        ).fetchall()
        if len(tokens) != len(_TOKENED_SOURCE_TABLES):
            return None
        digest = hashlib.blake2b(repr(tokens).encode(), digest_size=16)
        for table, sql in _UNTOKENED_SOURCE_DIGEST_SQL.items():
            value = conn.execute(sql).fetchone()[0] if table in tables else None
            digest.update(repr((table, value)).encode())
    finally:
        conn.close()
    digest.update(repr(_file_fingerprint(rb_config.MASTER_PLAIN_DB)).encode())
    return digest.hexdigest()


def _source_label(file_fingerprint: str, content_fingerprint: str | None) -> str:
    return json.dumps({"file": file_fingerprint, "content": content_fingerprint}, separators=(",", ":"))


def _label_parts(meta: tuple[int, str] | None) -> tuple[str | None, str | None]:
    """(file, content) parts of a current-schema label; (None, None) when stale or unreadable."""
    if meta is None or meta[0] != _SCHEMA_VERSION:
        return None, None
    try:
        label = json.loads(meta[1])
    except json.JSONDecodeError:
        return None, None
    if not isinstance(label, dict):
        return None, None
    return label.get("file"), label.get("content")


def _file_fingerprint(path: Path) -> tuple[int, int, int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)


def _current_meta(conn: sqlite3.Connection) -> tuple[int, str] | None:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='search_meta'"
    ).fetchone()
    if row is None:
        return None
    row = conn.execute("SELECT schema FROM search_meta WHERE id = 1").fetchone()
    if row is None:
        return None
    schema = int(row[0])
    if schema != _SCHEMA_VERSION:
        return (schema, "")
    row = conn.execute(
        "SELECT source_fingerprint FROM search_meta WHERE id = 1"
    ).fetchone()
    return (schema, str(row[0])) if row is not None else None


def _artist_of(artists_json: str | None) -> str:
    if not artists_json:
        return ""
    try:
        decoded = json.loads(artists_json)
    except (json.JSONDecodeError, TypeError):
        return ""
    if isinstance(decoded, list):
        return ", ".join(str(a) for a in decoded if a)
    if isinstance(decoded, str):
        return decoded
    return ""


def _eav_text(raw_value_json: str | None) -> str:
    if raw_value_json is None:
        return ""
    try:
        value = json.loads(raw_value_json)
    except (json.JSONDecodeError, TypeError):
        return str(raw_value_json)
    if isinstance(value, list):
        return " ".join(str(v) for v in value)
    if value is None:
        return ""
    return str(value)


def _read_source(
    state_db_path: Path,
) -> tuple[list[sqlite3.Row], dict[str, dict[str, str]]]:
    state = sqlite3.connect(f"file:{state_db_path}?mode=ro", uri=True)
    state.row_factory = sqlite3.Row
    try:
        # One snapshot for both reads: tracks and their fields must agree.
        state.execute("BEGIN")
        modern_schema = has_soft_deletes(state, "tracks")
        if modern_schema:
            tracks_sql = (
                "SELECT stable_id, title, artists_json, album FROM tracks "
                "WHERE deleted_at IS NULL"
            )
        else:
            tracks_sql = "SELECT stable_id, title, artists_json, album FROM tracks"
        tracks = state.execute(tracks_sql).fetchall()
        stable_ids = [str(row["stable_id"]) for row in tracks]
        effective = _has_view(state, "track_effective")
        eav = _read_eav(state, effective)
        if modern_schema:
            row_genres = genre_display.read_for_rows(state, stable_ids)
            genre_fields = library_tags.field_genres(state, stable_ids)
            rekordbox = library_tags.rekordbox_genres(
                state, stable_ids, rb_config.MASTER_PLAIN_DB
            )
            for stable_id in stable_ids:
                user_genre, imported = genre_fields.get(stable_id, (None, None))
                library_genre = rekordbox.get(stable_id) or imported
                chosen = row_genres.chosen(
                    stable_id,
                    user_genre=user_genre,
                    library_genre=library_genre,
                )
                eav.setdefault(stable_id, {})["genre"] = chosen.genre if chosen is not None else ""
        else:
            for row in state.execute(
                "SELECT stable_id, value_json FROM track_fields WHERE field_name = 'genre'"
            ):
                eav.setdefault(row["stable_id"], {})["genre"] = row["value_json"]
        if effective:
            _overlay_user_values(state, eav)
    finally:
        state.close()
    return tracks, eav


def _read_eav(state: sqlite3.Connection, effective: bool) -> dict[str, dict[str, str]]:
    """The EAV text fields: through track_effective (issue #7880), whose user
    value comes first, or track_fields on a pre-v33 state.db with no view."""
    placeholders = ",".join("?" * len(_EAV_FIELDS))
    source = "track_effective" if effective else "track_fields"
    eav: dict[str, dict[str, str]] = {}
    for row in state.execute(
        f"SELECT stable_id, field_name, value_json FROM {source} WHERE field_name IN ({placeholders})",
        _EAV_FIELDS,
    ):
        eav.setdefault(row["stable_id"], {})[row["field_name"]] = row["value_json"]
    return eav


def _overlay_user_values(state: sqlite3.Connection, eav: dict[str, dict[str, str]]) -> None:
    """Put the user's own title, artist and genre over the stored ones."""
    for row in state.execute(
        "SELECT stable_id, field_name, value_json FROM track_effective "
        "WHERE origin = 'user' AND field_name IN ('title', 'artist', 'genre')"
    ):
        value = row["value_json"]
        eav.setdefault(row["stable_id"], {})[row["field_name"]] = (
            _eav_text(value) if row["field_name"] == "genre" else value
        )


def _has_view(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = ?", (name,)
    ).fetchone() is not None


def _rebuild(conn: sqlite3.Connection, state_db_path: Path) -> None:
    # Each attempt fingerprints, then reads in one transaction. A quiet source
    # settles at once (the retry absorbs the read itself touching the WAL). A
    # source that a background job keeps writing never settles: the index is
    # then labelled with the fingerprint taken BEFORE the last read, so it is
    # at worst labelled older than its content and the next search rebuilds.
    # It never labels stale content as current, and it never refuses a search.
    for _ in range(_SOURCE_READ_ATTEMPTS):
        file_fingerprint = _source_fingerprint(state_db_path)
        source_label = _source_label(file_fingerprint, _content_fingerprint(state_db_path))
        tracks, eav = _read_source(state_db_path)
        if _source_fingerprint(state_db_path) == file_fingerprint:
            break

    try:
        conn.execute("DROP TABLE IF EXISTS tracks_fts")
        conn.execute("DROP TABLE IF EXISTS search_meta")
        conn.execute(
            "CREATE VIRTUAL TABLE tracks_fts USING fts5("
            "stable_id UNINDEXED, title, artist, album, genre, comments, notes, tags, label, "
            "tokenize='unicode61 remove_diacritics 2')"
        )
        conn.execute(
            "CREATE TABLE search_meta ("
            "id INTEGER PRIMARY KEY, schema INTEGER NOT NULL, "
            "source_fingerprint TEXT NOT NULL"
            ")"
        )
        rows = [
            (
                r["stable_id"],
                _eav_text(eav.get(r["stable_id"], {}).get("title")) or r["title"] or "",
                _artist_of(eav.get(r["stable_id"], {}).get("artist") or r["artists_json"]),
                r["album"] or "",
                _eav_text(eav.get(r["stable_id"], {}).get("genre")),
                _eav_text(eav.get(r["stable_id"], {}).get("comments")),
                _eav_text(eav.get(r["stable_id"], {}).get("notes")),
                _eav_text(eav.get(r["stable_id"], {}).get("tags")),
                _eav_text(eav.get(r["stable_id"], {}).get("label")),
            )
            for r in tracks
        ]
        conn.executemany(
            "INSERT INTO tracks_fts(stable_id, title, artist, album, genre, comments, notes, tags, label) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute(
            "INSERT INTO search_meta(id, schema, source_fingerprint) VALUES (1, ?, ?)",
            (_SCHEMA_VERSION, source_label),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def ensure_index(state_db_path: Path, index_db_path: Path | None = None) -> Path:
    """Build/refresh the FTS index for ``state_db_path``; return its path.

    Raises :class:`SearchIndexUnavailable` if ``state_db_path`` does not
    exist -- there is nothing to derive an index from.
    """
    conn: sqlite3.Connection | None = None
    try:
        if not state_db_path.exists():
            raise SearchIndexUnavailable(f"state.db not found at {state_db_path}")
        target = index_db_path or index_path_for(state_db_path)
        file_fingerprint = _source_fingerprint(state_db_path)
        conn = _open_index(target)
        if _label_parts(_current_meta(conn))[0] == file_fingerprint:
            return target

        conn.execute("BEGIN IMMEDIATE")
        try:
            # File part first, content second: a write landing between them
            # leaves the label's file part older, so the next search re-checks.
            file_fingerprint = _source_fingerprint(state_db_path)
            content_fingerprint = _content_fingerprint(state_db_path)
            stored_file, stored_content = _label_parts(_current_meta(conn))
            if stored_file == file_fingerprint:
                conn.rollback()
                return target
            if content_fingerprint is not None and stored_content == content_fingerprint:
                # The file moved but no indexed content did: relabel, no re-ingest.
                conn.execute(
                    "UPDATE search_meta SET source_fingerprint = ? WHERE id = 1",
                    (_source_label(file_fingerprint, content_fingerprint),),
                )
                conn.commit()
                return target
            _rebuild(conn, state_db_path)
        except Exception:
            conn.rollback()
            raise
    except (OSError, sqlite3.Error) as exc:
        raise SearchIndexUnavailable(
            f"search index unavailable for {state_db_path}: {exc}"
        ) from exc
    finally:
        if conn is not None:
            conn.close()
    return target


def search(
    state_db_path: Path,
    query: str,
    *,
    limit: int,
    offset: int = 0,
    index_db_path: Path | None = None,
) -> tuple[list[tuple[str, str]], int]:
    """Return ``([(stable_id, match_context), ...], total_matches)``, bm25-ranked.

    ``match_context`` is an FTS5 ``snippet()`` excerpt of whichever indexed
    column matched. Empty/whitespace-only queries short-circuit to
    ``([], 0)`` without touching the index (empty is the real "no query"
    state, not a "match everything" wildcard).
    """
    fts_query = build_fts_query(query)
    if fts_query is None:
        return [], 0
    target = ensure_index(state_db_path, index_db_path)
    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    try:
        try:
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM tracks_fts WHERE tracks_fts MATCH ?",
                    (fts_query,),
                ).fetchone()[0]
            )
            rows = conn.execute(
                "SELECT stable_id, "
                "snippet(tracks_fts, -1, '', '', ' ... ', 10) AS context "
                "FROM tracks_fts WHERE tracks_fts MATCH ? "
                "ORDER BY bm25(tracks_fts, 10.0, 5.0, 3.0, 2.0, 2.0, 1.0, 1.0, 1.0, 2.0) "
                "LIMIT ? OFFSET ?",
                (fts_query, limit, offset),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if is_sqlite_busy(exc):
                raise
            raise SearchQueryError(str(exc)) from exc
    finally:
        conn.close()
    return [(r[0], r[1]) for r in rows], total


def search_metadata_hits(
    state_db_path: Path,
    query: str,
    *,
    cap: int,
    index_db_path: Path | None = None,
) -> tuple[list[MetadataHit], int]:
    """Return up to ``cap`` metadata FTS hits with title/artist for banding."""
    fts_query = build_fts_query(query)
    if fts_query is None or cap <= 0:
        return [], 0
    target = ensure_index(state_db_path, index_db_path)
    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True)
    try:
        try:
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM tracks_fts WHERE tracks_fts MATCH ?",
                    (fts_query,),
                ).fetchone()[0]
            )
            rows = conn.execute(
                "SELECT stable_id, title, artist, "
                "snippet(tracks_fts, -1, '', '', ' ... ', 10) AS context "
                "FROM tracks_fts WHERE tracks_fts MATCH ? "
                "ORDER BY bm25(tracks_fts, 10.0, 5.0, 3.0, 2.0, 1.0, 1.0, 1.0) "
                "LIMIT ?",
                (fts_query, cap),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if is_sqlite_busy(exc):
                raise
            raise SearchQueryError(str(exc)) from exc
    finally:
        conn.close()
    hits = [
        MetadataHit(
            stable_id=str(row[0]),
            title=str(row[1] or ""),
            artist=str(row[2] or ""),
            match_context=str(row[3]),
        )
        for row in rows
    ]
    return hits, total


__all__ = [
    "MetadataHit",
    "SearchIndexUnavailable",
    "SearchQueryError",
    "build_fts_query",
    "ensure_index",
    "index_path_for",
    "search",
    "search_metadata_hits",
]
