"""Disposable real-process CloudSync fleet used by issue #11307.

The suite is opt-in because it owns three production processes and needs a
real Python environment.  Run it from the checkout with::

    CLOUDSYNC_DOCKER_E2E=1 uv run --locked python -m pytest tests/cloudsync/e2e -q

Every row is written to a disposable state database through the same stamp and
changelog seam as a product writer.  Sync itself always goes through the real
HTTP route; digest reads use fresh SQLite connections after each round.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, NoReturn
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from apps.shared import process_tree
from apps.shared.hashing import sha256_audio_payload, sha256_file
from apps.shared.state import db as state_db
from apps.shared.state import machine_identity, sync_stamp
from apps.sync_hub import client, hub_deploy, protocol, sync_set

T0 = "2026-01-01T00:00:00.000000+00:00"
REPO_ROOT = Path(__file__).resolve().parents[3]
STARTUP_TIMEOUT_S = 90.0
REQUEST_TIMEOUT_S = 30.0
START_ATTEMPTS = 3


class _BindRace(RuntimeError):
    """The owned process lost its selected port before it could answer."""


@dataclass
class _Process:
    name: str
    proc: subprocess.Popen[bytes]
    root: process_tree.TreeRoot
    log: BinaryIO
    log_path: Path
    url: str


class Fleet:
    """One production hub and two production spokes with isolated data roots."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.hub_dir = root / "hub"
        self.spoke_dirs = {"a": root / "spoke-a", "b": root / "spoke-b"}
        self._processes: dict[str, _Process] = {}
        self.urls: dict[str, str] = {}

    def start(self) -> None:
        """Start the complete fleet, cleaning partial startup on any failure."""
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self._start_processes()
        except Exception as error:  # noqa: BLE001 - startup must clean every ordinary failure
            self._raise_after_start_failure(error)

    def _start_processes(self) -> None:
        self.hub_dir.mkdir()
        _run_checked(
            [
                _uv(),
                "run",
                "--no-sync",
                "python",
                "-m",
                "apps.sync_hub.hub_deploy",
                "init",
                "--data-dir",
                str(self.hub_dir),
            ],
            env=_hub_env(),
        )
        self._launch("hub", self.hub_dir, is_hub=True, machine_name="e2e-hub")
        for name, data_dir in self.spoke_dirs.items():
            data_dir.mkdir()
            self._launch(name, data_dir, is_hub=False, machine_name=f"e2e-{name}")
        self._assert_distinct_machine_ids()

    def _raise_after_start_failure(self, error: Exception) -> NoReturn:
        try:
            self.stop()
        except Exception as cleanup_error:
            raise RuntimeError("fleet startup and cleanup both failed") from cleanup_error
        raise error

    def _launch(self, name: str, data_dir: Path, *, is_hub: bool, machine_name: str) -> None:
        for attempt in range(START_ATTEMPTS):
            port = _free_port()
            env = _base_env()
            env[machine_identity.IS_HUB_ENV] = "1" if is_hub else "0"
            env["AF_SERVICE_ID"] = f"com.af.opendj.cloudsync-e2e.{name}"
            if is_hub:
                argv = hub_deploy.hub_serve_argv(uv=_uv(), data_dir=data_dir, port=port)
            else:
                argv = [
                    _uv(),
                    "run",
                    "--no-sync",
                    "python",
                    "-m",
                    "apps.engine_core",
                    "serve",
                    "--data-dir",
                    str(data_dir),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--machine-name",
                    machine_name,
                ]
            log_path = self.root / f"{name}.log"
            log = log_path.open("wb")
            try:
                proc, tree = process_tree.spawn_tree(
                    argv,
                    cwd=REPO_ROOT,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            except Exception:
                log.close()
                raise
            process = _Process(
                name=name,
                proc=proc,
                root=tree,
                log=log,
                log_path=log_path,
                url=f"http://127.0.0.1:{port}",
            )
            self._processes[name] = process
            self.urls[name] = process.url
            try:
                _wait_ready(process)
            except _BindRace:
                self._dispose(name, process)
                if attempt + 1 == START_ATTEMPTS:
                    raise
                continue
            return

    def _dispose(self, name: str, process: _Process) -> None:
        """Stop, reap and close one owned process, collecting every failure."""
        failures: list[str] = []
        try:
            process_tree.stop_tree(process.root, grace_s=20.0)
        except Exception as error:  # noqa: BLE001 - cleanup reports every owned-process failure
            failures.append(f"{name} stop: {error}")
        try:
            process.proc.wait(timeout=5.0)
        except Exception as error:  # noqa: BLE001 - cleanup reports every owned-process failure
            failures.append(f"{name} reap: {error}")
        try:
            process.log.close()
        except Exception as error:  # noqa: BLE001 - cleanup reports every owned-process failure
            failures.append(f"{name} log: {error}")
        finally:
            self._processes.pop(name, None)
        if failures:
            raise AssertionError("process cleanup failed: " + "; ".join(failures))

    def stop(self) -> None:
        """Stop every owned tree and close every log, surfacing cleanup errors."""
        failures: list[str] = []
        for name, process in list(self._processes.items())[::-1]:
            stop_error: Exception | None = None
            for _attempt in range(2):
                try:
                    process_tree.stop_tree(process.root, grace_s=20.0)
                    stop_error = None
                    break
                except Exception as error:  # noqa: BLE001 - cleanup reports every owned-process failure
                    stop_error = error
                    time.sleep(0.2)
            if stop_error is not None:
                failures.append(f"{name} stop: {stop_error}")
            try:
                process.proc.wait(timeout=5.0)
            except Exception as error:  # noqa: BLE001 - cleanup reports every owned-process failure
                failures.append(f"{name} reap: {error}")
            try:
                process.log.close()
            except Exception as error:  # noqa: BLE001 - cleanup reports every owned-process failure
                failures.append(f"{name} log: {error}")
            finally:
                self._processes.pop(name, None)
        if failures:
            raise AssertionError("fleet cleanup failed: " + "; ".join(failures))

    def _assert_distinct_machine_ids(self) -> None:
        ids: dict[str, str] = {}
        for name, data_dir in (("hub", self.hub_dir), *self.spoke_dirs.items()):
            ids[name] = machine_identity.get_or_create_machine_id(data_dir)
        assert len(set(ids.values())) == 3, f"fleet machine ids are not distinct: {ids}"


def _uv() -> str:
    value = shutil.which("uv")
    if value is None:
        pytest.fail("uv is required for the real-process CloudSync fleet")
    return value


def _base_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "MDT_DATA_DIR",
        "MDT_CRATE_ROOT",
        "MDT_LIBRARY_MODE",
        "MDT_HUB_MACHINE_NAME",
        "MDT_IS_HUB",
        "MUSIC_DJ_ALLOWED_HOSTS",
        "MDT_SYNC_TRUST_TAILNET",
        "MDT_SYNC_CREDENTIAL_MODE",
        "MDT_SYNC_HUB_HOSTED",
        "MDT_SYNC_HUB_ENTITLEMENTS_FILE",
        "MDT_SYNC_HUB_ENTITLEMENTS_PROVIDER",
        "MDT_CLOUDSYNC_HUB_URL",
        "MDT_CLOUDSYNC_DEFAULT_HUB_URL",
        "MDT_CLOUDSYNC_SCHEDULER",
        "MDT_CLOUDSYNC_SIGNED_IN_AS",
        "MUSIC_DJ_STATE_BACKEND",
        "WEB_CONCURRENCY",
        "UVICORN_WORKERS",
        "GUNICORN_WORKERS",
        "MDT_WORKER_COUNT",
        "VIRTUAL_ENV",
        # Disposable row-sync databases must not activate live conflict-trash uploads.
        "R2_ACCOUNT_ID",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
    ):
        env.pop(key, None)
    env.update(hub_deploy.HUB_ENV)
    return env


