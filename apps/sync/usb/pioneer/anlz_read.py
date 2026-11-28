"""ANLZ (``USBANLZ/``) readers for a Pioneer USB export.

Split out of :mod:`apps.sync.usb.pioneer.reader`, which re-exports every name
here, so callers keep importing them from the reader. Read-only: nothing here
writes to the stick.
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from typing import Any

# The reader's logger name, kept so log routing is unchanged by the split.
log = logging.getLogger("apps.sync.usb.pioneer.reader")

# ---------------------------------------------------------------------------
# ANLZ helpers
# ---------------------------------------------------------------------------


def _anlz_summary(anlz_root: Path) -> dict[str, Any]:
    """Walk ``USBANLZ/`` and summarize tag coverage.

    Returns ``{"total_dirs": N, "tag_counts": {"PQTZ": K, ...},
    "dirs_by_track": {track_id_hex: paths}}``.
    ``track_id_hex`` is the parent directory name (8-char uppercase hex)
    — this matches ``TrackRow.analyze_path``'s trailing component after
    stripping the ``/PIONEER/USBANLZ/P0xx/`` prefix.
    """
    if not anlz_root.exists():
        return {"total_dirs": 0, "tag_counts": {}, "dirs_by_track": {}}
    # Imported here, not at module top: the Play from USB routes import this
    # module (through stick_library) while create_app builds them, and the
    # app must boot with pyrekordbox absent (STANDALONE-01). Outside the try
    # below, so a missing package fails the walk instead of every .DAT.
    from pyrekordbox.anlz import AnlzFile, walk_anlz_paths

    tag_counts: Counter[str] = Counter()
    dirs_by_track: dict[str, dict[str, str]] = {}
    total = 0
    for root, paths in walk_anlz_paths(anlz_root):
        total += 1
        key = Path(root).name  # e.g. "000252A0"
        dirs_by_track[key] = {ext: str(p.relative_to(anlz_root.parent)) for ext, p in paths.items()}
        # Peek at .DAT tag types (cheap, parses header + tag headers).
        dat = paths.get("DAT")
        if dat is not None:
            try:
                f = AnlzFile.parse_file(dat)
                for t in f.tag_types:
                    tag_counts[t] += 1
            except Exception as exc:  # pragma: no cover - defensive
                log.warning("failed to parse %s: %s", dat, exc)
    return {
        "total_dirs": total,
        "tag_counts": dict(tag_counts),
        "dirs_by_track": dirs_by_track,
    }


def read_anlz_dir(anlz_dir: Path) -> dict[str, Any]:
    """Parse a single ANLZ directory into a summary dict.

    Used by the ``--validate`` path and by focused tests. Returns:

    .. code-block:: python

        {
            "path": "relative/path",
            "tag_types": ["PPTH", "PVBR", "PQTZ", "PWAV", "PWV2", "PCOB", "PCOB"],
            "beat_grid": [{"beat": 1, "bpm": 128.0, "time_ms": 336}, ...],
            "cue_points": [{"type": "hotcue", "hot_cue": 1, "time_ms": 336,
                            "label": None, "color_id": None}, ...],
        }

    Only ``.DAT`` is parsed (beat grid + basic cues). ``.EXT`` / ``.2EX``
    carry extended waveforms and colour cue labels that we don't surface
    in Prototype A.
    """
    from pyrekordbox.anlz import AnlzFile  # lazy for STANDALONE-01; see _anlz_summary

    dat = anlz_dir / "ANLZ0000.DAT"
    if not dat.exists():
        raise FileNotFoundError(f"ANLZ0000.DAT not found under {anlz_dir}")

    f = AnlzFile.parse_file(dat)
    # Beat grid — PQTZ.
    beats: list[dict[str, Any]] = []
    pqtz = f.get_tag("PQTZ")
    if pqtz is not None and hasattr(pqtz.content, "entries"):
        for entry in pqtz.content.entries:
            beats.append(
                {
                    # entry.beat is 1..4 (beat within the 4-beat bar),
                    # not a cumulative beat index.
                    "beat": int(entry.beat),
                    # tempo is BPM × 100
                    "bpm": float(entry.tempo) / 100.0,
                    "time_ms": int(entry.time),
                }
            )

    # Cues — PCOB (one per cue_type: hotcue, memory).
    cues: list[dict[str, Any]] = []
    for pcob in f.getall_tags("PCOB"):
        c = pcob.content
        cue_type = str(c.cue_type)
        for entry in c.entries:
            cues.append(
                {
                    "type": cue_type,
                    "entry_type": str(entry.type),
                    "hot_cue": int(entry.hot_cue),
                    "time_ms": int(entry.time),
                    "loop_time_ms": (int(entry.loop_time) if entry.loop_time != 0xFFFFFFFF else None),
                    "label": None,  # stored in .EXT PCO2, out of scope
                    "color_id": None,
                }
            )

    return {
        "path": str(anlz_dir),
        "tag_types": list(f.tag_types),
        "beat_grid": beats,
        "cue_points": cues,
    }


def grid_summary_from_anlz(anlz_dir: Path) -> dict[str, Any] | None:
    """Return ``{beat_count, first_bpm, first_time_ms}`` or ``None`` if no PQTZ."""
    try:
        parsed = read_anlz_dir(anlz_dir)
    except (FileNotFoundError, OSError):
        return None
    beats = parsed.get("beat_grid") or []
    if not beats:
        return None
    first = beats[0]
    return {
        "beat_count": len(beats),
        "first_bpm": float(first["bpm"]),
        "first_time_ms": int(first["time_ms"]),
    }
