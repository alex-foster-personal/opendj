"""BoothTransfers engine: resolve committed loads and manage the booth cache."""

from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import peer_usb
from . import peer_usb_cache as cache
from .booth_transfer_config import CFG, booth_root, streams_for
from .booth_transfer_jobs import BoothLog, Job
from .booth_transfer_library import _size_or_none
from .booth_transfer_pacing import Pacer, RttProbe
from .peer_usb import PeerUsbError

log = logging.getLogger(__name__)


class BoothTransfers:
    """One per engine. Resolves committed booth loads and holds the booth cache for one epoch.

    ``peer`` gives the paired partner's door base URL and auth headers; ``find_owned(sha256,
    size)`` this laptop's own playable copy (a stable id) or None; ``peer_lender_id`` the
    partner's virtual USB lender id. Transfers run one at a time on one worker thread (the
    S3R basis: one deck load at a time)."""

    def __init__(
        self,
        data_dir: Path,
        *,
        peer: Callable[[], tuple[str, dict[str, str]]],
        find_owned: Callable[[str, int], str | None],
        peer_lender_id: Callable[[], str],
        pacing: bool = CFG.PACING_ENABLED,
        probe: bool = True,
        max_bytes: int = CFG.CACHE_MAX_BYTES,
    ) -> None:
        self.data_dir = data_dir
        self.root = booth_root(data_dir)
        self._peer = peer
        self._find_owned = find_owned
        self._peer_lender_id = peer_lender_id
        self._max_bytes = max_bytes
        self.pacer = Pacer(enabled=pacing)
        self._probe_enabled = probe
        self._probe: RttProbe | None = None
        self._lock = threading.RLock()
        self.epoch: str | None = None
        self.side: str | None = None
        self.seen_seq = 0
        self.lending: set[str] = set()
        self.jobs: dict[str, Job] = {}
        self.decks: dict[int, str] = {}
        self._lender_id: str | None = None
        #: Separate from ``_lock``: the worker reads it while ``close`` holds ``_lock`` and joins it.
        self._lender_lock = threading.Lock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._cancel = threading.Event()
        self._worker: threading.Thread | None = None
        self.wipes = 0
        self.last_wipe: dict[str, Any] | None = None

    # -- the hook

    def sync_from(self, booth: BoothLog) -> None:
        """Catch up with the engine booth's committed log (what the hook's sync thread runs after the
        booth's commit watcher fires): the ops since the last one seen, the whole log again on an
        epoch change, and ``close`` once the booth has no epoch (it closed on this laptop)."""
        head = booth.log_since(0 if self.epoch is None else self.seen_seq)
        if head["epoch"] is None:
            if self.epoch is not None:
                self.close("booth closed")
            return
        if head["epoch"] != self.epoch:
            head = booth.log_since(0)
        self.observe(head["epoch"], booth.side, head["ops"])

    def observe(self, epoch: str | None, side: str | None, committed: list[dict[str, Any]]) -> None:
        """Committed ops of ``epoch`` in seq order, as this laptop (``side``) applied them.
        A new epoch first deletes everything the last one received; ``end`` deletes it too."""
        with self._lock:
            if epoch != self.epoch:
                if self.epoch is not None:
                    self._wipe_locked(f"epoch {self.epoch} -> {epoch}")
                self.epoch, self.side, self.seen_seq = epoch, side, 0
            for item in committed:
                if item["seq"] <= self.seen_seq:
                    continue
                if item["seq"] != self.seen_seq + 1:
                    raise ValueError(
                        f"booth transfer saw seq {item['seq']} after {self.seen_seq}: committed ops arrive in order"
                    )
                self.seen_seq = item["seq"]
                op = item["op"]
                if op["op"] == "load":
                    self._on_load(item["by"], op["deck"], op["track"])
                elif op["op"] == "end":
                    self._wipe_locked("end")

    def close(self, reason: str) -> dict[str, Any]:
        """The booth closed or the pairing was forgotten: delete every booth-received file."""
        with self._lock:
            summary = self._wipe_locked(reason)
            self.epoch, self.side, self.seen_seq = None, None, 0
            return summary

    def lends(self, stable_id: str) -> bool:
        """True when this laptop loaded ``stable_id`` onto a booth deck this epoch, so the
        partner may fetch it (the export routes' scope, beside lent playlists)."""
        with self._lock:
            return stable_id in self.lending

    def deck_resolution(self, deck: int) -> dict[str, Any] | None:
        with self._lock:
            key = self.decks.get(deck)
            return None if key is None else self.jobs[key].resolution()

    # -- loads

    def _on_load(self, by: str, deck: int, track: dict[str, Any]) -> None:
        sid = peer_usb.require_stable_id(track["owner_track_id"])
        key = f"{by}:{sid}"
        job = self.jobs.get(key)
        if job is None:
            job = Job(
                sid,
                by,
                track["sha256"],
                track["bytes"],
                track["title"],
                track["artist"],
                track["bpm"],
                track["key"],
                track["duration_s"],
            )
            self.jobs[key] = job
            if by == self.side:
                # My own track: I play it from my library and lend it to the partner.
                self.lending.add(sid)
                job.state, job.stable_id, job.ready_at = "local", sid, time.monotonic()
            else:
                self._ensure_worker()
                self._queue.put(key)
        for other in self.jobs.values():
            other.decks.discard(deck)
        job.decks.add(deck)
        self.decks[deck] = key

    def _ensure_worker(self) -> None:
        if self._probe_enabled and self._probe is None:
            self._probe = RttProbe(self.pacer, self._peer)
            self._probe.start()
        if self._worker is None or not self._worker.is_alive():
            self._cancel = threading.Event()
            self._worker = threading.Thread(
                target=self._work, args=(self._queue, self._cancel), daemon=True, name="booth-transfer"
            )
            self._worker.start()

    def _work(self, jobs: queue.Queue[str | None], cancel: threading.Event) -> None:
        while not cancel.is_set():
            key = jobs.get()
            if key is None or cancel.is_set():
                return
            job = self.jobs.get(key)  # never under ``_lock``: a wipe holds it while it joins this thread
            if job is None:
                continue
            try:
                self._resolve(job, cancel)
            except PeerUsbError as exc:
                job.state, job.error = "failed", exc.message
                job.reason = "not found" if exc.code == "VUSB_NOT_SHARED" else f"failed: {exc.code}"
                log.warning("booth transfer: %s failed (%s)", job.owner_track_id, exc)
            except Exception as exc:  # recorded on the job and logged with its traceback, never swallowed
                job.state, job.reason, job.error = "failed", f"failed: {type(exc).__name__}", str(exc)[:500]
                log.exception("booth transfer: %s crashed", job.owner_track_id)

    def _resolve(self, job: Job, cancel: threading.Event) -> None:
        job.state, job.started_at = "resolving", time.monotonic()
        owned = self._find_owned(job.sha256, job.size)
        if owned is not None:
            job.state, job.stable_id, job.ready_at = "owned", owned, time.monotonic()
            return
        lender_id = self._lender()
        entry = cache.entry_dir(self.root, lender_id, job.owner_track_id)
        cache.write_json_capped(self.root, entry / "track.json", job.row(), self._max_bytes)
        job.streams = streams_for(job.size)
        job.state = "receiving"
        self.pacer.begin()
        try:
            self._fetch_with_grant_race(job, lender_id, cancel)
        finally:
            self.pacer.end()
        job.received = job.size
        job.state, job.stable_id, job.ready_at = (
            "ready",
            peer_usb.peer_track_id(lender_id, job.owner_track_id),
            time.monotonic(),
        )

    def _fetch_with_grant_race(self, job: Job, lender_id: str, cancel: threading.Event) -> None:
        give_up = time.monotonic() + CFG.GRANT_RACE_S
        control = cache.FetchControl(
            streams=job.streams or streams_for(job.size),
            deadline_s=CFG.DEADLINE_S,
            window=self._window(),
            on_bytes=job.add,
            cancel=cancel,
        )
        while True:
            job.received = 0
            try:
                cache.ensure_ranged_audio(
                    self.root,
                    lender_id,
                    job.owner_track_id,
                    peer=lambda: self._audio_url(job),
                    sha256=job.sha256,
                    size_bytes=job.size,
                    max_bytes=self._max_bytes,
                    control=control,
                )
            except PeerUsbError as exc:
                if exc.code != "VUSB_NOT_SHARED" or time.monotonic() > give_up or cancel.is_set():
                    raise
                time.sleep(CFG.GRANT_RETRY_S)
            else:
                return

    def _window(self) -> Pacer | None:
        """The window the range streams gate on: none when pacing is off (one request per range)."""
        return self.pacer if self.pacer.enabled else None

    def _audio_url(self, job: Job) -> tuple[str, dict[str, str]]:
        base, headers = self._peer()
        return f"{base}/api/v1/b2b/usb/export/tracks/{job.owner_track_id}/audio", headers

    def _lender(self) -> str:
        with self._lender_lock:
            if self._lender_id is None:
                self._lender_id = self._peer_lender_id()
            return self._lender_id

    # -- delete after the set

    def _wipe_locked(self, reason: str) -> dict[str, Any]:
        """Stop the worker (cancel, wait), forget every job and lend, delete the booth cache."""
        self._cancel.set()
        self._queue.put(None)
        worker, self._worker = self._worker, None
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=CFG.STOP_WAIT_S)
            if worker.is_alive():
                raise RuntimeError(
                    f"booth transfer worker did not stop within {CFG.STOP_WAIT_S} s; the booth cache is NOT deleted"
                )
        if self._probe is not None:
            self._probe.stop()
            self._probe = None
        self._queue = queue.Queue()
        files = [p for p in self.root.rglob("*") if p.is_file()] if self.root.exists() else []
        cache.require_real_root(self.root)
        if self.root.exists():
            shutil.rmtree(self.root)
        self.jobs.clear()
        self.decks.clear()
        self.lending.clear()
        with self._lender_lock:
            self._lender_id = None
        self.wipes += 1
        self.last_wipe = {"reason": reason, "files_deleted": len(files), "at_monotonic": round(time.monotonic(), 3)}
        return self.last_wipe

    # -- status

    def status(self) -> dict[str, Any]:
        with self._lock:
            files = sorted(p for p in self.root.rglob("*") if p.is_file()) if self.root.exists() else []
            cached = {
                "root": str(self.root),
                "files": [str(f) for f in files],
                "bytes": sum(_size_or_none(f) or 0 for f in files),
            }
            return {
                "epoch": self.epoch,
                "side": self.side,
                "seen_seq": self.seen_seq,
                "cache": cached | {"max_bytes": self._max_bytes},
                "lending": sorted(self.lending),
                "tracks": [job.as_dict() for job in self.jobs.values()],
                "decks": {str(d): self.jobs[k].resolution() for d, k in sorted(self.decks.items())},
                "pacing": self.pacer.status()
                | {
                    "probe_errors": self._probe.errors if self._probe else 0,
                    "probe_last_error": self._probe.last_error if self._probe else None,
                },
                "wipes": self.wipes,
                "last_wipe": self.last_wipe,
            }