def _hub_env() -> dict[str, str]:
    env = _base_env()
    env[machine_identity.IS_HUB_ENV] = "1"
    return env


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run_checked(argv: list[str], *, env: dict[str, str]) -> None:
    result = subprocess.run(
        argv,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=STARTUP_TIMEOUT_S,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"command failed with exit {result.returncode}: {' '.join(argv)}\n"
            f"stdout={result.stdout[-2000:]}\nstderr={result.stderr[-2000:]}"
        )


def _log_tail(process: _Process) -> str:
    try:
        process.log.flush()
        return process.log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
    except (OSError, AttributeError):
        return "<log unavailable>"


def _wait_ready(process: _Process) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    url = f"{process.url}/api/v1/health"
    last_health: object = "unanswered"
    last_boot_id: str | None = None
    while time.monotonic() < deadline:
        exit_code = process.proc.poll()
        if exit_code is not None:
            tail = _log_tail(process)
            if _is_bind_race(tail):
                raise _BindRace(f"{process.name} lost port {process.url}: {tail}")
            raise AssertionError(f"{process.name} exited {exit_code} before readiness at {url}\n{tail}")
        boot_id = _logged_boot_id(process)
        if boot_id is None:
            time.sleep(0.2)
            continue
        last_boot_id = boot_id
        try:
            with urlopen(url, timeout=2.0) as response:
                body = json.loads(response.read())
                last_health = body
                if response.status == 200 and isinstance(body, dict) and body.get("boot_id") == boot_id:
                    return
        except (OSError, URLError, ValueError, TypeError):
            pass
        time.sleep(0.2)
    raise AssertionError(
        f"{process.name} did not answer {url}; expected boot_id={last_boot_id!r}, "
        f"last health={last_health!r}\n{_log_tail(process)}"
    )


