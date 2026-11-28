"""Three-host analysis-bench parity tables and promotion gates.

Fixture-bearing host reports use an additive ``decoder`` object and a
``fixtures`` map. Each host column has the shape ``{"identity": {"system",
"machine", "wsl", "node"}, "scorer_version": str, "bundle": {"lane",
"version", "bundle_id"}, "arms": object, "decoder": {"name", "version"},
"fixtures": {stable_id: {"decode_fingerprint": str, "sidecar": object}}``.
The sidecar uses seconds for beat timestamps, ordinary BPM, Camelot/Open Key
key fields, LUFS, and dBTP. The lane-required group is mandatory; any other
group present in one host is also required on every host. ``no_tonal_center``
is the only valid explicit absence. Missing evidence renders ``pending`` and
is never promotable; malformed values raise ``RoundError``. Summary-only
legacy reports remain renderable and appendable as ``pending``. Comparisons are
pairwise over macOS/Linux, macOS/Windows, and Linux/Windows; tolerance
boundaries are inclusive with a 1e-9 float slack, and beat distance is the
symmetric worst nearest-neighbour distance in milliseconds. A matching report
must carry all three nonempty, identical fixture-id sets.
"""

from __future__ import annotations

import math
import os
import platform
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from apps.analysis import pcm_fingerprint
from apps.analysis_bench.rounds import _HEADING_RE, RoundError
from apps.analysis_bench.scorers import beatgrid, key_lane, loudness_lane

HOST_MACOS_ARM64 = "macos_arm64"
HOST_LINUX_X86_64 = "linux_x86_64"
HOST_WINDOWS_X86_64 = "windows_x86_64"
REQUIRED_HOST_COLUMNS: tuple[str, ...] = (HOST_MACOS_ARM64, HOST_LINUX_X86_64, HOST_WINDOWS_X86_64)
COLUMN_TITLES: dict[str, str] = {
    HOST_MACOS_ARM64: "macOS arm64",
    HOST_LINUX_X86_64: "Linux x86_64",
    HOST_WINDOWS_X86_64: "Windows x86_64 native",
}
PARITY_ROW_LABEL = "parity"
PARITY_PASS = "PASS"
PARITY_FAIL = "FAIL"
PARITY_PENDING = "pending"
PARITY_TOLERANCE_NOTE = (
    f"beats {beatgrid.PARITY_BEATS_TOLERANCE_MS:g} ms, BPM {beatgrid.BPM_EXACT_TOL:g}, key equal, "
    f"LUFS {loudness_lane.PARITY_LUFS_TOLERANCE_LU:g} LU, "
    f"dBTP {loudness_lane.PARITY_DBTP_TOLERANCE_DB:g} dB"
)
_PAIRINGS: tuple[tuple[str, str], ...] = (
    (HOST_MACOS_ARM64, HOST_LINUX_X86_64),
    (HOST_MACOS_ARM64, HOST_WINDOWS_X86_64),
    (HOST_LINUX_X86_64, HOST_WINDOWS_X86_64),
)
_GROUP_FIELDS: dict[str, tuple[str, ...]] = {
    "beats": ("beats", "bpm"),
    "key": ("key_camelot", "key_openkey", "no_tonal_center"),
    "loudness": ("integrated_lufs", "true_peak_dbtp"),
}
_EPS = 1e-9


@dataclass(frozen=True)
class HostIdentity:
    """One machine posting into the round-table matrix."""

    system: str
    machine: str
    wsl: bool = False
    node: str = ""

    def column_key(self) -> str:
        system = self.system.lower()
        machine = "x86_64" if self.machine.lower() == "amd64" else self.machine.lower()
        if system == "darwin":
            return HOST_MACOS_ARM64
        if system == "linux":
            return HOST_LINUX_X86_64
        if system == "windows":
            return HOST_WINDOWS_X86_64
        raise RoundError(
            f"unsupported host identity {self.node} ({system} {machine}); round tables accept only "
            "macOS arm64, Linux x86_64 and Windows x86_64 native"
        )


@dataclass(frozen=True)
class FingerprintMismatch:
    stable_id: str
    left_column: str
    right_column: str
    left_fingerprint: str
    right_fingerprint: str
    left_decoder: str
    right_decoder: str


@dataclass(frozen=True)
class SidecarMismatch:
    stable_id: str
    metric: str
    detail: str
    left_column: str = ""
    right_column: str = ""


