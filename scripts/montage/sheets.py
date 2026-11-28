"""Build visual-check inputs and small preview copies from recorded takes.

Usage: python3 sheets.py <takes_dir> <scenes.json> [scene_id ...]

For every recorded take (<takes>/<scene>/<skin>/take.mp4) this writes, next to it:
  sheet.png    six evenly spaced frames of the cropped take, 3 x 2, 640 px each
  preview.mp4  the cropped take at 960 px wide, crf 30, 24 fps (the copy kept on the recording machine)
and prints one JSON line per take for the verifier: scene, skin, expectation text, file paths.

Requirements:
    [if] a take has no take.mp4 [then] it is skipped with a line saying so
    [if] the report gives a crop [then] the sheet and preview use it, [else] the full frame
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def duration(path: Path) -> float:
    return float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)))


def crop_filter(crop: list[int] | None) -> str:
    return "" if not crop else f"crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]},"


def build(take_dir: Path, crop: list[int] | None) -> tuple[Path, Path]:
    take = take_dir / "take.mp4"
    length = duration(take)
    sheet = take_dir / "sheet.png"
    times = [length * (i + 0.5) / 6 for i in range(6)]
    frames = []
    for i, t in enumerate(times):
        out = take_dir / f".f{i}.png"
        run(
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            f"{t:.3f}",
            "-i",
            str(take),
            "-frames:v",
            "1",
            "-vf",
            crop_filter(crop) + "scale=640:-2",
            str(out),
        )
        frames.append(out)
    inputs: list[str] = []
    for f in frames:
        inputs += ["-i", str(f)]
    run(
        "ffmpeg",
        "-v",
        "error",
        "-y",
        *inputs,
        "-filter_complex",
        "[0][1][2]hstack=3[a];[3][4][5]hstack=3[b];[a][b]vstack",
        str(sheet),
    )
    for f in frames:
        f.unlink()
    preview = take_dir / "preview.mp4"
    run(
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(take),
        "-vf",
        crop_filter(crop) + "fps=24,scale=960:-2,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-crf",
        "30",
        "-an",
        "-movflags",
        "+faststart",
        str(preview),
    )
    return sheet, preview


def main() -> None:
    takes = Path(sys.argv[1])
    scenes = {s["id"]: s for s in json.loads(Path(sys.argv[2]).read_text())["scenes"]}
    only = set(sys.argv[3:])
    report = json.loads((takes / "report.json").read_text())
    for key, entry in report.items():
        scene_id, skin = key.split("/")
        if only and scene_id not in only:
            continue
        take_dir = takes / scene_id / skin
        if not (take_dir / "take.mp4").exists():
            print(
                json.dumps(
                    {"key": key, "skipped": entry.get("status"), "reason": entry.get("reason") or entry.get("fails")}
                )
            )
            continue
        sheet, preview = build(take_dir, entry.get("crop"))
        scene = scenes[scene_id]
        print(
            json.dumps(
                {
                    "key": key,
                    "rig_status": entry["status"],
                    "rig_fails": entry.get("fails"),
                    "sees": scene["sees"],
                    "expect": [e.get("what", e["sel"]) for e in scene.get("expect", [])],
                    "sheet": str(sheet),
                    "stills": entry.get("stills"),
                    "preview": str(preview),
                    "preview_kb": preview.stat().st_size // 1024,
                }
            )
        )


if __name__ == "__main__":
    main()
