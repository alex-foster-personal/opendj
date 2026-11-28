"""Build one blind calibration session from real try-er renders (TRYER-22).

Usage:
  python -m scripts.bench.tryer_calibration.build_manifest \\
      --live-data-dir <app data dir, read only> --render-dir <scratch dir> --session <name> \\
      [--pairs <fixture>] [--only p01,p11] [--profiles <snapshot dir>]

The live data dir is only READ: profiles come from the running engine (GET), or
with --profiles from saved snapshots (cached_source.py; D10, no app needed),
audio paths and loudness from its state.db opened read-only. Renders go to
a builder-owned child of ``--render-dir`` and that child is deleted after each
pair; any error other than SKIPPABLE_PAIR_ERRORS aborts the build.

Selection rule ``taste-v3`` (``SELECTION_RULE``, recorded in manifest and key):
the session decides TASTE, never by M and never filtered by veto (vetoes and M
are recorded in the hidden key). Style family and cue placement are crossed so
the fit can separate them:
  * factorial: (family A, exit X), (family B, exit X), (family A, exit Y), the
    first such triple in plan_sha256 order (never the try-er's order, which is
    by M, nor its ids, which are numbered in that order), preferring A and B from the core
    lanes (blend, crossfade, filter);
  * fallback (reason recorded per pair): the taste-v1 walk, new family first,
    then new (family, exit bar);
  * plus a low anchor: the first variant with the incoming deck 40 ms late,
    re-mixed from its per-deck outputs after proving they sum to the mix.

Played clips (spec 10 decision 6: 4 bars of context scored, 2 bars played):
each clip is trimmed to the plan's span plus PLAYED_CONTEXT_BARS on each side,
computed from the render layout; the anchor is cut on its source's window.

Output, under ``scripts/bench/tryer_calibration/sessions/<name>/`` (gitignored):
``manifest.json`` (what the page sees: pairs, opaque clip ids, urls),
``key.json`` (hidden: role, family, style, cues, vetoes, M, features) and
``clips/<cid>.flac`` (lossless) with random names, and each clip's per-deck slices at
``clips/<cid>/decks/deck<N>.flac`` (paths in the key's ``decks``) for the open review page's two-deck lanes.

Requirements:
  ✔︎ ✅ 🎯 taste-v3 factorial selection is a pure function of a TryResult and ignores M and vetoes, order included
  ✔︎ ✅ 🎯 played clips are the plan span plus 2 bars each side, anchor on the same window
  ✔︎ ✅ 🎯 layer-2 features only: hygiene factors never enter the key's features
  ✔︎ ✅ 🎯 the anchor is refused unless the deck sum reproduces the mix
  ✔︎ ✅ 🎯 rated clips are bit-exact int16 slices of the 16-bit render; the anchor is never clipped
      (one constant gain, recorded as anchor_gain_db, when it would pass full scale)
  ✔︎ ✅ never writes under the live data dir
Acceptance:
  [if] no family x exit factorial exists [then] the v1 walk is used and the reason recorded per pair
  [if] fewer than 2 candidates differ in family or exit bar [then] the pair is skipped, reason recorded
  [if] the deck sum differs from the mix by more than ANCHOR_MAX_RESIDUAL_DB [then ⛔️] AnchorError
  [if] free disk falls below MIN_FREE_GB [then ⛔️] stop before the next pair
  [if] the session directory already exists [then ⛔️] refuse, never overwrite its key
  [if] zero pairs survive [then ⛔️] exit 1 and no manifest is written
  [if] the kept decks folder has no required deck wav, or extra deck wav beyond the plan [then ⛔️] ClipError before the clip is published
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import secrets
import shutil
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from apps.autodj.http import RENDER_SAMPLE_RATE, build_service
from apps.opendj_cli.dj_service import DjError
from apps.transition_score.contract import SCORER_VERSION
from apps.transition_score.http import try_pair
from scripts.bench.tryer_calibration.build_manifest_anchor import kept_render, render_anchor
from scripts.bench.tryer_calibration.build_manifest_clips import _copy_clip, _copy_decks, _key_entry  # noqa: F401
from scripts.bench.tryer_calibration.build_manifest_config import (  # noqa: F401
    BENCH_ROOT,
    CFG,
    KEPT_RENDERS,
    PCM16_MAX,
    PCM16_SCALE,
    SKIPPABLE_DJ_CODES,
    SKIPPABLE_PAIR_ERRORS,
    SESSIONS_ROOT,
    AnchorError,
    ClipError,
)
from scripts.bench.tryer_calibration.build_manifest_selection import (  # noqa: F401
    SELECTION_RULE,
    layer2_features,
    lull_candidate,
    select_taste_variants,
    style_vocabulary,
)
from scripts.bench.tryer_calibration.build_manifest_source import (  # noqa: F401
    ReadOnlyLiveSource,
    free_gb,
)
from scripts.bench.tryer_calibration.build_manifest_wav import (  # noqa: F401
    read_wav,
    write_wav_pcm16,
)
from scripts.bench.tryer_calibration.build_manifest_anchor import (  # noqa: F401
    anchor_pcm16,
    delayed_anchor,
    decks_dir_of,
    kept_render,
)
from scripts.bench.tryer_calibration.build_manifest_window import (  # noqa: F401
    played_window,
    shared_start_bar,
    trailing_trim_s,
)
from scripts.bench.tryer_calibration.pairs import FIXTURE_PATH, CalibrationPair, load_pairs_verified

_AUTODJ = build_service()

_SESSION_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")


def session_dir_for(name: str) -> Path:
    """The session's directory, strictly beneath SESSIONS_ROOT: a plain name, no separators or '..'."""
    if not _SESSION_NAME.match(name) or ".." in name:
        raise SystemExit(f"[ERROR] --session {name!r} must be a plain name (letters, digits, '.', '_', '-'; no '..')")
    target = (SESSIONS_ROOT / name).resolve()
    if target.parent != SESSIONS_ROOT.resolve():
        raise SystemExit(f"[ERROR] --session {name!r} resolves outside {SESSIONS_ROOT}")
    return target


