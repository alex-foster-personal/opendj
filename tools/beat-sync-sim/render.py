# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "matplotlib"]
# ///
"""Render the simulated follower path against the master, before and after a lock change, for the ear.

    uv run tools/beat-sync-sim/render.py EVAL_JSON CONFIG_JSON OUT_DIR

EVAL_JSON is the output of `evalpairs.mjs`. CONFIG_JSON names the audio, which is never committed
(copyrighted), and the master start:

    {
      "audio": {"out": "~/Music/<master>.mp3", "in": "~/Music/<incoming>.mp3", "roxanne": "..."},
      "names": {"in": "Monster -> When The Sun Goes Down", "roxanne": "Monster -> El Tango De Roxanne"},
      "master_start_sec": 215.377,
      "plot": {"key": "in", "title": "Monster -> When The Sun Goes Down, Master Tempo off"}
    }

Varispeed rows only (Master Tempo OFF): each 1/30 s tick plays the follower from the simulated position
at the simulated rate, resampled, so pitch moves with tempo and a re-join is heard as a jump in position.
Mix: both decks at equal gain, no EQ or fader automation (the lock is under test, not the plan's shape).
Writes one mp3 per clip, a phase-error plot for the `plot.key` pair, a table image and `compare.html`
(from `compare.tmpl.html`, a click-to-seek waveform per clip). Needs `ffmpeg` on PATH.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

SR = 44100
TICK = 1 / 30
STATS_KEYS = ("reseeks", "backSec", "p50Ms", "p95Ms", "flamSec", "progressSec")


# ----- audio -----------------------------------------------------------------------------------------


def _decode(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        check=True,
        capture_output=True,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def _follower_audio(src: np.ndarray, traj: list) -> np.ndarray:
    """Play `src` along the simulated trajectory: one resampled block per tick at (position, rate)."""
    n = round(TICK * SR)
    out = []
    for pos, rate, _ in traj:
        idx = pos * SR + np.arange(n) * rate
        out.append(np.interp(idx, np.arange(len(src)), src, left=0, right=0))
    return np.concatenate(out).astype(np.float32)


def _write_mp3(path: Path, x: np.ndarray) -> None:
    x = x / max(1e-6, float(np.max(np.abs(x)))) * 0.9
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "f32le",
            "-ar",
            str(SR),
            "-ac",
            "1",
            "-i",
            "-",
            "-b:a",
            "160k",
            str(path),
        ],
        input=x.astype(np.float32).tobytes(),
        check=True,
    )


def _peaks(x: np.ndarray, count: int = 800) -> list[float]:
    chunk = max(1, len(x) // count)
    return [round(float(np.max(np.abs(x[i : i + chunk]))), 3) for i in range(0, chunk * count, chunk)]


# ----- figures ---------------------------------------------------------------------------------------


def _plot_phase_error(row: dict, title: str, out: Path) -> None:
    fig, ax = plt.subplots(figsize=(10, 3.2), dpi=128)
    for label, color in (("before", "#c0392b"), ("after", "#2471a3")):
        e = [p[2] for p in row[label]["traj"]]
        ax.plot(np.arange(len(e)) * TICK, e, color=color, lw=0.8, label=label)
    ax.set_xlabel("seconds into the blend")
    ax.set_ylabel("incoming phase error, ms")
    ax.set_title(f"{title} (simulated lock on the real grids)")
    ax.legend(loc="upper right")
    fig.tight_layout()
    fig.savefig(out / "phase-error.png")


def _table_image(rows: list[dict], names: dict[str, str], out: Path) -> None:
    lines = [["pair", "MT", "re-joins", "jumped back s", "p50/p95 ms", "flam s", "advanced s"]]
    for row in rows:
        if "error" in row["before"]:
            continue
        b, a = row["before"], row["after"]
        lines.append(
            [
                names[row["track"]].split("-> ")[-1],
                "on" if row["keyLocked"] else "off",
                f"{b['reseeks']} -> {a['reseeks']}",
                f"{b['backSec']} -> {a['backSec']}",
                f"{b['p50Ms']}/{b['p95Ms']} -> {a['p50Ms']}/{a['p95Ms']}",
                f"{b['flamSec']} -> {a['flamSec']}",
                f"{b['progressSec']} -> {a['progressSec']}",
            ]
        )
    fig, ax = plt.subplots(figsize=(12, 0.42 * len(lines) + 0.4), dpi=128)
    ax.axis("off")
    table = ax.table(cellText=lines[1:], colLabels=lines[0], loc="center", cellLoc="left")
    table.auto_set_font_size(False)
    table.set_fontsize(9)
    table.scale(1, 1.4)
    fig.tight_layout()
    fig.savefig(out / "sim-table.png")


# ----- main ------------------------------------------------------------------------------------------


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    config = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    out = Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    audio = {k: Path(v).expanduser() for k, v in config["audio"].items()}
    names: dict[str, str] = config["names"]
    master = _decode(audio["out"])
    m0 = int(float(config["master_start_sec"]) * SR)
    plot = config.get("plot")
    clips = []
    for row in rows:
        if row["keyLocked"] or "error" in row["before"]:
            continue
        name = row["track"]
        src = _decode(audio[name])
        for label in ("before", "after"):
            fol = _follower_audio(src, row[label]["traj"])
            mix = 0.5 * master[m0 : m0 + len(fol)] + 0.5 * fol
            file = f"{name}-{label}.mp3"
            _write_mp3(out / file, mix)
            clips.append(
                {
                    "pair": names[name],
                    "label": label,
                    "file": file,
                    "peaks": _peaks(mix),
                    "stats": {k: row[label][k] for k in STATS_KEYS},
                }
            )
        if plot is not None and name == plot["key"]:
            _plot_phase_error(row, plot["title"], out)
    _table_image(rows, names, out)
    template = (Path(__file__).parent / "compare.tmpl.html").read_text(encoding="utf-8")
    (out / "compare.html").write_text(template.replace("__CLIPS__", json.dumps(clips)), encoding="utf-8")
    print(f"{len(clips)} clips written to {out}")


if __name__ == "__main__":
    main()
