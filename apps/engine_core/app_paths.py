"""Path constants for engine chassis routes (no FastAPI / webui imports)."""

from __future__ import annotations

API_PREFIX: str = "/api/v1"
PROGRESS_PREFIX: str = f"{API_PREFIX}/progress"
HEALTH_PATH: str = f"{API_PREFIX}/health"
EVENTS_PATH: str = f"{API_PREFIX}/events"

# 4x margin under lock.HEARTBEAT_TTL_S, so a single slow tick never makes a
# live engine look abandoned.
HEARTBEAT_INTERVAL_S: float = 30.0
