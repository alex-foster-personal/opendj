"""Eject only after a successful USB verification receipt."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from apps.sync.usb.verify_engine import _normalise_uuid
from apps.sync.usb.verify_types import FileReport, FileStatus, VerifyReport

_DRIFT_KEYS = ("missing", "extra", "corrupted", "renamed")
_STATUS_VALUES = frozenset(s.value for s in FileStatus)


class EjectRefused(RuntimeError):
    """Eject-after-verify refused before the eject operation ran.

    ``code`` is stable for callers: ``verification_absent``,
    ``verification_malformed``, ``verification_failed``,
    ``verification_wrong_volume``, ``verification_unbound`` (the receipt
    names no volume UUID) or ``volume_identity_missing``.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(slots=True, frozen=True)
class EjectReceipt:
    """Proof that a verified volume was ejected; names the volume it ejected."""

    volume_root: str
    volume_identity: str
    verified_files: int
    ejected: bool

    def __post_init__(self) -> None:
        if not self.volume_identity or not self.volume_root:
            raise ValueError("an eject receipt must name the verified volume's root and identity")


@dataclass(slots=True, frozen=True)
class _Receipt:
    drive_root: object
    drive_uuid: object
    counts: object
    statuses: list[object]
    playlists_broken: object


def _malformed(message: str) -> EjectRefused:
    return EjectRefused("verification_malformed", message)


def _normalise_receipt(receipt: object) -> _Receipt:
    """Read a :class:`VerifyReport` or its :func:`report_to_jsonable` mapping; anything else is malformed."""
    if isinstance(receipt, VerifyReport):
        return _Receipt(
            drive_root=str(receipt.drive_root),
            drive_uuid=receipt.drive_uuid,
            counts={"ok": receipt.ok, **{k: getattr(receipt, k) for k in _DRIFT_KEYS}},
            statuses=[f.status.value if isinstance(f, FileReport) else None for f in receipt.files],
            playlists_broken=receipt.playlists_broken,
        )
    if not isinstance(receipt, dict):
        raise _malformed(f"a verification receipt is a verify report, not a {type(receipt).__name__}")
    files = receipt.get("files")
    if not isinstance(files, list):
        raise _malformed("the verification receipt has no file list")
    return _Receipt(
        drive_root=receipt.get("drive_root"),
        drive_uuid=receipt.get("drive_uuid"),
        counts=receipt.get("counts"),
        statuses=[f.get("status") if isinstance(f, dict) else None for f in files],
        playlists_broken=receipt.get("playlists_broken"),
    )


def _checked_counts(parsed: _Receipt) -> dict[str, int]:
    """Counts that are non-negative integers and agree with the file list, or refuse."""
    if not isinstance(parsed.counts, dict):
        raise _malformed("the verification receipt has no counts")
    tallies: dict[str, int] = {}
    for key in ("ok", *_DRIFT_KEYS):
        value = parsed.counts.get(key)
        if type(value) is not int or value < 0:
            raise _malformed(f"the receipt's {key} count is {value!r}")
        tallies[key] = value
    unknown = [s for s in parsed.statuses if not isinstance(s, str) or s not in _STATUS_VALUES]
    if unknown:
        raise _malformed(f"the receipt has unknown file statuses {unknown[:3]!r}")
    if any(parsed.statuses.count(key) != tallies[key] for key in tallies):
        raise _malformed("the receipt's counts disagree with its file list")
    if not isinstance(parsed.playlists_broken, list):
        raise _malformed("the receipt has no broken-playlist list")
    return tallies


def _check_volume(parsed: _Receipt, volume_root: Path, volume_identity: str | None) -> None:
    """Refuse a receipt that verified another volume: same mount path and same volume UUID.

    A receipt without a volume UUID (``drive_uuid`` absent, ``None`` or blank)
    cannot prove the stick now mounted is the one that verified, so it is
    refused as ``verification_unbound``. A UUID that differs from
    ``volume_identity`` (``vol:<uuid>`` or a bare UUID, case-insensitive), or
    a volume identity with no UUID, is ``verification_wrong_volume``.
    """
    if parsed.drive_uuid is not None and not isinstance(parsed.drive_uuid, str):
        raise _malformed(f"the receipt's drive_uuid is {parsed.drive_uuid!r}")
    root = parsed.drive_root if isinstance(parsed.drive_root, str) else ""
    if not root or Path(root).resolve() != volume_root.resolve():
        raise EjectRefused(
            "verification_wrong_volume", f"the receipt verified {root or 'no volume'}, not {volume_root}"
        )
    verified_uuid = _normalise_uuid(parsed.drive_uuid)
    if verified_uuid is None:
        raise EjectRefused(
            "verification_unbound",
            "the receipt names no volume UUID, so it cannot prove this stick is the one that verified",
        )
    if not isinstance(volume_identity, str) or not volume_identity.strip():
        raise EjectRefused("volume_identity_missing", "no volume identity to compare with the receipt's volume UUID")
    current = volume_identity.strip()
    if not current.startswith("vol:") and ":" in current:
        raise EjectRefused(
            "verification_wrong_volume", f"the receipt verified volume {parsed.drive_uuid}, but {current} has no UUID"
        )
    if verified_uuid != _normalise_uuid(current):
        raise EjectRefused(
            "verification_wrong_volume", f"the receipt verified volume {parsed.drive_uuid}, not {volume_identity}"
        )


def require_successful_verification(receipt: object, *, volume_root: Path, volume_identity: str | None = None) -> int:
    """Return how many files ``receipt`` verified on ``volume_root``, or raise :class:`EjectRefused`.

    Fail closed: an absent receipt, a malformed one (wrong type, a missing or
    non-integer count, counts that disagree with the file list, an unknown
    status), a receipt for another volume, any missing, extra, corrupted or
    renamed file, a broken playlist, or a receipt that verified no file at all
    is refused. Nothing here reads or writes the volume.
    """
    if receipt is None:
        raise EjectRefused("verification_absent", "no verification receipt, so the copy is not verified")
    parsed = _normalise_receipt(receipt)
    tallies = _checked_counts(parsed)
    _check_volume(parsed, volume_root, volume_identity)
    drift = sum(tallies[k] for k in _DRIFT_KEYS)
    broken = len(parsed.playlists_broken) if isinstance(parsed.playlists_broken, list) else 0
    if drift or broken:
        raise EjectRefused(
            "verification_failed", f"verification found {drift} file problem(s) and {broken} broken playlist(s)"
        )
    if tallies["ok"] == 0:
        raise EjectRefused("verification_absent", "the receipt verified no file, so it proves no copy")
    return tallies["ok"]


def eject_after_verify(
    receipt: object,
    *,
    volume_root: Path,
    volume_identity: str,
    eject: Callable[[Path], object],
) -> EjectReceipt:
    """Eject ``volume_root`` only after a successful verification receipt for it.

    Every refusal raises :class:`EjectRefused` before ``eject`` is called, so
    a failed, absent or malformed verification never touches the volume. The
    returned receipt always names the volume root and identity it ejected.
    """
    if not isinstance(volume_identity, str) or not volume_identity.strip():
        raise EjectRefused("volume_identity_missing", "no volume identity, so the eject receipt could not name it")
    verified = require_successful_verification(receipt, volume_root=volume_root, volume_identity=volume_identity)
    eject(volume_root)
    return EjectReceipt(
        volume_root=str(volume_root),
        volume_identity=volume_identity,
        verified_files=verified,
        ejected=True,
    )
