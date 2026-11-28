"""Pure mappers between USB volume domain values and API wire models."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse

from apps.sync.usb.health import VolumeExportHealth
from apps.webui.server.routes.usb_history import load_vendor_usb_history, lookup_vendor_name
from apps.webui.server.routes.usb_volumes_models import (
    UsbDeckClassHealthOut,
    UsbVolumeHealthOut,
    UsbVolumeOut,
)

if TYPE_CHECKING:
    from apps.webui.server.routes.usb_volumes import UsbDiscoveryUnavailable, UsbVolume


def _plist_string(text: str, key: str) -> str | None:
    marker = f"<key>{key}</key>"
    idx = text.find(marker)
    if idx < 0:
        return None
    rest = text[idx + len(marker) :]
    start = rest.find("<string>")
    end = rest.find("</string>")
    if start < 0 or end < 0 or end <= start:
        return None
    # Guard: next tag must be the string (skip bools / nested keys).
    between = rest[:start].strip()
    if between and not between.startswith("<"):
        return None
    if "<key>" in rest[:start]:
        return None
    value = rest[start + len("<string>") : end].strip()
    return value or None


def _plist_bool(text: str, key: str) -> bool | None:
    marker = f"<key>{key}</key>"
    idx = text.find(marker)
    if idx < 0:
        return None
    rest = text[idx + len(marker) :].lstrip()
    if rest.startswith("<true"):
        return True
    if rest.startswith("<false"):
        return False
    return None


def _skip_volume_name(name: str) -> bool:
    """Ignore boot / Time Machine / hidden system mounts (not USB sticks)."""
    if name in ("Macintosh HD", "Macintosh HD - Data"):
        return True
    if name.startswith("."):
        return True
    lower = name.lower()
    if "timemachine" in lower or "time machine" in lower:
        return True
    return lower.startswith("com.apple.")


def _find_present_volume(volume_id: str, vols: list[UsbVolume]) -> UsbVolume:
    from apps.webui.server.routes.usb_volumes import UsbDiscoveryUnavailable

    for volume in vols:
        if volume.id == volume_id:
            if not volume.present:
                raise UsbDiscoveryUnavailable(f"volume_not_present:{volume_id}")
            if volume.mount_path is None:
                raise UsbDiscoveryUnavailable(f"volume_not_mounted:{volume_id}")
            return volume
    raise UsbDiscoveryUnavailable(f"volume_not_found:{volume_id}")


def _capability_response(exc: UsbDiscoveryUnavailable) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": exc.to_detail()},
    )


def _apply_vendor_history(volumes: list[UsbVolume], *, data_dir: Path) -> list[UsbVolume]:
    from apps.webui.server.routes.usb_volumes import UsbVolume as VolumeRow

    history = load_vendor_usb_history(data_dir=data_dir)
    if not (history.by_uuid or history.by_device_id or history.by_mount_name):
        return volumes
    merged: list[UsbVolume] = []
    for volume in volumes:
        uuid = volume.id.removeprefix("vol:") if volume.id.startswith("vol:") else None
        hit = lookup_vendor_name(
            history,
            volume_id=volume.id,
            volume_uuid=uuid,
            mount_name=volume.name,
        )
        if hit is None:
            merged.append(volume)
            continue
        display = volume.name
        if hit.name and hit.name != volume.name:
            display = hit.name
        merged.append(
            VolumeRow(
                id=volume.id,
                name=display,
                mount_path=volume.mount_path,
                kind=volume.kind,
                present=volume.present,
                simulated=volume.simulated,
                role=volume.role,
                protocol=volume.protocol,
                removable=volume.removable,
                hide_reason=volume.hide_reason,
                access=volume.access,
                vendor_name=hit.name,
                vendor_source=hit.source,
                has_pdb=volume.has_pdb,
                has_onelibrary=volume.has_onelibrary,
            )
        )
    return merged


def _to_out(v: UsbVolume) -> UsbVolumeOut:
    kind_is_music = v.kind in ("rekordbox", "djay", "music")
    # role == "other" with no protocol/removable at all means diskutil gave us
    # nothing to classify with (unavailable, timed out on a read that still
    # returned some bytes, or a plist missing both keys) rather than a real
    # non-usb bus we deliberately fold away. classify_mount() still proved
    # music content in that case, so trust it instead of hiding a genuine USB
    # music volume behind a metadata gap.
    metadata_unavailable = v.role == "other" and v.protocol is None and v.removable is None
    # USBPLAY-02: a USB stick whose root did not list has an UNMEASURED kind.
    # The panel keeps is_music=false sticky per volume, so answering false here
    # would hide the stick for good; true keeps it listed with its access
    # state, and the first readable scan corrects it.
    unreadable_stick = v.role == "usb_stick" and v.access in ("pending", "denied")
    is_music = unreadable_stick or (kind_is_music and (v.role == "usb_stick" or metadata_unavailable))
    return UsbVolumeOut(
        id=v.id,
        name=v.name,
        mount_path=v.mount_path,
        kind=v.kind,
        present=v.present,
        simulated=v.simulated,
        is_music=is_music,
        role=v.role,
        protocol=v.protocol,
        hide_reason=v.hide_reason if not is_music else None,
        access=v.access,
        vendor_name=v.vendor_name,
        vendor_source=v.vendor_source,
        has_pdb=v.has_pdb,
        has_onelibrary=v.has_onelibrary,
    )


def _health_to_out(result: VolumeExportHealth) -> UsbVolumeHealthOut:
    return UsbVolumeHealthOut(
        volume_id=result.volume_id,
        rules_version=result.rules_version,
        filesystem=result.filesystem,
        scanned_paths=result.scanned_paths,
        deck_classes=[
            UsbDeckClassHealthOut(
                deck_class=item.deck_class,
                label=item.label,
                ok=item.ok,
                failures=list(item.failures),
            )
            for item in result.deck_classes
        ],
    )