def _logged_boot_id(process: _Process) -> str | None:
    for line in _log_tail(process).splitlines():
        if line.startswith("[OK] opendj engine ") and " boot_id=" in line:
            return line.split(" boot_id=", 1)[1].split()[0]
    return None


def _is_bind_race(log_tail: str) -> bool:
    lowered = log_tail.lower()
    return "address already in use" in lowered or "errno 98" in lowered or "errno 48" in lowered


def open_db(data_dir: Path):
    return state_db.open_rw(client.state_db_path(data_dir))


def seed_track(
    data_dir: Path,
    stable_id: str,
    *,
    title: str,
    content_hash: str,
    audio_hash: str | None = None,
    isrc: str | None = None,
    stamp: str = T0,
) -> None:
    """Write one identity-bearing imported track through the sync writer seam."""
    conn = open_db(data_dir)
    try:
        machine_id = machine_identity.get_or_create_machine_id(data_dir)
        with sync_stamp.stamped_transaction(conn):
            stamped = sync_stamp.stamp_and_log(conn, "tracks", (stable_id,), machine_id, now=stamp).updated_at
            conn.execute(
                "INSERT INTO tracks(stable_id, stable_id_tier, title, isrc, content_hash, "
                "audio_hash, created_at, updated_at, origin_device_id) "
                "VALUES (?, 'inferred', ?, ?, ?, ?, ?, ?, ?)",
                (
                    stable_id,
                    title,
                    isrc,
                    content_hash,
                    audio_hash,
                    T0,
                    stamped,
                    machine_id,
                ),
            )
    finally:
        conn.close()


def sync(fleet: Fleet, spoke: str) -> dict[str, object]:
    response = _post(
        f"{fleet.urls[spoke]}/api/v1/cloudsync/sync",
        {"hub_url": fleet.urls["hub"], "force": True, "name": f"e2e-{spoke}"},
    )
    if response.status >= 400:
        raise AssertionError(f"sync {spoke} failed HTTP {response.status}: {response.body}")
    return response.body


@dataclass(frozen=True)
class _Response:
    status: int
    body: dict[str, object]


def _post(url: str, payload: dict[str, object]) -> _Response:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_S) as response:
            return _Response(response.status, json.loads(response.read()))
    except HTTPError as error:
        try:
            body = json.loads(error.read())
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = {"detail": error.reason}
        return _Response(error.code, body)


def round_robin(fleet: Fleet) -> None:
    """Settle a two-spoke write with the production A, B, A sequence."""
    sync(fleet, "a")
    sync(fleet, "b")
    sync(fleet, "a")


def live_tracks(data_dir: Path) -> dict[str, dict[str, object]]:
    conn = open_db(data_dir)
    try:
        rows = conn.execute(
            "SELECT stable_id, title, isrc, content_hash, audio_hash FROM tracks "
            "WHERE deleted_at IS NULL ORDER BY stable_id"
        ).fetchall()
    finally:
        conn.close()
    return {
        str(row[0]): {
            "title": row[1],
            "isrc": row[2],
            "content_hash": row[3],
            "audio_hash": row[4],
        }
        for row in rows
    }


