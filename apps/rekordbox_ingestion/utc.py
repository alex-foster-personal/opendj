"""UTC timestamps for rekordbox-ingestion reports and backups."""

from __future__ import annotations

import datetime as dt

BACKUP_STAMP_FMT = "%Y%m%dT%H%M%SZ"
LOG_STAMP_FMT = "%H:%M:%SZ"
REPORT_STAMP_FMT = BACKUP_STAMP_FMT


def utc_stamp(fmt: str) -> str:
    return dt.datetime.now(dt.UTC).strftime(fmt)
