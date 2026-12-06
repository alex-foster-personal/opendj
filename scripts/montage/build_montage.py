"""Join recorded takes into the start menu montage (MONTAGE-TUE17).

Usage: python3 build_montage.py <cut.json> <takes_dir> <out_dir>
cut.json: [{"name": "scene-01-gig-fader", "start": 0.1, "end": 4.4, "crop": [x, y, w, h]}, ...] in play order;
each take is <takes_dir>/<name>/main/take.mp4 (record.mjs output), "file" overrides it, "crop" is optional.

Output: montage.mp4 (H.264, yuv420p, 1600x900, 24 fps, no audio, +faststart) and montage.webm (VP9,
same size), both a seamless loop: hard cuts between clips, and the cut from the last clip back to
the first is a 300 ms crossfade baked into the end of the file.

Requirements:
    [if] a clip's start/end falls outside its raw file [then] stop with the clip name, [else stop]
    [if] the MP4 lands outside 6 to 9 MB [then] the CRF is stepped and it is re-encoded (max 5 tries), [else stop]
    [if] the loop is played [then] frame N-1 -> frame 0 is the crossfade, never a jump, [else stop]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

WIDTH, HEIGHT, FPS = 1600, 900, 24
XFADE_S = 0.3
SIZE_MB = tuple(float(v) for v in os.environ.get("MTG_SIZE_MB", "6,9").split(","))  # test runs widen it


def run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def duration(path: Path) -> float:
    return float(run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)))


def _crop(clip: dict) -> str:
    """Optional close-up: "crop": [x, y, w, h] in source pixels, kept at 16:9 by the caller."""
    if "crop" not in clip:
        return ""
    x, y, w, h = clip["crop"]
    return f"crop={w}:{h}:{x}:{y},"


def cut_clips(clips: list[dict], takes: Path, work: Path) -> list[Path]:
    """Each clip trimmed, scaled and resampled to the final grid as a near-lossless intermediate."""
    parts = []
    for i, clip in enumerate(clips):
        raw = Path(clip.get("file") or takes / clip["name"] / "main" / "take.mp4")
        length = duration(raw)
        if not 0 <= clip["start"] < clip["end"] <= length + 0.05:
            raise SystemExit(f"[ERROR] {clip['name']}: {clip['start']}..{clip['end']} outside {raw} ({length:.2f}s)")
        out = work / f"{i:02d}.mp4"
        run(
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-ss",
            f"{clip['start']:.3f}",
            "-to",
            f"{clip['end']:.3f}",
            "-i",
            str(raw),
            "-vf",
            _crop(clip) + f"fps={FPS},scale={WIDTH}:{HEIGHT}:flags=lanczos:out_range=tv,format=yuv420p",
            "-an",
            "-color_range",
            "tv",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "12",
            str(out),
        )
        parts.append(out)
    return parts


def join_with_loop(parts: list[Path], work: Path) -> Path:
    """Concatenate, then move the head's first XFADE_S under the tail as a crossfade."""
    listing = work / "concat.txt"
    # Absolute paths: the concat demuxer resolves relative ones against the list file's folder.
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    joined = work / "joined.mp4"
    run("ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined))
    total = duration(joined)
    looped = work / "looped.mp4"
    # body = [XFADE, total-XFADE); tail = [total-XFADE, total) blended into head = [0, XFADE).
    graph = (
        f"[0:v]split=3[a][b][c];"
        f"[a]trim=start={XFADE_S}:end={total - XFADE_S},setpts=PTS-STARTPTS[body];"
        f"[b]trim=start={total - XFADE_S}:end={total},setpts=PTS-STARTPTS[tail];"
        f"[c]trim=start=0:end={XFADE_S},setpts=PTS-STARTPTS[head];"
        f"[tail][head]xfade=transition=fade:duration={XFADE_S}:offset=0[seam];"
        f"[body][seam]concat=n=2:v=1:a=0,fps={FPS},format=yuv420p[v]"
    )
    run(
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(joined),
        "-filter_complex",
        graph,
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "12",
        str(looped),
    )
    return looped


def encode_mp4(src: Path, out: Path) -> tuple[int, float]:
    crf = 30
    for _ in range(5):
        run(
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(src),
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            str(crf),
            "-profile:v",
            "high",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-g",
            str(FPS * 2),
            str(out),
        )
        mb = out.stat().st_size / 1e6
        if SIZE_MB[0] <= mb <= SIZE_MB[1]:
            return crf, mb
        crf += 2 if mb > SIZE_MB[1] else -2
    raise SystemExit(f"[ERROR] mp4 is {mb:.1f} MB after 5 tries (crf {crf})")


def encode_webm(src: Path, out: Path, target_mb: float) -> float:
    seconds = duration(src)
    kbps = int(target_mb * 8000 / seconds)
    common = [
        "-an",
        "-c:v",
        "libvpx-vp9",
        "-b:v",
        f"{kbps}k",
        "-row-mt",
        "1",
        "-deadline",
        "good",
        "-cpu-used",
        "2",
        "-g",
        str(FPS * 2),
    ]
    passlog = str(src.parent / "vp9-pass")  # in the work dir, so the out dir holds only the two files
    run(
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-i",
        str(src),
        *common,
        "-pass",
        "1",
        "-passlogfile",
        passlog,
        "-f",
        "null",
        "/dev/null",
    )
    run("ffmpeg", "-v", "error", "-y", "-i", str(src), *common, "-pass", "2", "-passlogfile", passlog, str(out))
    return out.stat().st_size / 1e6


def main() -> None:
    clips = json.loads(Path(sys.argv[1]).read_text())
    takes = Path(sys.argv[2])
    out_dir = Path(sys.argv[3])
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    looped = join_with_loop(cut_clips(clips, takes, work), work)
    crf, mp4_mb = encode_mp4(looped, out_dir / "montage.mp4")
    webm_mb = encode_webm(looped, out_dir / "montage.webm", mp4_mb)
    print(
        json.dumps(
            {
                "clips": len(clips),
                "seconds": round(duration(out_dir / "montage.mp4"), 2),
                "mp4_mb": round(mp4_mb, 2),
                "mp4_crf": crf,
                "webm_mb": round(webm_mb, 2),
            }
        )
    )


if __name__ == "__main__":
    main()
