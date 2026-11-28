"""Shared helpers for :mod:`tests.cloudsync.test_asset_tier_writes` and siblings.

Split out of ``test_asset_tier_writes.py`` (issue #11063, parent #1390).
"""

from __future__ import annotations

import hashlib
import sqlite3

from apps.cloud import asset_store, transfer_status

from .conftest import InMemoryAssetS3


class _ObservingTransferS3(InMemoryAssetS3):
    """Consume the production progress body while observing its real ledger."""

    def __init__(self, stable_id: str) -> None:
        super().__init__()
        self.stable_id = stable_id
        self.snapshots: list[transfer_status.CloudTransfer] = []

    def put_object_if_none_match(self, bucket: str, key: str, body):
        first = transfer_status.transfer_for(self.stable_id)
        assert first is not None
        self.snapshots.append(first)
        chunks: list[bytes] = []
        while chunk := body.read(4):
            chunks.append(chunk)
            current = transfer_status.transfer_for(self.stable_id)
            assert current is not None
            self.snapshots.append(current)
        return super().put_object_if_none_match(bucket, key, b"".join(chunks))


class _ObservingDownloadS3(InMemoryAssetS3):
    """Observe download transfer ledger while serving GET bytes."""

    def __init__(self, stable_id: str, body: bytes, bucket: str) -> None:
        super().__init__()
        self.stable_id = stable_id
        self.snapshots: list[transfer_status.CloudTransfer] = []
        digest = hashlib.sha256(body).hexdigest()
        key = asset_store.asset_object_key(digest)
        self.store[(bucket, key)] = (body, self._etag(body))

    def get_object(self, bucket: str, key: str):
        first = transfer_status.transfer_for(self.stable_id)
        assert first is not None
        self.snapshots.append(first)
        result = super().get_object(bucket, key)
        current = transfer_status.transfer_for(self.stable_id)
        assert current is not None
        self.snapshots.append(current)
        return result


def _changelog(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    return [
        (str(r[0]), str(r[1]), str(r[2]))
        for r in conn.execute("SELECT table_name, row_pk, origin_device_id FROM local_changelog ORDER BY seq")
    ]
