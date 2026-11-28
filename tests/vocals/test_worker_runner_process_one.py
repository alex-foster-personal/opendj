"""process_one success, failure, and publication for vocal_worker_runner.

[if] process_one mishandles success failure publication or atomic replace [then] outbox input or failed dir is wrong, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.vocals.worker_runner_support import make_inbox_file, runner, worker_result

pytestmark = pytest.mark.requirement("CAT-05")


def test_process_one_success_writes_outbox_deletes_input_logs_done(
    tmp_path: Path,
) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox)
    result = worker_result()

    ok = runner.process_one(audio, outbox, logs, "cpu", run_worker_fn=lambda p: result)
    assert ok is True
    assert not audio.exists(), "input must be deleted on success"

    out_json = outbox / "track.json"
    assert out_json.is_file()
    import json

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["regions"] == result["regions"]
    assert payload["worker"]["host"]
    assert payload["worker"]["device_used"] == "cpu"
    assert len(payload["worker"]["script_sha256"]) == 64

    log_text = (logs / "worker.log").read_text(encoding="utf-8")
    assert "done: track" in log_text


def test_process_one_failure_moves_to_failed_dir_and_logs(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox, "bad.wav")

    def _boom(_: Path) -> dict[str, Any]:
        raise RuntimeError("boom: worker exploded")

    ok = runner.process_one(audio, outbox, logs, "cpu", run_worker_fn=_boom)
    assert ok is False
    assert not audio.exists()
    failed = inbox / "failed" / "bad.wav"
    assert failed.is_file()
    assert not outbox.exists() or not any(outbox.iterdir())

    log_text = (logs / "worker.log").read_text(encoding="utf-8")
    assert "failed: bad.wav" in log_text
    assert "boom: worker exploded" in log_text


def test_process_one_never_overwrites_an_existing_same_stem_result(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox, "track.wav")
    outbox.mkdir()
    existing = outbox / "track.json"
    existing.write_text('{"existing": true}', encoding="utf-8")

    calls: list[Path] = []
    ok = runner.process_one(
        audio,
        outbox,
        logs,
        "cpu",
        run_worker_fn=lambda path: calls.append(path) or worker_result(),
    )

    assert ok is False
    assert calls == []
    assert existing.read_text(encoding="utf-8") == '{"existing": true}'
    assert (inbox / "failed" / "track.wav").is_file()


@pytest.mark.parametrize("failure_stage", ["serialize", "write", "fsync", "replace"])
def test_process_one_publication_failure_never_leaves_partial_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_stage: str,
) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox, "track.wav")
    result = worker_result()

    if failure_stage == "serialize":
        result["not_json"] = object()
    elif failure_stage == "write":

        def _partial_write_then_fail(_payload: object, result_file: Any, **_kwargs: object) -> None:
            result_file.write('{"partial":')
            raise OSError("injected write failure")

        monkeypatch.setattr(runner.json, "dump", _partial_write_then_fail)
    elif failure_stage == "fsync":

        def _fail_fsync(_fd: int) -> None:
            raise OSError("injected fsync failure")

        monkeypatch.setattr(runner.os, "fsync", _fail_fsync)
    elif failure_stage == "replace":

        def _fail_replace(_source: Path, _target: Path) -> None:
            raise OSError("injected replace failure")

        monkeypatch.setattr(runner.os, "replace", _fail_replace)

    ok = runner.process_one(audio, outbox, logs, "cpu", run_worker_fn=lambda _: result)

    assert ok is False
    assert not audio.exists()
    assert (inbox / "failed" / "track.wav").is_file()
    assert list(outbox.iterdir()) == []


def test_process_one_flushes_fsyncs_and_closes_before_atomic_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inbox = tmp_path / "inbox"
    outbox = tmp_path / "outbox"
    logs = tmp_path / "logs"
    audio = make_inbox_file(inbox, "track.wav")
    events: list[str] = []
    real_fsync = runner.os.fsync
    real_replace = runner.os.replace

    def _record_fsync(fd: int) -> None:
        events.append("fsync")
        real_fsync(fd)

    def _record_replace(source: Path, target: Path) -> None:
        assert source.parent == target.parent == outbox
        assert source != target
        assert source.name.startswith(f".{target.name}.")
        assert source.name.endswith(".tmp")
        with source.open("a", encoding="utf-8"):
            events.append("closed")
        events.append("replace")
        real_replace(source, target)

    monkeypatch.setattr(runner.os, "fsync", _record_fsync)
    monkeypatch.setattr(runner.os, "replace", _record_replace)

    ok = runner.process_one(audio, outbox, logs, "cpu", run_worker_fn=lambda _: worker_result())

    assert ok is True
    assert events == ["fsync", "closed", "replace"]
    assert [path.name for path in outbox.iterdir()] == ["track.json"]