def build_pair(
    pair: CalibrationPair, source: ReadOnlyLiveSource, render_dir: Path, clips: Path, count: int
) -> tuple[list[str], dict[str, Any]] | str:
    result = try_pair(
        pair.out_id,
        pair.in_id,
        n=CFG.TRY_N,
        context_bars=CFG.CONTEXT_BARS,
        data_dir=render_dir,
        source=source,
        keep_renders_in=render_dir / KEPT_RENDERS,
        autodj=_AUTODJ,
    )
    selection = select_taste_variants(result, count=count)
    if isinstance(selection, str):
        return selection
    lull = lull_candidate(result, selection.variants)
    chosen = [*selection.variants, *([lull] if lull is not None else [])]
    out_p, in_p = source.profile(pair.out_id), source.profile(pair.in_id)
    start_bar = shared_start_bar(result, out_p, in_p)
    features = style_vocabulary([layer2_features(c) for c in chosen])
    design = {
        "design": selection.design,
        "design_reason": selection.reason,
        "candidates_offered": len(result.candidates),
    }
    key: dict[str, Any] = {}
    cids: list[str] = []
    windows: list[tuple[float, float]] = []
    for index, (candidate, feats) in enumerate(zip(chosen, features, strict=True)):
        render_s = len(read_wav(kept_render(candidate))[0]) / RENDER_SAMPLE_RATE
        window = played_window(candidate, out_p, in_p, start_bar, render_s)
        windows.append(window)
        cid = _copy_clip(kept_render(candidate), clips, window)
        role = "lull" if candidate is lull else f"taste{index + 1}"
        key[cid] = {
            **_key_entry(pair, role, candidate, feats),
            **design,
            "played_window_s": list(window),
            "decks": _copy_decks(candidate, clips, cid, window),
        }
        cids.append(cid)
    anchor_cid = secrets.token_hex(6)
    anchor_gain_db = render_anchor(chosen[0], clips / f"{anchor_cid}.flac", windows[0])
    key[anchor_cid] = {
        **_key_entry(pair, "anchor", chosen[0], features[0]),
        **design,
        "played_window_s": list(windows[0]),
        "anchor": f"+{CFG.ANCHOR_DELAY_MS:g} ms incoming, from taste1's decks",
        "anchor_gain_db": anchor_gain_db,
        # The anchor's decks are taste1's, its incoming deck delayed like its mix (before the mix's constant gain).
        "decks": _copy_decks(chosen[0], clips, anchor_cid, windows[0], in_delay_ms=CFG.ANCHOR_DELAY_MS),
    }
    cids.append(anchor_cid)
    return cids, key


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live-data-dir", type=Path, required=True, help="the app's data dir; only read")
    parser.add_argument(
        "--render-dir", type=Path, required=True, help="scratch for each pair's kept renders, deleted after each pair"
    )
    parser.add_argument("--session", required=True, help="session name, e.g. oltf-r0")
    parser.add_argument("--pairs", type=Path, default=FIXTURE_PATH)
    parser.add_argument("--only", help="comma-separated pair ids to build (default: all)")
    parser.add_argument(
        "--profiles",
        type=Path,
        help="read track profiles from saved snapshots here (cached_source snapshot) instead of a running engine",
    )
    return parser.parse_args(argv)


def _validated_paths(args: argparse.Namespace) -> tuple[Path, Path, Path]:
    """(session_dir, live, render_dir), or SystemExit; nothing on disk changes here."""
    session_dir = session_dir_for(args.session)
    if session_dir.exists():
        raise SystemExit(
            f"[ERROR] session {args.session!r} already exists at {session_dir}; its key.json is the only map from its"
            " ratings to clips. Archive or remove it yourself, or pick a new --session name."
        )
    live = args.live_data_dir.resolve()
    render_dir = args.render_dir.resolve()
    if render_dir.is_relative_to(live) or live.is_relative_to(render_dir):
        raise SystemExit(f"[ERROR] --render-dir {render_dir} contains or is inside the live data dir {live}")
    return session_dir, live, render_dir


