"""Read model for the top-bar performance card rows (PLATFORM-14669, issue #12354).

Mirrors the pure ``perfReadoutRows()`` in
``apps/webui/frontend/src/lib/rb/perf-readout-card.ts``: one row per compact
readout (Hz, prefetch count, waveform stutter, memory) carrying the same key,
name and explainer, with the value rebuilt from the last client sample the page
posted to ``POST /api/v1/performance/telemetry/client-samples``. A value the
sample does not carry prints the same ``--`` placeholder the readout shows and
the row says ``available: false``.

When the sample carries the ``readout_rows`` the page itself drew (posted with
the sample, PERFREADOUT-12579), those rows are served as posted instead, so the
card agrees with the UI (issue #15760); the rebuild is only the fallback.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, TypedDict

PerfReadoutKey = Literal["hz", "cache", "waveform", "memory"]

UNAVAILABLE_TEXT = "--"
PCM_ONLY_MARKER = "*"

# Same text as PERF_READOUT_EXPLAINERS in perf-readout-card.ts; a test pins them equal.
PERF_READOUT_EXPLAINERS: dict[PerfReadoutKey, tuple[str, str]] = {
    "hz": (
        "Audio publish rate (Hz)",
        "How many times a second the audio clock publishes to the screen while a deck is "
        "audible, like game FPS; good is 45 or more (orange under 45, red under 30), and -- "
        "means nothing is playing.",
    ),
    "cache": (
        "Prefetched tracks",
        "Tracks already decoded into memory so they load instantly; any number up to the cap "
        "is fine, 0 just means nothing is prefetched yet.",
    ),
    "waveform": (
        "Waveform stutters",
        "Late waveform paint frames in the last measured window (visual only, not audio "
        "glitches); good is W0, and W-- means no waveform has drawn yet so nothing is measured.",
    ),
    "memory": (
        "Memory (MB)",
        "Approximate memory of this page (decoded audio plus JS heap where the browser reports "
        "it) plus the engine and sidecar processes the engine measured in its own process tree; "
        "the orange and red bands judge this page alone.",
    ),
}


class PerfReadoutRow(TypedDict):
    """One card row as the top bar shows it, plus whether its source was reported."""

    key: PerfReadoutKey
    name: str
    value: str
    explainer: str
    detail: str
    available: bool


def _row(key: PerfReadoutKey, value: str, detail: str, *, available: bool) -> PerfReadoutRow:
    """Build one row with its static name and explainer."""
    name, explainer = PERF_READOUT_EXPLAINERS[key]
    return {
        "key": key,
        "name": name,
        "value": value,
        "explainer": explainer,
        "detail": detail,
        "available": available,
    }


def _number(sample: Mapping[str, object], field: str) -> float | None:
    """A non-negative number field of the sample, or None when absent or not numeric."""
    value = sample.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _hz_row(sample: Mapping[str, object]) -> PerfReadoutRow:
    """Hz readout: the rounded publish rate, ``--`` while nothing is audible."""
    hz = _number(sample, "audio_health_hz")
    if hz is None:
        return _row("hz", UNAVAILABLE_TEXT, "no audible deck in the last sample", available=False)
    level = sample.get("audio_health_level")
    return _row("hz", f"{round(hz)}", f"{hz:.1f} Hz publish rate, level {level}", available=True)


def _cache_row(sample: Mapping[str, object]) -> PerfReadoutRow:
    """Prefetch readout: the count of decoded tracks held in memory."""
    count = _number(sample, "prefetch_count")
    if count is None:
        return _row("cache", UNAVAILABLE_TEXT, "prefetch count not reported", available=False)
    mb = _number(sample, "prefetch_mb") or 0.0
    return _row("cache", f"{int(count)}", f"{int(count)} tracks prefetched, ~{round(mb)} MB", available=True)


def _waveform_row(sample: Mapping[str, object]) -> PerfReadoutRow:
    """Waveform readout: the client sample does not carry stutters, so it is always ``W--``."""
    del sample
    return _row(
        "waveform",
        f"W{UNAVAILABLE_TEXT}",
        "waveform stutters are not part of the client sample",
        available=False,
    )


def _memory_row(sample: Mapping[str, object]) -> PerfReadoutRow:
    """Memory readout: this page's heap plus decoded PCM, PCM only (``*``) without a heap."""
    pcm = _number(sample, "pcm_estimated_mb")
    if pcm is None:
        return _row("memory", UNAVAILABLE_TEXT, "page memory not reported", available=False)
    heap = _number(sample, "js_heap_mb")
    if heap is None:
        total = round(pcm)
        return _row(
            "memory",
            f"{total}M{PCM_ONLY_MARKER}",
            f"this page ~{total} MB (decoded PCM only; JS heap not readable); "
            "engine processes: GET /api/v1/performance/telemetry/processes",
            available=True,
        )
    total = round(pcm + heap)
    return _row(
        "memory",
        f"{total}M",
        f"this page ~{total} MB (JS heap {round(heap)} MB + decoded PCM {round(pcm)} MB); "
        "engine processes: GET /api/v1/performance/telemetry/processes",
        available=True,
    )


_POSTED_TEXT_FIELDS = ("name", "value", "explainer", "detail")


def _posted_row(row: object) -> PerfReadoutRow | None:
    """One posted card row in the :class:`PerfReadoutRow` shape, or None when malformed.

    The page's row carries no ``available`` flag, so it is read off the value: a
    row is unavailable exactly when it prints the ``--`` placeholder, the same
    rule the rebuilt rows follow.
    """
    if not isinstance(row, Mapping):
        return None
    key = row.get("key")
    if key not in PERF_READOUT_EXPLAINERS:
        return None
    texts = [row.get(field) for field in _POSTED_TEXT_FIELDS]
    if not all(isinstance(text, str) for text in texts):
        return None
    name, value, explainer, detail = (str(text) for text in texts)
    return {
        "key": key,
        "name": name,
        "value": value,
        "explainer": explainer,
        "detail": detail,
        "available": UNAVAILABLE_TEXT not in value,
    }


def _posted_rows(sample: Mapping[str, object]) -> list[PerfReadoutRow] | None:
    """The sample's posted ``readout_rows`` in posted order, or None when absent, empty or malformed."""
    rows = sample.get("readout_rows")
    if not isinstance(rows, list) or not rows:
        return None
    posted = [_posted_row(row) for row in rows]
    if any(row is None for row in posted):
        return None
    return [row for row in posted if row is not None]


def perf_card_rows(sample: Mapping[str, object] | None) -> list[PerfReadoutRow]:
    """One row per compact readout; every row unavailable with no sample.

    The rows the page posted with the sample win, unchanged and in posted order;
    without them the rows are rebuilt from the sample's raw fields.
    """
    if sample is None:
        return [
            _row(
                key,
                f"W{UNAVAILABLE_TEXT}" if key == "waveform" else UNAVAILABLE_TEXT,
                "no client sample yet",
                available=False,
            )
            for key in PERF_READOUT_EXPLAINERS
        ]
    posted = _posted_rows(sample)
    if posted is not None:
        return posted
    return [_hz_row(sample), _cache_row(sample), _waveform_row(sample), _memory_row(sample)]
