"""Sample helper: paste a supported YouTube URL, rip audio, stage through ingest upload.

Level-1 slice of youtube-sample-helper (#344, issue #11184). Reuses POST
/ingest/upload staging (_stage_one_upload) so fingerprint dup policy and batch
layout stay identical to drag-in ingest. No second downloader dependency: audio
is fetched with the ``yt-dlp`` executable on PATH (``MDT_YT_DLP`` override),
same pattern as ``apps.shared.ffmpeg`` for ffmpeg.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated, Literal, NoReturn
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from apps.shared.paths import AUDIO_EXTENSIONS
from apps.webui.server.routes import ingest as ingest_cfg
from apps.webui.server.routes.ingest_upload import (
    UploadFileResult,
    UploadOut,
    stage_path_upload,
)

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/sample-helper", tags=["sample-helper"])
MOUNT_UNDER_API_PREFIX = True

YT_DLP_ENV = "MDT_YT_DLP"
_SUPPORTED_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
    }
)
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class SampleDownloadIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    batch: str = Field(min_length=1, max_length=80)
    force: bool = False


class SampleDownloadOut(BaseModel):
    batch: str
    dest_dir: str
    video_id: str
    source_url: str
    results: list[UploadFileResult]
    preview_url: str | None


class SampleHelperError(BaseModel):
    code: str
    message: str


def _raise_structured(status: int, code: str, message: str) -> NoReturn:
    raise HTTPException(status_code=status, detail={"code": code, "message": message})


def resolve_yt_dlp() -> str:
    """Path to yt-dlp: MDT_YT_DLP first, else PATH (yt-dlp or yt_dlp name)."""
    configured = os.environ.get(YT_DLP_ENV)
    if configured:
        resolved = os.path.abspath(configured)
        if Path(resolved).is_file() and os.access(resolved, os.X_OK):
            return resolved
        _raise_structured(
            503,
            "YOUTUBE_RIP_UNAVAILABLE",
            f"{YT_DLP_ENV}={configured!r} is not an executable file",
        )
    for name in ("yt-dlp", "yt_dlp"):
        if (found := shutil.which(name)) is not None:
            return found
    _raise_structured(
        503,
        "YOUTUBE_RIP_UNAVAILABLE",
        "yt-dlp is not on PATH; install it or set MDT_YT_DLP to an executable path",
    )


def parse_youtube_video_id(url: str) -> str:
    """Extract an 11-char YouTube id from a supported watch, short, or youtu.be URL."""
    raw = url.strip()
    if not raw:
        _raise_structured(422, "UNSUPPORTED_YOUTUBE_URL", "url is empty")
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower()
    if host not in _SUPPORTED_HOSTS:
        _raise_structured(422, "UNSUPPORTED_YOUTUBE_URL", f"unsupported host {host!r}")
    if host.endswith("youtu.be"):
        vid = parsed.path.lstrip("/").split("/")[0]
    elif "/shorts/" in parsed.path:
        vid = parsed.path.split("/shorts/", 1)[1].split("/")[0].split("?")[0]
    else:
        qs = parse_qs(parsed.query)
        vid = (qs.get("v") or [""])[0]
    if not _VIDEO_ID_RE.match(vid):
        _raise_structured(422, "UNSUPPORTED_YOUTUBE_URL", "could not parse a YouTube video id")
    return vid


def _safe_staged_name(video_id: str, ext: str) -> str:
    suffix = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    if suffix not in AUDIO_EXTENSIONS:
        _raise_structured(
            422,
            "YOUTUBE_RIP_UNSUPPORTED_FORMAT",
            f"downloaded format {suffix!r} is not an accepted ingest audio type",
        )
    return f"yt-{video_id}{suffix}"


def download_youtube_audio(url: str, dest_dir: Path, *, video_id: str) -> Path:
    """Run yt-dlp into dest_dir; return the downloaded audio path. Raises HTTPException."""
    exe = resolve_yt_dlp()
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_tmpl = str(dest_dir / f"yt-{video_id}.%(ext)s")
    cmd = [exe, "--no-playlist", "--no-warnings", "--restrict-filenames"]
    node = shutil.which("node")
    if node:
        cmd.extend(["--js-runtimes", f"node:{node}"])
    cmd.extend(
        [
            "-f",
            "bestaudio/best",
            "-o",
            out_tmpl,
            url,
        ]
    )
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        _raise_structured(502, "YOUTUBE_RIP_FAILED", f"yt-dlp timed out after 120s: {exc}")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-500:]
        _raise_structured(
            502,
            "YOUTUBE_RIP_FAILED",
            f"yt-dlp exited {proc.returncode}: {tail or 'no output'}",
        )
    matches = sorted(dest_dir.glob(f"yt-{video_id}.*"))
    if not matches:
        _raise_structured(502, "YOUTUBE_RIP_FAILED", "yt-dlp succeeded but wrote no audio file")
    if len(matches) > 1:
        _log.warning("sample helper: multiple yt-dlp outputs for %s, using %s", video_id, matches[0])
    return matches[0]


@router.post("/download", response_model=SampleDownloadOut)
def download_sample(body: SampleDownloadIn) -> SampleDownloadOut:
    if not ingest_cfg.BATCH_RE.match(body.batch):
        raise HTTPException(422, f"invalid batch name {body.batch!r} (need {ingest_cfg.BATCH_RE.pattern})")
    video_id = parse_youtube_video_id(body.url)
    dest_dir = ingest_cfg.INGEST_INBOX / body.batch
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sample-helper-") as tmp:
        tmp_dir = Path(tmp)
        ripped = download_youtube_audio(body.url, tmp_dir, video_id=video_id)
        rel_name = _safe_staged_name(video_id, ripped.suffix)
        staged = stage_path_upload(dest_dir, ripped, rel_name, body.batch, body.force)
    preview: str | None = None
    if staged.staged_path:
        preview = f"/api/v1/sample-helper/preview?batch={body.batch}&filename={rel_name}"
    out = UploadOut(batch=body.batch, dest_dir=str(dest_dir), results=[staged])
    return SampleDownloadOut(
        batch=out.batch,
        dest_dir=out.dest_dir,
        video_id=video_id,
        source_url=body.url.strip(),
        results=out.results,
        preview_url=preview,
    )


@router.get("/preview")
def preview_staged(
    batch: Annotated[str, Query(min_length=1, max_length=80)],
    filename: Annotated[str, Query(min_length=1, max_length=256)],
) -> FileResponse:
    if not ingest_cfg.BATCH_RE.match(batch):
        raise HTTPException(422, f"invalid batch name {batch!r}")
    dest_dir = ingest_cfg.INGEST_INBOX / batch
    if not dest_dir.is_dir():
        raise HTTPException(404, f"batch {batch!r} not found")
    rel = Path(filename)
    if rel.is_absolute() or ".." in rel.parts or filename.startswith("/"):
        raise HTTPException(422, f"invalid filename {filename!r}")
    if rel.suffix.lower() not in AUDIO_EXTENSIONS:
        raise HTTPException(422, f"not an audio file: {filename!r}")
    final = (dest_dir / rel).resolve()
    try:
        final.relative_to(dest_dir.resolve())
    except ValueError:
        raise HTTPException(422, f"path escapes dest dir: {filename!r}")
    if not final.is_file():
        raise HTTPException(404, f"staged file not found: {filename!r}")
    media: Literal["audio/mpeg", "audio/mp4", "audio/webm", "audio/ogg", "application/octet-stream"]
    match final.suffix.lower():
        case ".mp3":
            media = "audio/mpeg"
        case ".m4a" | ".mp4":
            media = "audio/mp4"
        case ".webm":
            media = "audio/webm"
        case ".ogg" | ".opus":
            media = "audio/ogg"
        case _:
            media = "application/octet-stream"
    return FileResponse(final, media_type=media, filename=final.name)