@dataclass
class HostFixtureParityResult:
    """Deterministic outcome of comparing all fixture host pairs."""

    comparable: bool = False
    status: str = PARITY_PENDING
    fingerprint_mismatches: list[FingerprintMismatch] = field(default_factory=list)
    sidecar_mismatches: list[SidecarMismatch] = field(default_factory=list)
    incomplete_evidence: list[SidecarMismatch] = field(default_factory=list)
    column_ok: dict[str, bool] = field(default_factory=dict)

    @property
    def issues(self) -> list[FingerprintMismatch | SidecarMismatch]:
        issues: list[FingerprintMismatch | SidecarMismatch] = [
            *self.fingerprint_mismatches,
            *self.sidecar_mismatches,
            *self.incomplete_evidence,
        ]
        pair_order = {pair: index for index, pair in enumerate(_PAIRINGS)}
        metric_order = {"fingerprint": 0, "beats": 1, "bpm": 2, "key": 3, "lufs": 4, "dbtp": 5}

        def issue_key(issue: FingerprintMismatch | SidecarMismatch) -> tuple[str, int, int, str, str]:
            left = issue.left_column
            right = issue.right_column
            pair = pair_order.get((left, right), pair_order.get((right, left), len(_PAIRINGS)))
            metric = "fingerprint" if isinstance(issue, FingerprintMismatch) else issue.metric
            return (issue.stable_id, pair, metric_order.get(metric, len(metric_order)), left, right)

        return sorted(issues, key=issue_key)

    @property
    def ok(self) -> bool:
        return self.status == PARITY_PASS

    def parity_row_cells(self) -> tuple[str, str, str]:
        if self.status == PARITY_PENDING:
            return (PARITY_PENDING, PARITY_PENDING, PARITY_PENDING)
        if self.status == PARITY_PASS:
            return (PARITY_PASS, PARITY_PASS, PARITY_PASS)
        return tuple(
            f"🔴 {PARITY_FAIL}" if not self.column_ok.get(column, False) else PARITY_PASS
            for column in REQUIRED_HOST_COLUMNS
        )  # type: ignore[return-value]


def detect_wsl() -> bool:
    """True when this Linux process is WSL rather than a native x86_64 host."""
    if platform.system().lower() != "linux":
        return False
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def current_host_identity() -> HostIdentity:
    return HostIdentity(platform.system().lower(), platform.machine().lower(), detect_wsl(), platform.node())


def identity_from_mapping(payload: dict[str, Any]) -> HostIdentity:
    if not isinstance(payload, dict):
        raise RoundError("host identity must be an object")
    return HostIdentity(
        system=str(payload.get("system", "")).lower(),
        machine=str(payload.get("machine", "")).lower(),
        wsl=bool(payload.get("wsl", False)),
        node=str(payload.get("node", "")),
    )


def validate_column_identity(column: str, identity: HostIdentity) -> None:
    machine = "x86_64" if identity.machine.lower() == "amd64" else identity.machine.lower()
    system = identity.system.lower()
    expected = {
        HOST_MACOS_ARM64: ("darwin", "arm64"),
        HOST_LINUX_X86_64: ("linux", "x86_64"),
        HOST_WINDOWS_X86_64: ("windows", "x86_64"),
    }[column]
    if (system, machine) != expected:
        raise RoundError(f"{COLUMN_TITLES[column]} column requires {expected[0]} {expected[1]}, got {system} {machine}")
    if column == HOST_WINDOWS_X86_64 and identity.wsl:
        raise RoundError(
            "Windows column must be native x86_64, not WSL; bench runs on WSL read bundles from the Linux filesystem"
        )


def _candidate_fixed_f(arms: dict[str, Any]) -> str:
    for arm in arms.values():
        if arm.get("role") != "candidate":
            continue
        fixed = arm.get("fixed") or {}
        value = fixed.get("f_measure_mean")
        if value is None:
            value = ((arm.get("payload") or {}).get("fixed") or {}).get("f_measure_mean")
        if value is not None:
            return f"{float(value):.3f}"
    return "-"


def _arm_role_map(arms: dict[str, Any]) -> dict[str, str | None]:
    if not isinstance(arms, dict):
        raise RoundError("arms must be an object")
    if any(not isinstance(arm, dict) for arm in arms.values()):
        raise RoundError("every arm must be an object")
    return {name: arm.get("role") for name, arm in sorted(arms.items())}


