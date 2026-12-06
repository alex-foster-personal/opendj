"""CLI: ``python -m apps.sync.usb.pioneer <subcommand>``.

Subcommands
-----------

``read <path>``
    Dump the full :func:`read_usb_export` output as pretty JSON to stdout.

    ``--validate`` / ``-v``
        Also run :func:`validate_invariants` and include a
        ``validation`` key in the output with ``errors`` / ``ok`` fields.
        Exit code is ``0`` on success, ``2`` if any invariant fails.

``agent-export --playlist NAME --usb PATH [--dry-run | --live]``
    Prototype C: run the Claude Sonnet computer-use agent to drive
    Rekordbox 7's export flow. ``--dry-run`` (default) walks through
    the flow but skips the final Export click. ``--live`` actually
    triggers the USB write. Traces are written to
    ``apps/sync/usb/pioneer/traces/<timestamp>/``.

``write --template PATH --output PATH [--playlist NAME:ID,...]
        [--track ID:FIELD=VALUE,...] [--apply]``
    Prototype B: copy an existing Rekordbox-produced OneLibrary
    (``exportLibrary.db``) to ``--output`` and overlay zero or more
    new playlists + track metadata updates through our own SQLCipher
    handle. Defaults to dry-run (plan only). Pass ``--apply`` to
    invoke the writer. See :mod:`apps.sync.usb.pioneer.writer_onelibrary`
    for the capability matrix + safety guards.

``write-pdb --target DIR --spec PATH``
    Write ``PIONEER/rekordbox/export.pdb`` from a JSON spec (issue #10031).
    Prints ``pdb_path``, ``bytes``, and ``tracks`` on success; errors go to
    stderr as JSON and exit 1.

``anlz-ext --input TRACK.json [--output PATH]``
    Encode ``ANLZ0000.EXT`` from a JSON spec (USBEXP-10746): duration, beat grid,
    hot and memory cues, tri-band detail columns and optional phrases. Default
    prints a dry-run summary (column count, byte length, sha256); ``--output``
    also writes the bytes.

``artwork --target DIR --track STABLE_ID[=COVER_PATH] ... [--apply] [--online] [--no-library]``
    The classic export's artwork step without the UI (USBEXP-10048): plan
    the ``PIONEER/Artwork/<nnnnn>/a<id>.jpg`` + ``a<id>_m.jpg`` files and the
    pdb artwork table. ``=COVER_PATH`` supplies a cover file; any other track
    reads the library's artwork store, or has none with ``--no-library``.
    Dry-run (default) prints the plan as JSON and writes nothing; ``--apply``
    writes the files then re-hashes them (read-back). Refusals print
    ``{"error", "message"}`` to stderr and exit 1; a bad ``--track`` exits 2.
    The HTTP route and ``opendj`` CLI for the whole export come with #10042.

Requirement: CAT-06.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from apps.shared.rekordbox_writeback import require_writeback_enabled

from .anlz_writer import BeatInput, CueInput, PhraseInput, TrackAnalysisInput, build_ext
from .artwork_export import (
    ArtworkExportError,
    ArtworkSource,
    file_source,
    library_artwork_source,
    plan_artwork,
    verify_artwork,
    write_artwork,
)
from .classic_export import (
    ClassicExportError,
    ClassicPlan,
    ClassicPlaylistInput,
    ClassicTrackInput,
    apply_classic_export,
    plan_classic_export,
    readback_classic_export,
)
from .pdb_writer import PdbWriterError, pdb_export_from_dict, write_export_pdb
from .reader import read_usb_export, validate_invariants


def _cmd_read(args: argparse.Namespace) -> int:
    data = read_usb_export(Path(args.path))
    if args.validate:
        errors = validate_invariants(data)
        data["validation"] = {"ok": not errors, "errors": errors}
    json.dump(data, sys.stdout, indent=2, sort_keys=False, default=str)
    sys.stdout.write("\n")
    if args.validate and data["validation"]["errors"]:
        return 2
    return 0


# -----------------------------------------------------------------------
# ``write`` subcommand (Prototype B: OneLibrary overlay writer).
# -----------------------------------------------------------------------

_WRITE_TRACK_FIELDS = {"title", "rating", "bpmx100", "dj_comment", "color_id"}


def _parse_playlist_spec(raw: str) -> tuple[str, list[int]]:
    """Parse a ``NAME:ID,ID,ID`` spec into ``(name, [int, ...])``.

    Raises :class:`ValueError` with a human-readable message on bad
    input. The name is allowed to contain ``:`` characters as long as
    the rightmost ``:`` splits name from the id list.
    """
    if ":" not in raw:
        raise ValueError(f"playlist spec must contain ':' separating NAME from IDs: {raw!r}")
    name, _, ids_part = raw.rpartition(":")
    name = name.strip()
    if not name:
        raise ValueError(f"playlist name is empty in spec: {raw!r}")
    ids_part = ids_part.strip()
    if not ids_part:
        return name, []
    try:
        ids = [int(x.strip()) for x in ids_part.split(",") if x.strip()]
    except ValueError as exc:
        raise ValueError(f"playlist track ids must be integers: {raw!r} ({exc})") from exc
    return name, ids


def _parse_track_spec(raw: str) -> tuple[int, dict[str, Any]]:
    """Parse a ``ID:FIELD=VALUE,FIELD=VALUE`` spec.

    ``rating``, ``bpmx100``, and ``color_id`` are coerced to ``int``;
    every other whitelisted field stays as ``str``. Unknown fields
    raise :class:`ValueError`.
    """
    if ":" not in raw:
        raise ValueError(f"track spec must contain ':' separating ID from FIELD=VALUE list: {raw!r}")
    id_part, _, rest = raw.partition(":")
    try:
        track_id = int(id_part.strip())
    except ValueError as exc:
        raise ValueError(f"track id must be an integer in spec: {raw!r} ({exc})") from exc
    overlay: dict[str, Any] = {}
    for chunk in rest.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise ValueError(f"track field must be FIELD=VALUE: {chunk!r} (in {raw!r})")
        field, _, value = chunk.partition("=")
        field = field.strip()
        value = value.strip()
        if field not in _WRITE_TRACK_FIELDS:
            raise ValueError(f"unknown track field {field!r}; expected one of {sorted(_WRITE_TRACK_FIELDS)}")
        if field in {"rating", "bpmx100", "color_id"}:
            try:
                overlay[field] = int(value)
            except ValueError as exc:
                raise ValueError(f"track field {field!r} must be an integer: {value!r} ({exc})") from exc
        else:
            overlay[field] = value
    return track_id, overlay


def _cmd_write(args: argparse.Namespace) -> int:
    # Lazy import: writer_onelibrary pulls in sqlcipher3, a compiled wheel
    # that is not always installed on every dev host. Parsing + --help must
    # still work without it.
    try:
        playlist_specs = [_parse_playlist_spec(p) for p in (args.playlist or [])]
        track_specs = [_parse_track_spec(t) for t in (args.track or [])]
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    template = Path(args.template).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()

    plan = {
        "mode": "apply" if args.apply else "dry-run",
        "template": str(template),
        "output": str(output),
        "playlists": [{"name": name, "track_ids": ids} for name, ids in playlist_specs],
        "track_updates": [{"id": tid, "overlay": overlay} for tid, overlay in track_specs],
    }

    if not args.apply:
        json.dump(plan, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return 0

    # Apply path: import the writer lazily.
    require_writeback_enabled("module.sync.usb.pioneer.cli_write")
    try:
        from .writer_onelibrary import (
            OneLibraryWriteError,
            PlaylistSpec,
            TrackUpdate,
            write_onelibrary,
        )
    except Exception as exc:  # noqa: BLE001
        print(
            f"error: writer_onelibrary import failed ({exc}); "
            "install the repository dependencies (sqlcipher3 via pyrekordbox).",
            file=sys.stderr,
        )
        return 4

    playlists = [PlaylistSpec(name=name, track_ids=tuple(ids)) for name, ids in playlist_specs]
    track_updates = []
    for tid, overlay in track_specs:
        kwargs: dict[str, Any] = {"id": tid}
        for field, value in overlay.items():
            kwargs[field] = value
        track_updates.append(TrackUpdate(**kwargs))

    try:
        result = write_onelibrary(
            template_path=template,
            output_path=output,
            track_updates=track_updates,
            playlists=playlists,
            overwrite=args.overwrite,
        )
    except OneLibraryWriteError as exc:
        print(f"error: OneLibrary write failed: {exc}", file=sys.stderr)
        return 4

    summary = {
        "mode": "apply",
        "output_path": str(result.output_path),
        "tracks_updated": result.tracks_updated,
        "playlists_written": result.playlists_written,
        "playlist_ids": list(result.playlist_ids),
        "output_size_bytes": result.output_size_bytes,
        "backend": result.backend,
    }
    json.dump(summary, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0


def _cmd_diff_matrix(args: argparse.Namespace) -> int:
    """Run the structural diff matrix across all discoverable fixtures.

    Writes a markdown matrix (to ``--markdown`` or stdout) and an
    optional JSON file (``--json``). Exit code is ``0`` when every
    available fixture's rows are OK or skipped, and ``2`` when any
    fixture shows an unexpected divergence (so this can drop into CI
    directly). ``error`` rows also map to exit code ``2`` because they
    indicate a fixture the user expected to diff but couldn't.
    """
    from .differ import (
        render_matrix_json,
        render_matrix_markdown,
        run_matrix,
    )

    rows = run_matrix(
        fixture_glob=args.fixture_glob,
        include_overlay=not args.no_overlay,
    )
    md = render_matrix_markdown(rows)
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(md, encoding="utf-8")
        print(f"[i] Wrote {args.markdown}", file=sys.stderr)
    else:
        sys.stdout.write(md)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(render_matrix_json(rows), encoding="utf-8")
        print(f"[i] Wrote {args.json}", file=sys.stderr)

    bad = [r for r in rows if r.status not in ("ok", "skipped") or r.verdict == "unexpected_divergence"]
    return 2 if bad else 0


def _cmd_agent_export(args: argparse.Namespace) -> int:
    # Gated whole, not just --live: this subcommand drives the REAL rekordbox
    # GUI with synthetic clicks, and a mis-click in a dry run can still mutate
    # the library. One-way import mode refuses to operate rekordbox at all.
    require_writeback_enabled("module.sync.usb.pioneer.agent_export")
    # Lazy import: the agent module pulls in anthropic + Quartz which
    # are not needed for the read subcommand.
    from .agent import AgentConfig, run_export_agent

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    cfg = AgentConfig(
        playlist=args.playlist,
        usb_path=args.usb,
        dry_run=not args.live,
        max_steps=args.max_steps,
    )

    print(f"→ Playlist:  {cfg.playlist!r}", file=sys.stderr)
    print(f"→ USB:       {cfg.usb_path!r}", file=sys.stderr)
    print(f"→ Mode:      {'LIVE' if args.live else 'dry-run'}", file=sys.stderr)
    print(f"→ Max steps: {cfg.max_steps}", file=sys.stderr)

    # Opt-in quit-after (MDT_RB_QUIT_AFTER=1): Rekordbox idles at
    # multi-GB RSS, so close it once the export is confirmed done.
    # Default OFF (no hidden defaults); strict parse (fail fast).
    quit_after_raw = os.environ.get("MDT_RB_QUIT_AFTER", "0")
    if quit_after_raw not in {"0", "1"}:
        raise SystemExit(f"MDT_RB_QUIT_AFTER must be '0' or '1', got {quit_after_raw!r}")
    quit_after = quit_after_raw == "1"

    result = run_export_agent(cfg)

    summary = {
        "success": result.success,
        "model": result.model,
        "steps": result.steps,
        "stop_reason": result.stop_reason,
        "trace_root": str(result.trace_root),
        "usage_in_tokens": result.usage_in_tokens,
        "usage_out_tokens": result.usage_out_tokens,
        "estimated_cost_usd": round(result.estimated_cost_usd, 4),
        "final_text": result.final_text,
        "actions": result.action_summaries,
    }
    if quit_after:
        if result.success:
            from .agent_actuator import quit_app

            quit_ok = quit_app("rekordbox")
            summary["quit_after"] = quit_ok
            print(
                "→ Quit-after: rekordbox closed"
                if quit_ok
                else "→ Quit-after: [WARN] rekordbox still running after "
                "20s (export dialog may be up) - close it manually",
                file=sys.stderr,
            )
        else:
            summary["quit_after"] = False
            print(
                "→ Quit-after skipped: export did not succeed, leaving rekordbox open for inspection",
                file=sys.stderr,
            )
    json.dump(summary, sys.stdout, indent=2, default=str)
    sys.stdout.write("\n")
    return 0 if result.success else 1


# -----------------------------------------------------------------------
# ``write-pdb`` subcommand (USBEXP / issue #10031).
# -----------------------------------------------------------------------


def _cmd_write_pdb(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    try:
        payload = json.loads(spec_path.read_text(encoding="utf-8"))
        export = pdb_export_from_dict(payload)
        pdb_path = write_export_pdb(Path(args.target), export)
    except (OSError, json.JSONDecodeError, PdbWriterError, KeyError, TypeError, ValueError) as exc:
        json.dump({"error": type(exc).__name__, "message": str(exc)}, sys.stderr)
        sys.stderr.write("\n")
        return 1
    json.dump(
        {
            "pdb_path": str(pdb_path),
            "bytes": pdb_path.stat().st_size,
            "tracks": len(export.tracks),
        },
        sys.stdout,
    )
    sys.stdout.write("\n")
    return 0


# -----------------------------------------------------------------------
# ``classic`` subcommands (classic device export to a directory).
# -----------------------------------------------------------------------


def _load_classic_plan(path: Path) -> ClassicPlan:
    return ClassicPlan.from_payload(json.loads(path.read_text(encoding="utf-8")))


def _cmd_classic_plan(args: argparse.Namespace) -> int:
    tracks = [
        ClassicTrackInput(
            source_path=Path(t["source"]).expanduser().resolve(),
            title=t["title"],
            artist=t["artist"],
            album=t["album"],
            bpm=float(t["bpm"]),
            key_name=t["key"],
        )
        for t in json.loads(args.tracks)
    ]
    playlists = [
        ClassicPlaylistInput(name=p["name"], pdb_track_ids=tuple(p["track_ids"])) for p in json.loads(args.playlists)
    ]
    try:
        plan = plan_classic_export(tracks, playlists)
    except ClassicExportError as exc:
        json.dump({"error": exc.code, "message": exc.message}, sys.stderr)
        sys.stderr.write("\n")
        return 1
    json.dump(plan.to_payload(), sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def _cmd_classic_apply(args: argparse.Namespace) -> int:
    plan = _load_classic_plan(Path(args.plan))
    target = Path(args.target).expanduser().resolve()
    try:
        result = apply_classic_export(plan, target)
    except ClassicExportError as exc:
        json.dump({"error": exc.code, "message": exc.message}, sys.stderr)
        sys.stderr.write("\n")
        return 1
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def _cmd_classic_readback(args: argparse.Namespace) -> int:
    plan = _load_classic_plan(Path(args.plan))
    target = Path(args.target).expanduser().resolve()
    result = readback_classic_export(plan, target)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result.get("verified") else 1


# -----------------------------------------------------------------------
# ``artwork`` subcommand (USBEXP-10048).
# -----------------------------------------------------------------------


def _parse_artwork_tracks(specs: list[str]) -> tuple[list[str], dict[str, Path]]:
    stable_ids: list[str] = []
    covers: dict[str, Path] = {}
    for spec in specs:
        sid, sep, cover = spec.partition("=")
        if not sid or (sep and not cover):
            raise ValueError(f"bad --track {spec!r}: expected STABLE_ID or STABLE_ID=COVER_PATH")
        stable_ids.append(sid)
        if sep:
            covers[sid] = Path(cover)
    return stable_ids, covers


def _artwork_source(covers: dict[str, Path], library: ArtworkSource | None) -> ArtworkSource:
    explicit = file_source(covers)

    def source(stable_id: str) -> bytes | None:
        if stable_id in covers:
            return explicit(stable_id)
        if library is not None:
            return library(stable_id)
        return None

    return source


def _cmd_artwork(args: argparse.Namespace) -> int:
    try:
        stable_ids, covers = _parse_artwork_tracks(args.track)
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    library = None if args.no_library else library_artwork_source(online=args.online)
    target = Path(args.target)
    try:
        plan = plan_artwork(stable_ids, _artwork_source(covers, library))
        if not args.apply:
            json.dump({"dry_run": True, **plan.to_payload()}, sys.stdout, indent=2)
            sys.stdout.write("\n")
            return 0
        files = write_artwork(plan, target)
        verify_artwork(plan, target)
    except ArtworkExportError as exc:
        json.dump({"error": exc.code, "message": exc.message}, sys.stderr)
        sys.stderr.write("\n")
        return 1
    result = {
        "verified": True,
        "files": files,
        "pdb_table": {str(k): v for k, v in plan.pdb_table().items()},
        "track_artwork_ids": dict(plan.track_artwork_ids),
    }
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


def _cue_input(raw: dict[str, Any]) -> CueInput:
    return CueInput(
        str(raw["kind"]),
        int(raw["pad"]),
        int(raw["position_ms"]),
        comment=raw.get("comment"),
        color=raw.get("color"),
        loop_end_ms=raw.get("loop_end_ms"),
    )


def _track_from_json(data: dict[str, Any]) -> TrackAnalysisInput:
    beats = tuple(BeatInput(int(b["beat_in_bar"]), float(b["bpm"]), int(b["time_ms"])) for b in data["beats"])
    hot = tuple(_cue_input(c) for c in data.get("hot_cues", ()))
    mem = tuple(_cue_input(c) for c in data.get("memory_cues", ()))
    phrases = data.get("phrases")
    phrase_models = None
    if phrases is not None:
        phrase_models = tuple(PhraseInput(int(p["start_beat"]), int(p["kind"])) for p in phrases)
    # Keywords, not positions: TrackAnalysisInput starts with beats, then cues, path and waveform.
    return TrackAnalysisInput(
        duration_s=float(data["duration_s"]),
        beats=beats,
        hot_cues=hot,
        memory_cues=mem,
        detail_low=tuple(int(x) for x in data["detail_low"]),
        detail_mid=tuple(int(x) for x in data["detail_mid"]),
        detail_high=tuple(int(x) for x in data["detail_high"]),
        phrases=phrase_models,
        phrase_end_beat=int(data.get("phrase_end_beat", 0)),
        phrase_mood=int(data.get("phrase_mood", 1)),
    )


def _cmd_anlz_ext(args: argparse.Namespace) -> int:
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    try:
        track = _track_from_json(payload)
        ext = build_ext(track)
    except (KeyError, TypeError, ValueError) as exc:
        json.dump({"error": "anlz_ext_invalid", "message": str(exc)}, sys.stderr)
        sys.stderr.write("\n")
        return 1
    columns = round(track.duration_s * 150)
    json.dump(
        {
            "columns": columns,
            "bytes": len(ext),
            "sha256": hashlib.sha256(ext).hexdigest(),
            "dry_run": True,
        },
        sys.stdout,
        indent=2,
    )
    sys.stdout.write("\n")
    if args.output is not None:
        Path(args.output).write_bytes(ext)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m apps.sync.usb.pioneer",
        description="Pioneer USB export reader + export agent (CAT-06).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    read = sub.add_parser("read", help="Dump a USB export as JSON.")
    read.add_argument("path", help="Path to /PIONEER or its parent.")
    read.add_argument(
        "--validate",
        "-v",
        action="store_true",
        help="Run invariant checks and include a 'validation' key in the output.",
    )
    read.set_defaults(func=_cmd_read)

    write = sub.add_parser(
        "write",
        help=("Overlay playlists + track updates on a OneLibrary template (Prototype B; requires sqlcipher3)."),
        description=(
            "Copy a Rekordbox-produced exportLibrary.db template to "
            "--output and overlay zero or more new playlists + track "
            "metadata updates via our SQLCipher handle. Dry-run by "
            "default; pass --apply to invoke the writer."
        ),
    )
    write.add_argument(
        "--template",
        required=True,
        help="Path to an existing exportLibrary.db OneLibrary template.",
    )
    write.add_argument(
        "--output",
        required=True,
        help="Destination path for the new OneLibrary (must differ from --template).",
    )
    write.add_argument(
        "--playlist",
        action="append",
        default=[],
        metavar="NAME:ID,ID,...",
        help=(
            "Playlist to create in the output DB. Format 'NAME:ID,ID,...' "
            "where IDs are content row primary keys from the template. "
            "Repeatable."
        ),
    )
    write.add_argument(
        "--track",
        action="append",
        default=[],
        metavar="ID:FIELD=VALUE,...",
        help=(
            "Track metadata overlay for an existing content row. "
            "Format 'ID:FIELD=VALUE,FIELD=VALUE'. Known fields: "
            "title, rating, bpmx100, dj_comment, color_id. Repeatable."
        ),
    )
    write.add_argument(
        "--apply",
        action="store_true",
        help="Actually invoke the writer. Default is a dry-run plan to stdout.",
    )
    write.add_argument(
        "--no-overwrite",
        dest="overwrite",
        action="store_false",
        default=True,
        help="Refuse to overwrite --output if it already exists (default: overwrite).",
    )
    write.set_defaults(func=_cmd_write)

    agent = sub.add_parser(
        "agent-export",
        help="Drive Rekordbox 7 export via Claude computer-use agent.",
    )
    agent.add_argument(
        "--playlist",
        required=True,
        help="Name of the Rekordbox playlist to export.",
    )
    agent.add_argument(
        "--usb",
        required=True,
        help="Path of the mounted USB volume (e.g. /Volumes/MAINTAINER).",
    )
    mode = agent.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        dest="live",
        action="store_false",
        default=False,
        help="(default) Walk through the flow but skip the final export click.",
    )
    mode.add_argument(
        "--live",
        dest="live",
        action="store_true",
        help="Allow the agent to actually trigger the export.",
    )
    agent.add_argument(
        "--max-steps",
        type=int,
        default=30,
        help="Hard cap on agent iterations (default 30).",
    )
    agent.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable INFO-level logging.",
    )
    agent.set_defaults(func=_cmd_agent_export)

    diff = sub.add_parser(
        "diff-matrix",
        help=(
            "Run the structural diff matrix across every discoverable "
            "rb-usb-export* fixture (identity + overlay round-trip)."
        ),
        description=(
            "For each fixture under tests/fixtures/ that matches the "
            "--fixture-glob pattern (directory OR .extern marker), "
            "pass the fixture's exportLibrary.db through the OneLibrary "
            "writer (identity passthrough + overlay with one test "
            "playlist) and diff the snapshots. Emits a markdown matrix "
            "and optionally a JSON side-channel. Fixtures whose "
            "external host is unmounted are marked 'skipped' and do "
            "not fail the run."
        ),
    )
    diff.add_argument(
        "--fixture-glob",
        default="rb-usb-export*",
        help="Glob against fixture names (default: %(default)s).",
    )
    diff.add_argument(
        "--markdown",
        type=Path,
        default=None,
        help="Write the markdown matrix here (default: stdout).",
    )
    diff.add_argument(
        "--json",
        type=Path,
        default=None,
        help="Also emit a JSON side-channel matrix at this path.",
    )
    diff.add_argument(
        "--no-overlay",
        action="store_true",
        help="Skip the overlay round-trip; run identity only.",
    )
    diff.set_defaults(func=_cmd_diff_matrix)

    pdb = sub.add_parser(
        "write-pdb",
        help="Write PIONEER/rekordbox/export.pdb from a JSON spec (classic export pdb).",
    )
    pdb.add_argument("--target", required=True, help="USB volume root.")
    pdb.add_argument("--spec", required=True, help="JSON file describing tracks and lookup tables.")
    pdb.set_defaults(func=_cmd_write_pdb)

    classic = sub.add_parser("classic", help="Classic rekordbox export to a directory (plan/apply/readback).")
    classic_sub = classic.add_subparsers(dest="classic_cmd", required=True)

    cl_plan = classic_sub.add_parser("plan", help="Build an export plan.")
    cl_plan.add_argument("--tracks", required=True, help="JSON list of track specs.")
    cl_plan.add_argument("--playlists", required=True, help="JSON list of playlist specs.")
    cl_plan.set_defaults(func=_cmd_classic_plan)

    cl_apply = classic_sub.add_parser("apply", help="Apply a plan to an empty directory.")
    cl_apply.add_argument("--target", required=True, help="Empty directory to receive the export.")
    cl_apply.add_argument("--plan", required=True, help="Plan JSON path from classic plan.")
    cl_apply.set_defaults(func=_cmd_classic_apply)

    cl_readback = classic_sub.add_parser("readback", help="Verify plan receipts on disk.")
    cl_readback.add_argument("--target", required=True, help="Export directory.")
    cl_readback.add_argument("--plan", required=True, help="Plan JSON used for apply.")
    cl_readback.set_defaults(func=_cmd_classic_readback)

    art = sub.add_parser("artwork", help="Plan or write the stick track artwork (USBEXP-10048).")
    art.add_argument("--target", required=True, help="USB volume root.")
    art.add_argument(
        "--track",
        action="append",
        required=True,
        help="STABLE_ID or STABLE_ID=COVER_PATH (repeatable).",
    )
    art.add_argument("--apply", action="store_true", help="Write files and read them back.")
    art.add_argument("--online", action="store_true", help="Allow online cover lookups.")
    art.add_argument(
        "--no-library",
        action="store_true",
        help="Do not read the library; tracks without =COVER_PATH have no artwork.",
    )
    art.set_defaults(func=_cmd_artwork)

    anlz_ext = sub.add_parser("anlz-ext", help="Encode ANLZ0000.EXT from a JSON track spec (USBEXP-10746).")
    anlz_ext.add_argument("--input", required=True, help="JSON file with duration, beats, cues and detail bands.")
    anlz_ext.add_argument("--output", default=None, help="Optional path to write the .EXT bytes.")
    anlz_ext.set_defaults(func=_cmd_anlz_ext)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
