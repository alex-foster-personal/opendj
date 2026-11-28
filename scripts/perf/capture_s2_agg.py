"""Pure aggregation for S2 press-to-audible KPI capture.

Press rows may carry ``labels.capture_id``; scoring keeps only complete presses
whose id matches ``CaptureMeta.capture_id`` (unlabeled rows belong to that session).
"""

from __future__ import annotations

from typing import Any, TypedDict

from scripts.perf.capture_kpi_ledger import (
    CaptureMeta,
    build_row,
    withheld_row,
)


class PressStages(TypedDict, total=False):
    press_to_schedule_ms: float
    scheduled_offset_ms: float
    input_to_audible_ms: float
    input_to_output_ms: float
    base_latency_ms: float
    output_latency_ms: float


class PerfPressRow(TypedDict, total=False):
    kind: str
    deck: int | None
    stages: PressStages
    labels: dict[str, str]


S2_KPI = "input_to_audible_ms_p99"
#: LATENCY-10437: a press row's ``schedule_reason`` label. ``sync-join`` rows waited
#: for Beat Sync's shared launch time, a product choice rather than latency, so the
#: p99 excludes them; rows with no label (older clients) still count.
SCHEDULE_REASON_LABEL = "schedule_reason"
CAPTURE_ID_LABEL = "capture_id"
SYNC_JOIN = "sync-join"
FLOOR_KPI = "audio_output_device_floor_ms"
S2_UNIT = "ms"
S2_METHOD_TEMPLATE = (
    "Playwright {engine} ipc.dispatch play/pause with performance.now() pressT0Ms; "
    "nearest-rank p99 of transport-schedule-press input_to_output_ms "
    "(press + scheduled offset + device floor); autosync off"
)


def nearest_rank_p99(values: list[float]) -> float:
    """Nearest-rank p99, matching scripts/diagnostics/probe_log_store.py."""
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * 0.99)))
    return ordered[index]


def _is_finite_positive(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def counts_as_sample(press: dict[str, Any]) -> bool:
    """True when a press row may contribute to the p99 sample."""
    if press.get("kind") != "transport-schedule-press":
        return False
    stages = press.get("stages")
    if not isinstance(stages, dict):
        return False
    if not _is_finite_positive(stages.get("input_to_output_ms")):
        return False
    if not _is_finite_positive(stages.get("base_latency_ms")):
        return False
    if not _is_finite_positive(stages.get("output_latency_ms")):
        return False
    labels = press.get("labels")
    if not isinstance(labels, dict) or labels.get("latency_floor") != "complete":
        return False
    return labels.get(SCHEDULE_REASON_LABEL) != SYNC_JOIN


def _is_complete_sync_join(press: dict[str, Any]) -> bool:
    """A row that would have counted but for its ``sync-join`` label."""
    labels = press.get("labels")
    if not isinstance(labels, dict) or labels.get(SCHEDULE_REASON_LABEL) != SYNC_JOIN:
        return False
    return counts_as_sample({**press, "labels": {**labels, SCHEDULE_REASON_LABEL: "immediate"}})


def schedule_reason_note(presses: list[dict[str, Any]]) -> str:
    """How many complete rows the sync-join rule excluded, and how many sampled rows lacked the label."""
    excluded = sum(1 for press in presses if _is_complete_sync_join(press))
    unlabelled = sum(
        1 for press in presses if counts_as_sample(press) and SCHEDULE_REASON_LABEL not in (press.get("labels") or {})
    )
    return f"{excluded} sync-join rows excluded; {unlabelled} rows lacked schedule_reason"


def filter_complete_presses(presses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [press for press in presses if counts_as_sample(press)]


def press_capture_id(press: dict[str, Any]) -> str | None:
    """``labels.capture_id`` when the ring tags a press with its capture session."""
    labels = press.get("labels")
    if not isinstance(labels, dict):
        return None
    raw = labels.get(CAPTURE_ID_LABEL)
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw.strip()


def filter_complete_presses_for_capture(
    presses: list[dict[str, Any]],
    capture_id: str,
) -> list[dict[str, Any]]:
    """Complete presses belonging to ``capture_id``; unlabeled rows stay in the current session."""
    return [press for press in filter_complete_presses(presses) if press_capture_id(press) in (None, capture_id)]


def device_floor_ms(sample: dict[str, Any]) -> float:
    stages = sample["stages"]
    base = stages["base_latency_ms"]
    output = stages["output_latency_ms"]
    return round(float(base) + float(output), 2)


def _method(engine: str) -> str:
    return S2_METHOD_TEMPLATE.format(engine=engine or "unknown")


def withheld_rows(reason: str, meta: CaptureMeta, *, engine: str = "unknown") -> list[dict[str, Any]]:
    method = _method(engine)
    return [
        withheld_row(kpi=S2_KPI, unit=S2_UNIT, method=method, meta=meta, reason=reason),
        withheld_row(kpi=FLOOR_KPI, unit=S2_UNIT, method=method, meta=meta, reason=reason),
    ]


def presses_to_ledger_rows(
    result: dict[str, Any] | None,
    meta: CaptureMeta,
    *,
    requested_presses: int = 32,
) -> list[dict[str, Any]]:
    """Convert a Playwright capture result into one or two ledger rows."""
    engine = "unknown"
    if isinstance(result, dict):
        raw_engine = result.get("engine")
        if isinstance(raw_engine, str) and raw_engine.strip():
            engine = raw_engine.strip()

    if result is None:
        return withheld_rows(
            "playwright capture did not write KPI_CAPTURE_RESULT",
            meta,
            engine=engine,
        )

    if result.get("ok") is not True:
        reason = result.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            reason = "S2 capture failed without a reason"
        return withheld_rows(reason, meta, engine=engine)

    raw_presses = result.get("presses")
    if not isinstance(raw_presses, list):
        return withheld_rows("S2 capture returned no press rows", meta, engine=engine)

    samples = filter_complete_presses_for_capture(raw_presses, meta.capture_id)
    if len(samples) < requested_presses:
        return withheld_rows(
            (f"fewer than {requested_presses} complete-floor ordinary presses (got {len(samples)})"),
            meta,
            engine=engine,
        )

    scored = samples[:requested_presses]
    values = [float(item["stages"]["input_to_output_ms"]) for item in scored]
    p99 = nearest_rank_p99(values)
    floor = device_floor_ms(scored[-1])
    method = f"{_method(engine)}; {schedule_reason_note(raw_presses)}"
    note = f"n={requested_presses} presses, nearest-rank p99; engine={engine}; audio_output_device_floor_ms={floor}"
    return [
        build_row(
            kpi=S2_KPI,
            value=p99,
            unit=S2_UNIT,
            method=method,
            meta=meta,
            note=note,
        ),
        build_row(
            kpi=FLOOR_KPI,
            value=floor,
            unit=S2_UNIT,
            method=method,
            meta=meta,
            note=note,
        ),
    ]