def validate_host_reports(host_reports: dict[str, Any], *, report: dict[str, Any]) -> None:
    """Validate host columns, identities, scorer, bundle and arm provenance."""
    if not isinstance(host_reports, dict):
        raise RoundError("host_reports must be an object")
    if not isinstance(report, dict):
        raise RoundError("round report must be an object")
    missing = [key for key in REQUIRED_HOST_COLUMNS if key not in host_reports]
    if missing:
        names = ", ".join(COLUMN_TITLES[key] for key in missing)
        raise RoundError(
            f"round table is missing host column(s) {names}; all three hosts are required before a round can post"
        )
    report_scorer = report.get("scorer_version")
    if not report_scorer:
        raise RoundError("report has no scorer_version; host columns cannot be validated")
    report_bundle = report.get("bundle") or {}
    if not isinstance(report_bundle, dict):
        raise RoundError("round report bundle must be an object")
    report_arm_map = _arm_role_map(report.get("arms") or {})
    for column in REQUIRED_HOST_COLUMNS:
        title = COLUMN_TITLES[column]
        entry = host_reports[column]
        if not isinstance(entry, dict):
            raise RoundError(f"host report for {title} is not an object")
        validate_column_identity(column, identity_from_mapping(entry.get("identity") or entry.get("host") or {}))
        arms = entry.get("arms")
        if not isinstance(arms, dict) or not arms:
            raise RoundError(
                f"host report for {title} has no measured arms; each host column must carry that host's own scores"
            )
        if entry.get("scorer_version") != report_scorer:
            raise RoundError(
                f"host report for {title} has scorer {entry.get('scorer_version')!r}, but this round uses scorer {report_scorer!r}"
            )
        entry_bundle = entry.get("bundle") or {}
        if not isinstance(entry_bundle, dict):
            raise RoundError(f"host report for {title} bundle must be an object")
        for key in ("bundle_id", "lane"):
            if entry_bundle.get(key) != report_bundle.get(key):
                raise RoundError(
                    f"host report for {title} has bundle {key} {entry_bundle.get(key)!r}, but this round uses {report_bundle.get(key)!r}"
                )
        if ("version" in report_bundle or "version" in entry_bundle) and entry_bundle.get(
            "version"
        ) != report_bundle.get("version"):
            raise RoundError(
                f"host report for {title} has bundle version {entry_bundle.get('version')!r}, "
                f"but this round uses {report_bundle.get('version')!r}"
            )
        if _arm_role_map(arms) != report_arm_map:
            raise RoundError(
                f"host report for {title} arm set {_arm_role_map(arms)!r} does not match this round's arms {report_arm_map!r}"
            )


def _host_decoder_label(column: str, entry: dict[str, Any]) -> str:
    decoder = entry.get("decoder")
    title = COLUMN_TITLES[column]
    if not isinstance(decoder, dict):
        raise RoundError(f"host report for {title} has no decoder version for parity reporting")
    name, version = decoder.get("name"), decoder.get("version")
    if not isinstance(name, str) or not name.strip() or not isinstance(version, str) or not version.strip():
        raise RoundError(f"host report for {title} has no decoder version for parity reporting")
    if name.strip() not in {"odj-audio", "ffmpeg"}:
        raise RoundError(f"host report for {title} has unsupported decoder name {name!r}")
    return f"{name.strip()} {version.strip()}"


def _fixture_sidecar_payload(fixture: Any, *, stable_id: str, column: str) -> dict[str, Any]:
    if not isinstance(fixture, dict):
        raise RoundError(f"fixture {stable_id!r} on {COLUMN_TITLES[column]} is not an object")
    if "sidecar" in fixture:
        sidecar = fixture["sidecar"]
        if not isinstance(sidecar, dict):
            raise RoundError(f"fixture {stable_id!r} on {COLUMN_TITLES[column]} has a malformed sidecar")
        return dict(sidecar)
    keys = _GROUP_FIELDS["beats"] + _GROUP_FIELDS["key"] + _GROUP_FIELDS["loudness"]
    return {key: fixture[key] for key in keys if key in fixture}


