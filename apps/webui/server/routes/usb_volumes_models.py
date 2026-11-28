"""Pydantic wire models for USB volume discovery and health routes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from apps.webui.server.routes.usb_classify import VolumeKind, VolumeRole
from apps.webui.server.routes.usb_root_access import RootAccess


class UsbVolumeOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    mount_path: str | None = None
    kind: VolumeKind = "unknown"
    present: bool = True
    simulated: bool = False
    is_music: bool = False
    role: VolumeRole = "other"
    protocol: str | None = None
    hide_reason: str | None = None
    #: USBPLAY-02: whether the volume's root could be read. "pending" is an
    #: open permission prompt (or a drive still spinning up), "denied" a
    #: refused Removable Volumes permission, "unknown" no listing ran
    #: (simulated volumes) or it failed for another reason.
    access: RootAccess = "unknown"
    vendor_name: str | None = None
    vendor_source: str | None = None
    has_pdb: bool | None = None
    has_onelibrary: bool | None = None


class UsbVolumesOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    volumes: list[UsbVolumeOut]
    scanned_at: float
    watching: bool


class UsbDeckClassHealthOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    deck_class: str
    label: str
    ok: bool
    failures: list[str]


class UsbVolumeHealthOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    volume_id: str
    rules_version: str
    filesystem: str
    scanned_paths: int
    deck_classes: list[UsbDeckClassHealthOut]


class UsbVolumeBusyDetail(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: Literal["usb_volume_busy"]
    message: str


class UsbVolumeBusyOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    detail: UsbVolumeBusyDetail


class UsbCapabilityDetail(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: Literal["usb_volume_discovery_unavailable"]
    reason: str
    #: Present only when the refusal is one a control should SHOW: today the
    #: App Store build's fourth refusal (SAND-01). Absent for a host fault,
    #: where the honest UI is an error and not a refusal.
    ui_title: str | None = None


class UsbCapabilityErrorOut(BaseModel):
    model_config = ConfigDict(frozen=True)

    detail: UsbCapabilityDetail


_CAPABILITY_RESPONSES = {
    503: {
        "model": UsbCapabilityErrorOut,
        "description": (
            "USB volume discovery is unavailable: either this host cannot "
            "provide it, or this build is sandboxed and may not look."
        ),
    }
}
