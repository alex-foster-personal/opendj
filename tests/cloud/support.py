"""Shared helpers for apps.cloud unit tests (no network)."""

from __future__ import annotations

from apps.cloud.config import CloudConfig


def make_cloud_config(hostname: str = "host-a") -> CloudConfig:
    """Minimal CloudConfig for lock, replicate and s3_audio tests."""
    return CloudConfig(
        r2_account_id="acct",
        r2_access_key_id="id",
        r2_secret_access_key="secret",
        state_bucket="test-state",
        audio_bucket="test-audio",
        hostname=hostname,
        bind_host="127.0.0.1",
    )