def _required_host_entries(host_reports: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if not isinstance(host_reports, dict):
        raise RoundError("host_reports must be an object")
    missing = [column for column in REQUIRED_HOST_COLUMNS if column not in host_reports]
    if missing:
        names = ", ".join(COLUMN_TITLES[column] for column in missing)
        raise RoundError(f"host reports are missing required column(s) {names}")
    if any(not isinstance(host_reports[column], dict) for column in REQUIRED_HOST_COLUMNS):
        bad = next(column for column in REQUIRED_HOST_COLUMNS if not isinstance(host_reports[column], dict))
        raise RoundError(f"host report for {COLUMN_TITLES[bad]} is not an object")
    return {column: host_reports[column] for column in REQUIRED_HOST_COLUMNS}


def _fixture_maps(host_reports: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    entries = _required_host_entries(host_reports)
    if not any("fixtures" in entries[column] for column in REQUIRED_HOST_COLUMNS):
        return None
    maps: dict[str, dict[str, Any]] = {}
    key_sets: list[frozenset[str]] = []
    for column in REQUIRED_HOST_COLUMNS:
        fixtures = entries[column].get("fixtures")
        if not isinstance(fixtures, dict) or not fixtures:
            raise RoundError(f"host report for {COLUMN_TITLES[column]} has missing or empty fixture evidence")
        if any(not isinstance(stable_id, str) or not stable_id for stable_id in fixtures):
            raise RoundError(f"host report for {COLUMN_TITLES[column]} has an invalid fixture id")
        maps[column] = fixtures
        key_sets.append(frozenset(fixtures))
    if len(set(key_sets)) != 1:
        raise RoundError(
            "host fixture sets differ across columns; parity compare needs the same fixture ids on every host"
        )
    return maps


def _finite_number(value: Any, *, stable_id: str, column: str, metric: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise RoundError(f"fixture {stable_id!r} on {COLUMN_TITLES[column]} has a non-finite or non-numeric {metric}")
    return float(value)


def _incomplete(stable_id: str, column: str, metric: str, detail: str) -> SidecarMismatch:
    return SidecarMismatch(stable_id, metric, detail, column, "")


def _validate_beats(payload: dict[str, Any], *, stable_id: str, column: str) -> list[SidecarMismatch]:
    if "beats" not in payload or "bpm" not in payload:
        return [_incomplete(stable_id, column, "beats", "missing beats or BPM")]
    beats = payload["beats"]
    if not isinstance(beats, list) or not beats:
        raise RoundError(f"fixture {stable_id!r} on {COLUMN_TITLES[column]} has empty or malformed beats")
    previous = -math.inf
    for value in beats:
        timestamp = _finite_number(value, stable_id=stable_id, column=column, metric="beat timestamp")
        if timestamp < 0 or timestamp <= previous:
            raise RoundError(f"fixture {stable_id!r} on {COLUMN_TITLES[column]} beats are not ascending")
        previous = timestamp
    _finite_number(payload["bpm"], stable_id=stable_id, column=column, metric="BPM")
    return []


def _validate_loudness(payload: dict[str, Any], *, stable_id: str, column: str) -> list[SidecarMismatch]:
    incomplete: list[SidecarMismatch] = []
    for field_name in _GROUP_FIELDS["loudness"]:
        if field_name not in payload:
            incomplete.append(_incomplete(stable_id, column, field_name, f"missing {field_name}"))
            continue
        _finite_number(payload[field_name], stable_id=stable_id, column=column, metric=field_name)
    return incomplete


def _validate_key(payload: dict[str, Any], *, stable_id: str, column: str) -> list[SidecarMismatch]:
    if key_lane.parity_key_status(payload)[0] != "invalid":
        return []
    if payload.get("error") or payload.get("key_confidence") == 0.0:
        return [_incomplete(stable_id, column, "key", "key result is an error or zero-confidence fallback")]
    if "key_camelot" not in payload and "key_openkey" not in payload:
        return [_incomplete(stable_id, column, "key", "missing canonical key")]
    raise RoundError(f"fixture {stable_id!r} on {COLUMN_TITLES[column]} has an invalid canonical key")


def _validate_sidecar_group(
    payload: dict[str, Any], group: str, *, stable_id: str, column: str
) -> list[SidecarMismatch]:
    if group == "beats":
        return _validate_beats(payload, stable_id=stable_id, column=column)
    if group == "loudness":
        return _validate_loudness(payload, stable_id=stable_id, column=column)
    return _validate_key(payload, stable_id=stable_id, column=column)


def _active_groups(
    payloads: dict[str, dict[str, dict[str, Any]]], maps: dict[str, dict[str, Any]], lane: str
) -> set[str]:
    active: set[str] = set()
    if lane in {"beatgrid", "key", "loudness"}:
        active.add({"beatgrid": "beats", "key": "key", "loudness": "loudness"}[lane])
    for group, fields in _GROUP_FIELDS.items():
        if any(
            field in payloads[column][stable_id]
            for group_field in fields
            for column in REQUIRED_HOST_COLUMNS
            for stable_id in maps[column]
            for field in (group_field,)
        ):
            active.add(group)
    return active


def _validate_sidecar_groups(
    maps: dict[str, dict[str, Any]], *, lane: str
) -> tuple[dict[str, dict[str, dict[str, Any]]], list[SidecarMismatch]]:
    payloads: dict[str, dict[str, dict[str, Any]]] = {column: {} for column in REQUIRED_HOST_COLUMNS}
    incomplete: list[SidecarMismatch] = []
    for column in REQUIRED_HOST_COLUMNS:
        for stable_id, fixture in maps[column].items():
            payloads[column][stable_id] = _fixture_sidecar_payload(fixture, stable_id=stable_id, column=column)
    active = _active_groups(payloads, maps, lane)
    for stable_id in sorted(next(iter(maps.values()))):
        for group in ("beats", "key", "loudness"):
            if group not in active:
                continue
            for column in REQUIRED_HOST_COLUMNS:
                payload = payloads[column][stable_id]
                incomplete.extend(_validate_sidecar_group(payload, group, stable_id=stable_id, column=column))
    return payloads, incomplete


def _within(value: float, tolerance: float) -> bool:
    return value <= tolerance + _EPS


def _sidecar_mismatch(stable_id: str, left: str, right: str, metric: str, detail: str) -> SidecarMismatch:
    return SidecarMismatch(stable_id, metric, detail, left, right)


def _format_sidecar_mismatch(issue: SidecarMismatch) -> str:
    left = COLUMN_TITLES.get(issue.left_column, issue.left_column or "unknown host")
    if issue.right_column:
        right = COLUMN_TITLES.get(issue.right_column, issue.right_column)
        pair = f"{left} vs {right}"
    else:
        pair = left
    return f"fixture {issue.stable_id!r} {issue.metric} ({pair}): {issue.detail}"


def _sidecar_pair(issue: SidecarMismatch) -> str:
    left = COLUMN_TITLES.get(issue.left_column, issue.left_column or "unknown host")
    right = COLUMN_TITLES.get(issue.right_column, issue.right_column) if issue.right_column else ""
    return f"{left} vs {right}" if right else left


def _compare_beats(
    stable_id: str, left_column: str, right_column: str, left: dict[str, Any], right: dict[str, Any]
) -> tuple[list[SidecarMismatch], bool]:
    if not all(field in left and field in right for field in ("beats", "bpm")):
        return [], False
    mismatches: list[SidecarMismatch] = []
    gap = beatgrid.parity_worst_beat_gap_ms(left["beats"], right["beats"])
    if gap is None or not _within(gap, beatgrid.PARITY_BEATS_TOLERANCE_MS):
        mismatches.append(
            _sidecar_mismatch(
                stable_id,
                left_column,
                right_column,
                "beats",
                f"beats differ by {gap!r} ms (tolerance {beatgrid.PARITY_BEATS_TOLERANCE_MS:g} ms)",
            )
        )
    if not beatgrid.parity_bpms_agree(left["bpm"], right["bpm"]):
        mismatches.append(
            _sidecar_mismatch(
                stable_id,
                left_column,
                right_column,
                "bpm",
                f"BPM {float(left['bpm']):.4f} vs {float(right['bpm']):.4f} (tolerance {beatgrid.BPM_EXACT_TOL:g})",
            )
        )
    return mismatches, bool(mismatches)


def _compare_key(
    stable_id: str, left_column: str, right_column: str, left: dict[str, Any], right: dict[str, Any]
) -> tuple[list[SidecarMismatch], bool]:
    if not any(field in left for field in _GROUP_FIELDS["key"]) or not any(
        field in right for field in _GROUP_FIELDS["key"]
    ):
        return [], False
    left_status, _ = key_lane.parity_key_status(left)
    right_status, _ = key_lane.parity_key_status(right)
    if left_status == "invalid" or right_status == "invalid" or key_lane.parity_keys_equal(left, right):
        return [], False
    left_key = left.get("key_camelot") or left.get("key_openkey") or "no_tonal_center"
    right_key = right.get("key_camelot") or right.get("key_openkey") or "no_tonal_center"
    return [
        _sidecar_mismatch(
            stable_id,
            left_column,
            right_column,
            "key",
            f"canonical key differs: {left_key!r} vs {right_key!r}",
        )
    ], True


def _compare_loudness(
    stable_id: str, left_column: str, right_column: str, left: dict[str, Any], right: dict[str, Any]
) -> tuple[list[SidecarMismatch], bool]:
    mismatches: list[SidecarMismatch] = []
    for field_name, metric, tolerance, unit, label in (
        ("integrated_lufs", "lufs", loudness_lane.PARITY_LUFS_TOLERANCE_LU, "LU", "LUFS"),
        ("true_peak_dbtp", "dbtp", loudness_lane.PARITY_DBTP_TOLERANCE_DB, "dB", "dBTP"),
    ):
        if field_name not in left or field_name not in right:
            continue
        delta = abs(float(left[field_name]) - float(right[field_name]))
        if not _within(delta, tolerance):
            mismatches.append(
                _sidecar_mismatch(
                    stable_id,
                    left_column,
                    right_column,
                    metric,
                    f"{label} differ by {delta:.4f} {unit} (tolerance {tolerance:g} {unit})",
                )
            )
    return mismatches, bool(mismatches)


def _compare_fixture_pair(
    stable_id: str,
    left_column: str,
    right_column: str,
    left: dict[str, Any],
    right: dict[str, Any],
    fingerprints: dict[str, str],
    decoder_labels: dict[str, str],
) -> tuple[list[FingerprintMismatch], list[SidecarMismatch], set[str]]:
    fingerprints_out: list[FingerprintMismatch] = []
    sidecars: list[SidecarMismatch] = []
    affected: set[str] = set()
    left_fp, right_fp = fingerprints.get(left_column), fingerprints.get(right_column)
    if left_fp is not None and right_fp is not None and left_fp != right_fp:
        fingerprints_out.append(
            FingerprintMismatch(
                stable_id,
                left_column,
                right_column,
                left_fp,
                right_fp,
                decoder_labels[left_column],
                decoder_labels[right_column],
            )
        )
        affected.update((left_column, right_column))
    for mismatches, pair_affected in (
        _compare_beats(stable_id, left_column, right_column, left, right),
        _compare_key(stable_id, left_column, right_column, left, right),
        _compare_loudness(stable_id, left_column, right_column, left, right),
    ):
        sidecars.extend(mismatches)
        if pair_affected:
            affected.update((left_column, right_column))
    return fingerprints_out, sidecars, affected


def _normalize_fingerprints(
    maps: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, str]], list[SidecarMismatch]]:
    fingerprints: dict[str, dict[str, str]] = {}
    incomplete: list[SidecarMismatch] = []
    for stable_id in sorted(next(iter(maps.values()))):
        fingerprints[stable_id] = {}
        for column in REQUIRED_HOST_COLUMNS:
            fixture = maps[column][stable_id]
            raw = fixture.get("decode_fingerprint") if isinstance(fixture, dict) else None
            if raw is None:
                incomplete.append(_incomplete(stable_id, column, "fingerprint", "missing decode_fingerprint"))
                continue
            try:
                fingerprints[stable_id][column] = pcm_fingerprint.normalize_decode_fingerprint(raw)
            except (TypeError, ValueError) as exc:
                raise RoundError(
                    f"fixture {stable_id!r} on {COLUMN_TITLES[column]} has invalid decode_fingerprint: {exc}"
                ) from None
    return fingerprints, incomplete


def _decoder_labels(
    host_reports: dict[str, Any],
) -> tuple[dict[str, str], list[SidecarMismatch]]:
    labels: dict[str, str] = {}
    incomplete: list[SidecarMismatch] = []
    for column in REQUIRED_HOST_COLUMNS:
        try:
            labels[column] = _host_decoder_label(column, host_reports[column])
        except RoundError as exc:
            if "no decoder version" not in str(exc):
                raise
            labels[column] = "<missing decoder/version>"
            incomplete.append(_incomplete("*", column, "decoder", str(exc)))
    return labels, incomplete


def compare_host_fixture_sidecars(host_reports: dict[str, Any], *, lane: str | None = None) -> HostFixtureParityResult:
    """Compare decode fingerprints and applicable sidecars across all host pairs."""
    maps = _fixture_maps(host_reports)
    if maps is None:
        return HostFixtureParityResult(column_ok={column: True for column in REQUIRED_HOST_COLUMNS})
    resolved_lane = (lane or str((host_reports[REQUIRED_HOST_COLUMNS[0]].get("bundle") or {}).get("lane", ""))).lower()
    if resolved_lane not in {"beatgrid", "key", "loudness", "waveform"}:
        raise RoundError(f"unsupported parity lane {resolved_lane!r}")
    decoder_labels, incomplete = _decoder_labels(host_reports)
    payloads, sidecar_incomplete = _validate_sidecar_groups(maps, lane=resolved_lane)
    incomplete.extend(sidecar_incomplete)
    fingerprints, fingerprint_incomplete = _normalize_fingerprints(maps)
    incomplete.extend(fingerprint_incomplete)
    fingerprint_mismatches: list[FingerprintMismatch] = []
    sidecar_mismatches: list[SidecarMismatch] = []
    affected: set[str] = set()
    for stable_id in sorted(fingerprints):
        for left_column, right_column in _PAIRINGS:
            fp, sidecars, pair_affected = _compare_fixture_pair(
                stable_id,
                left_column,
                right_column,
                payloads[left_column][stable_id],
                payloads[right_column][stable_id],
                fingerprints[stable_id],
                decoder_labels,
            )
            fingerprint_mismatches.extend(fp)
            sidecar_mismatches.extend(sidecars)
            affected.update(pair_affected)
    failed = bool(fingerprint_mismatches or sidecar_mismatches)
    return HostFixtureParityResult(
        comparable=True,
        status=PARITY_FAIL if failed else PARITY_PENDING if incomplete else PARITY_PASS,
        fingerprint_mismatches=fingerprint_mismatches,
        sidecar_mismatches=sidecar_mismatches,
        incomplete_evidence=incomplete,
        column_ok={column: column not in affected for column in REQUIRED_HOST_COLUMNS},
    )


def format_fingerprint_mismatch(mismatch: FingerprintMismatch) -> str:
    """Format a refusal naming fixture, hosts, digests and decoder versions."""
    if not mismatch.stable_id or not mismatch.left_decoder or not mismatch.right_decoder:
        raise RoundError("fingerprint mismatch report must name the fixture and both decoder versions")
    return (
        f"fixture {mismatch.stable_id!r} decode_fingerprint mismatch: "
        f"{COLUMN_TITLES[mismatch.left_column]} {mismatch.left_fingerprint} "
        f"({mismatch.left_decoder}) vs {COLUMN_TITLES[mismatch.right_column]} "
        f"{mismatch.right_fingerprint} ({mismatch.right_decoder})"
    )


def assert_host_fixture_parity(host_reports: dict[str, Any], *, lane: str | None = None) -> HostFixtureParityResult:
    result = compare_host_fixture_sidecars(host_reports, lane=lane)
    if result.status == PARITY_FAIL:
        issue = result.issues[0]
        if isinstance(issue, FingerprintMismatch):
            raise RoundError(format_fingerprint_mismatch(issue))
        raise RoundError(
            f"fixture {issue.stable_id!r} {issue.metric} parity breach ({_sidecar_pair(issue)}): {issue.detail}"
        )
    if result.status != PARITY_PASS:
        issue = result.issues[0]
        raise RoundError(
            f"fixture {issue.stable_id!r} {issue.metric} parity evidence incomplete ({_sidecar_pair(issue)}): {issue.detail}"
        )
    return result


def _matrix_rows(host_reports: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    hosts_row, scorer_row, candidate_row = ["host"], ["scorer"], ["candidate fixed F"]
    for column in REQUIRED_HOST_COLUMNS:
        entry = host_reports[column]
        identity = identity_from_mapping(entry.get("identity") or entry.get("host") or {})
        hosts_row.append(f"`{identity.node or COLUMN_TITLES[column]}` ({identity.machine})")
        scorer_row.append(str(entry["scorer_version"]))
        candidate_row.append(_candidate_fixed_f(entry["arms"]))
    return hosts_row, scorer_row, candidate_row


def _parity_diagnostic_lines(result: HostFixtureParityResult) -> list[str]:
    if result.status == PARITY_PENDING:
        reason = "summary-only host reports" if not result.incomplete_evidence else "incomplete fixture evidence"
        lines = ["", f"Parity evidence: pending ({reason}; promotion is refused)."]
        if result.incomplete_evidence:
            lines.append("Parity diagnostics:")
            lines.extend(f"- fixture {issue.stable_id!r} {issue.metric}: {issue.detail}" for issue in result.issues)
        return lines
    if result.status != PARITY_FAIL:
        return []
    lines = ["", "Parity diagnostics:"]
    for issue in result.issues:
        detail = (
            format_fingerprint_mismatch(issue)
            if isinstance(issue, FingerprintMismatch)
            else _format_sidecar_mismatch(issue)
        )
        lines.append(f"- {detail}")
    return lines


def render_host_matrix_table(report: dict[str, Any]) -> str:
    """Render computed parity cells and deterministic mismatch diagnostics."""
    host_reports = report.get("host_reports") or {}
    validate_host_reports(host_reports, report=report)
    header = "| metric | " + " | ".join(COLUMN_TITLES[key] for key in REQUIRED_HOST_COLUMNS) + " |"
    delimiter = "|---|" + "|".join("---" for _ in REQUIRED_HOST_COLUMNS) + "|"
    hosts_row, scorer_row, candidate_row = _matrix_rows(host_reports)
    result = compare_host_fixture_sidecars(host_reports, lane=(report.get("bundle") or {}).get("lane"))
    lines = [
        header,
        delimiter,
        "| " + " | ".join(hosts_row) + " |",
        "| " + " | ".join(scorer_row) + " |",
        "| " + " | ".join(candidate_row) + " |",
        "| " + " | ".join([f"**{PARITY_ROW_LABEL}**", *result.parity_row_cells()]) + " |",
        "",
        f"Parity tolerances: {PARITY_TOLERANCE_NOTE}.",
    ]
    lines.extend(_parity_diagnostic_lines(result))
    lane_table = (report.get("lane_table") or "").strip()
    if lane_table:
        lines.extend(["", lane_table])
    return "\n".join(lines).rstrip()


def _markdown_row_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.split("|")[1:-1]] if line.startswith("|") else []


def _matrix_blocks(table: str) -> list[list[list[str]]]:
    lines = table.splitlines()
    blocks: list[list[list[str]]] = []
    for index, line in enumerate(lines):
        if not all(COLUMN_TITLES[key].lower() in line.lower() for key in REQUIRED_HOST_COLUMNS):
            continue
        rows: list[list[str]] = []
        for following in lines[index + 1 :]:
            if not following.strip():
                break
            cells = _markdown_row_cells(following)
            if not cells:
                break
            rows.append(cells)
        blocks.append(rows)
    return blocks


def _parity_rows(table: str) -> list[list[str]]:
    return [
        cells for block in _matrix_blocks(table) for cells in block if cells[0].strip("*").lower() == PARITY_ROW_LABEL
    ]


def table_has_three_host_columns(table: str) -> bool:
    return bool(_matrix_blocks(table))


def table_has_parity_row(table: str) -> bool:
    return bool(_parity_rows(table))


def validate_posted_table(table: str) -> None:
    if not table_has_three_host_columns(table):
        raise RoundError(
            "round table has fewer than three host columns; macOS arm64, Linux x86_64 and Windows x86_64 native are all required"
        )
    if not table_has_parity_row(table):
        raise RoundError("round table has no parity row; promotion is refused until tolerances are recorded")


def stamp_current_host_report(report: dict[str, Any], *, identity: HostIdentity | None = None) -> dict[str, Any]:
    """Record this machine's summary column before posting a round."""
    identity = identity or current_host_identity()
    column = identity.column_key()
    host_reports = dict(report.get("host_reports") or {})
    host_reports[column] = {
        "identity": {
            "system": identity.system,
            "machine": identity.machine,
            "wsl": identity.wsl,
            "node": identity.node,
        },
        "scorer_version": report.get("scorer_version"),
        "bundle": report.get("bundle"),
        "arms": report.get("arms"),
    }
    report["host_reports"] = host_reports
    report["table"] = render_host_matrix_table(report)
    return report


def latest_round_block(log_text: str, lane: str) -> str | None:
    matches = [match for match in _HEADING_RE.finditer(log_text) if match.group("lane") == lane]
    if not matches:
        return None
    start = matches[-1].end()
    tail = log_text[start:]
    next_heading = re.search(r"^###\s+", tail, re.M)
    stripped = tail[: next_heading.start() if next_heading else None].strip()
    return stripped or None


def assert_promotion_allowed(log_path: Path, lane: str) -> None:
    """Require the newest round's unique parity row to be PASS on every host."""
    path = Path(log_path)
    if not path.exists():
        raise RoundError(f"{path} does not exist; cannot promote a lane with no experiment log")
    block = latest_round_block(path.read_text(encoding="utf-8"), lane)
    if block is None:
        raise RoundError(f"{lane} has no posted round in {path}; promotion needs a round table to read")
    validate_posted_table(block)
    rows = _parity_rows(block)
    if len(rows) != 1:
        raise RoundError(f"{lane} latest round has an ambiguous parity row; promotion is refused")
    cells = rows[0]
    if len(cells) != 4 or any(cell != PARITY_PASS for cell in cells[1:]):
        raise RoundError(f"{lane} latest round parity is not an explicit PASS on all three hosts; promotion is refused")
