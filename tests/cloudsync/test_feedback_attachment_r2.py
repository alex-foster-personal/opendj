"""Feedback screenshot R2 asset-tier push (issue #11235, FBSYNC-13618)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from apps.cloud import asset_store
from apps.cloud.config import CloudConfig, MissingEnvError
from apps.cloud.r2_keys import asset_object_key
from apps.webui.server.routes import feedback_attachments
from tests.cloudsync.conftest import InMemoryAssetS3


@pytest.fixture(autouse=True)
def _allow_feedback_attachment_r2_push(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(feedback_attachments.FEEDBACK_ATTACHMENT_R2_PUSH_ENV, "1")


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    from apps.webui.server.app import create_app

    app = create_app(mount_frontend=False)
    app.state.data_dir = tmp_path
    return TestClient(app, base_url="http://127.0.0.1")


def _png(color: tuple[int, int, int] = (1, 2, 3)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _create_pin(client: TestClient) -> dict:
    r = client.post(
        "/api/v1/feedback/comments",
        json={
            "x_pct": 1,
            "y_pct": 2,
            "anchor": ".a",
            "page": "/performance",
            "text": "screenshot",
            "ui": "chrome-loop",
            "viewport_width": 800,
            "viewport_height": 600,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _wire_r2_push(
    monkeypatch: pytest.MonkeyPatch,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
) -> None:
    monkeypatch.setattr(feedback_attachments, "_cloud_config_for_attachment_push", lambda: cfg)
    monkeypatch.setattr(feedback_attachments, "_asset_client_for_upload", lambda _cfg: fake_s3)


@pytest.mark.requirement("FBSYNC-13618")
def test_upload_with_r2_credentials_stores_bytes_at_canonical_asset_key(
    client: TestClient,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] R2 is configured on upload [then] bytes land at assets/<h[:2]>/<h>, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    png = _png()
    digest = hashlib.sha256(png).hexdigest()
    key = asset_object_key(digest)
    assert key == f"assets/{digest[:2]}/{digest}"

    pin = _create_pin(client)
    uploaded = client.post(
        f"/api/v1/feedback/comments/{pin['id']}/attachment",
        files={"file": ("shot.png", png, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert (cfg.audio_bucket, key) in fake_s3.store
    stored_body, _etag = fake_s3.store[(cfg.audio_bucket, key)]
    assert stored_body == png


@pytest.mark.requirement("FBSYNC-13618")
def test_same_attachment_bytes_uploaded_again_are_idempotent(
    client: TestClient,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] identical screenshot bytes upload twice with R2 [then] only one PUT runs, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    png = _png()
    pin_a = _create_pin(client)
    pin_b = _create_pin(client)
    first = client.post(
        f"/api/v1/feedback/comments/{pin_a['id']}/attachment",
        files={"file": ("a.png", png, "image/png")},
    )
    second = client.post(
        f"/api/v1/feedback/comments/{pin_b['id']}/attachment",
        files={"file": ("b.png", png, "image/png")},
    )
    assert first.status_code == 201 and second.status_code == 201, (first.text, second.text)
    assert len(fake_s3.put_calls) == 1


@pytest.mark.requirement("FBSYNC-13618")
def test_missing_r2_credentials_still_keeps_local_attachment_file(
    client: TestClient,
    tmp_path: Path,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] R2 credentials are absent [then] upload keeps the local file only, [else stop]."""

    def _missing() -> CloudConfig:
        raise MissingEnvError("Missing required env vars: R2_ACCOUNT_ID")

    monkeypatch.setattr(feedback_attachments, "_cloud_config_for_attachment_push", _missing)
    monkeypatch.setattr(feedback_attachments, "_asset_client_for_upload", lambda _cfg: fake_s3)
    png = _png()
    pin = _create_pin(client)
    uploaded = client.post(
        f"/api/v1/feedback/comments/{pin['id']}/attachment",
        files={"file": ("shot.png", png, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["attachment"]["id"]
    local_path = tmp_path / "feedback" / "attachments" / f"{attachment_id}.png"
    assert local_path.is_file()
    assert local_path.read_bytes() == png
    assert not fake_s3.put_calls


@pytest.mark.requirement("FBSYNC-13618")
def test_push_uses_asset_object_key_layout_not_an_ad_hoc_prefix(
    client: TestClient,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] the object key is not assets/<sha256[:2]>/<sha256> [then] the tier contract broke, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    png = _png(color=(9, 8, 7))
    digest = hashlib.sha256(png).hexdigest()
    expected = asset_store.asset_object_key(digest)
    pin = _create_pin(client)
    client.post(
        f"/api/v1/feedback/comments/{pin['id']}/attachment",
        files={"file": ("shot.png", png, "image/png")},
    )
    keys = [key for bucket, key in fake_s3.store if bucket == cfg.audio_bucket]
    assert keys == [expected]


@pytest.mark.requirement("FBSYNC-13618")
def test_r2_push_observes_committed_attachment_without_comments_lock(
    client: TestClient,
    tmp_path: Path,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] R2 starts [then] local attachment state is committed and unlocked, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    pin = _create_pin(client)
    first = _png(color=(1, 2, 3))
    replacement = _png(color=(9, 8, 7))
    initial = client.post(
        f"/api/v1/feedback/comments/{pin['id']}/attachment",
        files={"file": ("first.png", first, "image/png")},
    )
    assert initial.status_code == 201, initial.text

    loop_seen: list[bool] = []
    lock_available: list[bool] = []
    observed_attachment: list[dict] = []
    observed_local_bytes: list[bytes] = []
    observed_old_file_absent: list[bool] = []
    real_head = fake_s3.head_object

    def _observed_head(bucket: str, key: str):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            loop_seen.append(False)
        else:
            loop_seen.append(True)
        acquired = feedback_attachments._COMMENTS_LOCK.acquire(blocking=False)
        lock_available.append(acquired)
        try:
            payload = json.loads((tmp_path / "feedback" / "comments.json").read_text(encoding="utf-8"))
            observed_attachment.append(payload["comments"][0]["attachment"])
            current_path = tmp_path / "feedback" / "attachments" / f"{observed_attachment[-1]['id']}.png"
            observed_local_bytes.append(current_path.read_bytes())
            observed_old_file_absent.append(
                not (tmp_path / "feedback" / "attachments" / f"{initial.json()['attachment']['id']}.png").exists()
            )
        finally:
            if acquired:
                feedback_attachments._COMMENTS_LOCK.release()
        return real_head(bucket, key)

    monkeypatch.setattr(fake_s3, "head_object", _observed_head)
    uploaded = client.post(
        f"/api/v1/feedback/comments/{pin['id']}/attachment",
        files={"file": ("replacement.png", replacement, "image/png")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment = uploaded.json()["attachment"]
    assert loop_seen == [False]
    assert lock_available == [True]
    assert observed_attachment == [attachment]
    assert observed_local_bytes == [replacement]
    assert observed_old_file_absent == [True]
    assert (tmp_path / "feedback" / "attachments" / f"{attachment['id']}.png").read_bytes() == replacement
    assert not (tmp_path / "feedback" / "attachments" / f"{initial.json()['attachment']['id']}.png").exists()
    key = asset_object_key(hashlib.sha256(replacement).hexdigest())
    assert fake_s3.store[(cfg.audio_bucket, key)][0] == replacement


@pytest.mark.requirement("FBSYNC-13618")
def test_stalled_r2_head_does_not_block_health_or_comment_mutation(
    client: TestClient,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] R2 HEAD stalls [then] health and pin writes still finish, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    entered = threading.Event()
    release = threading.Event()
    real_head = fake_s3.head_object

    def _stalled_head(bucket: str, key: str):
        entered.set()
        release.wait(10)
        return real_head(bucket, key)

    monkeypatch.setattr(fake_s3, "head_object", _stalled_head)
    with client:
        pin = _create_pin(client)
        png = _png(color=(4, 5, 6))
        with ThreadPoolExecutor(max_workers=3) as pool:
            upload_future = pool.submit(
                client.post,
                f"/api/v1/feedback/comments/{pin['id']}/attachment",
                files={"file": ("shot.png", png, "image/png")},
            )
            try:
                assert entered.wait(10), "the R2 HEAD did not start"
                health_future = pool.submit(client.get, "/api/v1/health/live")
                mutation_future = pool.submit(
                    client.patch,
                    f"/api/v1/feedback/comments/{pin['id']}",
                    json={"status": "issued"},
                )
                assert health_future.result(5).status_code == 200
                assert mutation_future.result(5).status_code == 200
                assert entered.is_set()
                assert not release.is_set()
                assert not upload_future.done()
            finally:
                release.set()
            uploaded = upload_future.result(10)
        assert uploaded.status_code == 201, uploaded.text
        attachment_id = uploaded.json()["attachment"]["id"]
        assert client.get(f"/api/v1/feedback/attachments/{attachment_id}").content == png
        key = asset_object_key(hashlib.sha256(png).hexdigest())
        assert fake_s3.store[(cfg.audio_bucket, key)][0] == png


@pytest.mark.requirement("FBSYNC-13618")
def test_replaced_attachment_can_finish_after_its_local_file_is_deleted(
    client: TestClient,
    tmp_path: Path,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[if] a pending upload is replaced [then] both local uploads succeed, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    caplog.set_level(logging.WARNING, logger=feedback_attachments.log.name)
    first_png = _png(color=(7, 8, 9))
    second_png = _png(color=(10, 11, 12))
    first_key = asset_object_key(hashlib.sha256(first_png).hexdigest())
    first_head_entered = threading.Event()
    release_first_head = threading.Event()
    real_head = fake_s3.head_object

    def _pause_first_head(bucket: str, key: str):
        if key == first_key and not first_head_entered.is_set():
            first_head_entered.set()
            release_first_head.wait(10)
        return real_head(bucket, key)

    monkeypatch.setattr(fake_s3, "head_object", _pause_first_head)
    with client:
        pin = _create_pin(client)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first_future = pool.submit(
                client.post,
                f"/api/v1/feedback/comments/{pin['id']}/attachment",
                files={"file": ("first.png", first_png, "image/png")},
            )
            try:
                assert first_head_entered.wait(10), "the first R2 HEAD did not start"
                comments_path = tmp_path / "feedback" / "comments.json"
                first_attachment_id = json.loads(comments_path.read_text(encoding="utf-8"))["comments"][0][
                    "attachment"
                ]["id"]
                second_future = pool.submit(
                    client.post,
                    f"/api/v1/feedback/comments/{pin['id']}/attachment",
                    files={"file": ("second.png", second_png, "image/png")},
                )
                second = second_future.result(10)
                assert second.status_code == 201, second.text
                second_attachment = second.json()["attachment"]
                assert second_attachment["id"] != first_attachment_id
                assert client.get(second_attachment["url"]).content == second_png
                assert not (tmp_path / "feedback" / "attachments" / f"{first_attachment_id}.png").exists()
            finally:
                release_first_head.set()
            first = first_future.result(10)
        assert first.status_code == 201, first.text
        current = client.get("/api/v1/feedback/comments").json()["comments"][0]["attachment"]
        assert current["id"] == second_attachment["id"]
        assert current["content_hash"] == hashlib.sha256(second_png).hexdigest()
        assert f"{first_attachment_id}.png" in caplog.text


@pytest.mark.requirement("FBSYNC-13618")
def test_missing_pin_does_not_schedule_feedback_attachment_r2_push(
    client: TestClient,
    tmp_path: Path,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] the target pin is missing [then] no local file or R2 call exists, [else stop]."""
    _wire_r2_push(monkeypatch, cfg, fake_s3)
    with client:
        response = client.post(
            "/api/v1/feedback/comments/missing-pin/attachment",
            files={"file": ("shot.png", _png(), "image/png")},
        )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "COMMENT_NOT_FOUND"
    assert not (tmp_path / "feedback" / "attachments").exists()
    assert fake_s3.head_calls == []
    assert fake_s3.put_calls == []
