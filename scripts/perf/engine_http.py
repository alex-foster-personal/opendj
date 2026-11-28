"""Engine HTTP helpers shared by the perf capture scripts.

`http_json` returns `(status, payload)` for any HTTP answer, keeping the
error body (parsed JSON, or raw text when it is not JSON), and maps every
transport failure to `ConnectionError`. `probe_engine` is the health check
built on it. Moved verbatim out of capture_boot_library.py and
capture_build_identity.py, which carried identical copies.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

PROBE_TIMEOUT_S = 10.0


def http_json(method: str, url: str, timeout_s: float = PROBE_TIMEOUT_S) -> tuple[int, Any]:
    request = Request(url, headers={"Accept": "application/json"}, method=method)
    try:
        with urlopen(request, timeout=timeout_s) as response:
            raw = response.read().decode("utf-8")
            payload = json.loads(raw) if raw else None
            return response.status, payload
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw
        return exc.code, payload
    except URLError as exc:
        raise ConnectionError(str(exc.reason)) from exc
    except OSError as exc:
        raise ConnectionError(f"{type(exc).__name__}: {exc}") from exc


def probe_engine(engine: str, timeout_s: float = PROBE_TIMEOUT_S) -> str | None:
    try:
        status, _payload = http_json("GET", f"{engine.rstrip('/')}/api/v1/health", timeout_s=timeout_s)
    except ConnectionError as exc:
        return f"engine unreachable: {exc}"
    if status != 200:
        return f"engine health returned HTTP {status}"
    return None