def _selected_pairs(args: argparse.Namespace) -> tuple[list[CalibrationPair], str]:
    """The pairs to build and the fixture checksum they were verified against."""
    pairs, fixture_sha256 = load_pairs_verified(args.pairs)
    if not args.only:
        return pairs, fixture_sha256
    wanted = set(args.only.split(","))
    unknown = wanted - {p.pair_id for p in pairs}
    if unknown:
        raise SystemExit(f"[ERROR] --only names unknown pairs: {sorted(unknown)}")
    return [p for p in pairs if p.pair_id in wanted], fixture_sha256


def _require_disk(pair: CalibrationPair, *volumes: Path) -> None:
    for volume in volumes:
        if free_gb(volume) < CFG.MIN_FREE_GB:
            raise SystemExit(
                f"[ERROR] {volume}: {free_gb(volume):.1f} GB free, under {CFG.MIN_FREE_GB} GB: stopping before {pair.pair_id}"
            )


def _build_one(
    pair: CalibrationPair, source: ReadOnlyLiveSource, render_dir: Path, clips: Path
) -> tuple[list[str], dict[str, Any]] | str:
    """One pair in a builder-owned render child that is always deleted; never --render-dir itself."""
    pair_render_dir = render_dir / f"tryer-calibration-{pair.pair_id}-{secrets.token_hex(4)}"
    pair_render_dir.mkdir()
    try:
        return build_pair(pair, source, pair_render_dir, clips, CFG.TASTE_VARIANTS)
    except SKIPPABLE_PAIR_ERRORS as exc:  # the pair cannot be mixed or rendered; anything else aborts
        return f"{type(exc).__name__}: {exc}"
    except DjError as exc:
        if exc.code not in SKIPPABLE_DJ_CODES:
            raise
        return f"DjError {exc.code}: {exc}"
    finally:
        shutil.rmtree(pair_render_dir)


def _write_session(
    session_dir: Path,
    args: argparse.Namespace,
    built: list[dict[str, Any]],
    skipped: dict[str, str],
    key: dict[str, Any],
    fixture_sha256: str,
) -> None:
    manifest = {
        "session": args.session,
        "created_at": datetime.now(UTC).isoformat(),
        # The checksum the pairs were verified against at load, never a re-read after an hour of rendering.
        "pairs_fixture_sha256": fixture_sha256,
        "selection_rule": SELECTION_RULE,
        "pairs": built,
        "skipped": skipped,
    }
    manifest_text = json.dumps(manifest, indent=2) + "\n"
    (session_dir / "manifest.json").write_text(manifest_text, encoding="utf-8", newline="\n")
    key_doc = {
        "manifest_sha256": hashlib.sha256(manifest_text.encode()).hexdigest(),
        "selection_rule": SELECTION_RULE,
        "scorer_version": SCORER_VERSION,
        "candidates": key,
    }
    (session_dir / "key.json").write_text(json.dumps(key_doc, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    # Validate every argument before any filesystem change.
    session_dir, live, render_dir = _validated_paths(args)
    pairs, fixture_sha256 = _selected_pairs(args)
    render_dir.mkdir(parents=True, exist_ok=True)
    # Built under a hidden sibling and renamed into place only once manifest.json and key.json are written: a failure
    # anywhere leaves no partial session under the final name, so the same name can be retried.
    staging = session_dir.with_name(f".staging-{session_dir.name}-{uuid.uuid4().hex[:8]}")
    try:
        built = _build_session(args, staging, render_dir, live, pairs, fixture_sha256)
        if built:
            staging.rename(session_dir)  # atomic on one filesystem; refuses an existing target
            print(f"[OK] wrote {(session_dir / 'manifest.json').relative_to(BENCH_ROOT)} and key.json")
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return 0 if built else 1


def _build_session(
    args: argparse.Namespace,
    staging: Path,
    render_dir: Path,
    live: Path,
    pairs: list[CalibrationPair],
    fixture_sha256: str,
) -> bool:
    """Build every pair's clips and the session's manifest and key under ``staging``; whether any pair was built."""
    clips = staging / "clips"
    clips.mkdir(parents=True)
    source = ReadOnlyLiveSource(live, args.profiles)

    built: list[dict[str, Any]] = []
    key: dict[str, Any] = {}
    skipped: dict[str, str] = {}
    for pair in pairs:
        _require_disk(pair, render_dir, staging)
        started = time.perf_counter()
        outcome = _build_one(pair, source, render_dir, clips)
        if isinstance(outcome, str):
            skipped[pair.pair_id] = outcome
            print(f"[WARN] {pair.pair_id} skipped: {outcome}", flush=True)
            continue
        cids, pair_key = outcome
        key.update(pair_key)
        built.append({"pair_id": pair.pair_id, "candidates": [{"cid": c, "url": f"clips/{c}.flac"} for c in cids]})
        print(f"[OK] {pair.pair_id} {len(cids)} clips in {time.perf_counter() - started:.0f} s", flush=True)

    print(f"[{'OK' if built else 'ERROR'}] {len(built)} of {len(pairs)} pairs built, {len(skipped)} skipped")
    if built:
        _write_session(staging, args, built, skipped, key, fixture_sha256)
    return bool(built)


if __name__ == "__main__":
    sys.exit(main())