def fleet_digests(fleet: Fleet) -> dict[str, protocol.SyncDigest]:
    result: dict[str, protocol.SyncDigest] = {}
    for label, data_dir in (("hub", fleet.hub_dir), *fleet.spoke_dirs.items()):
        conn = open_db(data_dir)
        try:
            conn.execute("BEGIN")
            digest = protocol.sync_digest(conn)
            exclusions = sync_set.excluded_counts(conn)
            conn.commit()
            assert not exclusions, f"unexpected held rows on {label}: {exclusions}"
            result[label] = digest
        finally:
            if conn.in_transaction:
                conn.rollback()
            conn.close()
    return result


def assert_digest_match(fleet: Fleet) -> None:
    digests = fleet_digests(fleet)
    hub = digests["hub"]
    for label, digest in digests.items():
        assert not digest.quarantined, f"unexpected held rows on {label}: {digest.quarantined}"
        assert not digest.hash_pending, f"unexpected hash-pending rows on {label}: {digest.hash_pending}"
        for table in protocol.DIGEST_TABLES:
            assert digest.tables[table] == hub.tables[table], (
                f"digest mismatch: {label}/{table}={digest.tables[table]} hub/{table}={hub.tables[table]}"
            )
        assert digest.overall == hub.overall, (
            f"digest mismatch: {label}/overall={digest.overall} hub/overall={hub.overall}"
        )


def negative_digest_control(fleet: Fleet) -> None:
    """Mutate one live row without a stamp and require the digest to diverge."""
    before = fleet_digests(fleet)
    conn = open_db(fleet.spoke_dirs["a"])
    try:
        changed = conn.execute(
            "UPDATE tracks SET title = title || '-negative-control' "
            "WHERE rowid = (SELECT min(rowid) FROM tracks WHERE deleted_at IS NULL)"
        ).rowcount
        assert changed == 1, f"negative control changed {changed} rows, expected one"
        conn.commit()
    finally:
        conn.close()
    after = fleet_digests(fleet)
    assert after["a"].overall != before["a"].overall
    assert after["hub"].overall == before["hub"].overall
    assert after["b"].overall == before["b"].overall
    with pytest.raises(AssertionError, match=r"digest mismatch: a/"):
        assert_digest_match(fleet)


def audio_hashes(path: Path) -> tuple[str, str]:
    return sha256_file(path), sha256_audio_payload(path)


def make_retagged_audio(root: Path) -> tuple[Path, Path]:
    """Create two real MP3 files with equal payload hashes and different tags."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.fail("ffmpeg is required for retagged same-song acceptance cases")
    root.mkdir(parents=True, exist_ok=True)
    original = root / "original.mp3"
    retagged = root / "retagged.mp3"
    source = root / "source.wav"
    base = root / "base.mp3"
    _run_checked(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.25",
            str(source),
        ],
        env=dict(os.environ),
    )
    _run_checked(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-c:a",
            "libmp3lame",
            "-q:a",
            "8",
            str(base),
        ],
        env=dict(os.environ),
    )
    for title, target in (("Original", original), ("Retagged", retagged)):
        _run_checked(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(base),
                "-c",
                "copy",
                "-metadata",
                f"title={title}",
                str(target),
            ],
            env=dict(os.environ),
        )
    original_file, original_audio = audio_hashes(original)
    retagged_file, retagged_audio = audio_hashes(retagged)
    assert original_file != retagged_file
    assert original_audio == retagged_audio
    return original, retagged


def copy_audio(source: Path, target: Path) -> tuple[str, str]:
    target.write_bytes(source.read_bytes())
    source_file, source_audio = audio_hashes(source)
    target_file, target_audio = audio_hashes(target)
    assert (source_file, source_audio) == (target_file, target_audio)
    return target_file, target_audio


def fleet_fixture(tmp_path: Path) -> Iterator[Fleet]:
    fleet = Fleet(tmp_path / "fleet")
    try:
        fleet.start()
        yield fleet
    finally:
        fleet.stop()
