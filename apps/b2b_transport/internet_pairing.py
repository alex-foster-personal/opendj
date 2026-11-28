"""Internet B2B pairing: nameplate invite, join-over-relay, and persisted pairing state."""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import httpx
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import ClientConnection

from apps.b2b_pairing.b2b_pairing import Invite, JoinerHandshake, PairingError, normalize_code
from apps.b2b_transport.internet_relay import (
    CONNECT_TIMEOUT_S,
    PAIRING_LEG_TIMEOUT_S,
    RELAY_EXPIRED_REASON,
    Role,
    _now,
    _open_socket,
    _recv_json,
    _send_json,
)
from apps.shared.private_files import restrict_to_owner


def format_internet_code(nameplate: str, code: str) -> str:
    return f"{nameplate}-{code}"


def parse_internet_code(typed: str) -> tuple[str, str]:
    """``12-K7Q-4MX`` -> (``12``, ``K7Q4MX``). The nameplate is digits; the rest is the LAN code."""
    head, sep, rest = typed.strip().partition("-")
    if not sep or not head.isdigit() or not 1 <= int(head) <= 9999:
        raise PairingError(
            "bad_code_format", "An internet invite code is a number then 6 letters or digits, like 12-K7Q-4MX", 422
        )
    return str(int(head)), normalize_code(rest)


@dataclass(frozen=True)
class InternetPairing:
    peer_device_id: str
    peer_label: str
    token: str
    room: str
    role: Role
    paired_at: str


def load_internet_pairing(path: Path) -> InternetPairing | None:
    if not path.exists():
        return None
    return InternetPairing(**json.loads(path.read_text()))


def save_internet_pairing(path: Path, pairing: InternetPairing) -> None:
    """Atomic, owner-only (0600): the file holds the shared token."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    restrict_to_owner(tmp)  # 0o600 alone sets no owner-only ACL on Windows
    with os.fdopen(fd, "w") as handle:
        handle.write(json.dumps(asdict(pairing), indent=2) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


InviteState = Literal["open", "paired", "cancelled", "burned", "expired", "relay_lost"]


class InternetInvite:
    """One open internet invite: a relay nameplate, a LAN-style ``Invite``, one serving thread."""

    def __init__(self, base: str, device_id: str, label: str, on_paired: Callable[[InternetPairing], None]) -> None:
        try:
            response = httpx.post(f"{base}/v1/nameplates", timeout=CONNECT_TIMEOUT_S)
        except httpx.HTTPError as exc:
            raise PairingError(
                "relay_unreachable", f"cannot reach the B2B relay: {type(exc).__name__}: {exc}", 502
            ) from exc
        if response.status_code == 429:
            error = response.json().get("error", {})
            raise PairingError(
                str(error.get("code") or "rate_limited"), str(error.get("message") or response.text), 429
            )
        if response.status_code != 201:
            raise PairingError(
                "relay_refused", f"relay would not open a nameplate ({response.status_code}): {response.text}", 502
            )
        allocation = response.json()
        self.nameplate = str(allocation["nameplate"])
        claim = str(allocation["claim"])
        # B2BNET-10: the relay's own deadline for this invite, relative so neither clock matters.
        expires_in_ms = allocation.get("expires_in_ms")
        if not isinstance(expires_in_ms, int | float) or isinstance(expires_in_ms, bool) or expires_in_ms <= 0:
            refusal = PairingError(
                "relay_refused", f"relay gave no invite deadline (expires_in_ms={expires_in_ms!r})", 502
            )
            _release_nameplate(base, self.nameplate, claim, refusal)
            raise refusal
        self.expires_at = datetime.now(UTC) + timedelta(milliseconds=float(expires_in_ms))
        self._invite = Invite.create(device_id, label)
        self._on_paired = on_paired
        self._room = secrets.token_urlsafe(32)
        self.state: InviteState = "open"
        self.error: str | None = None
        try:
            self._ws = _open_socket(base, f"/v1/nameplates/{self.nameplate}/ws?side=inviter&claim={claim}")
        except PairingError as exc:
            _release_nameplate(base, self.nameplate, claim, exc)
            raise
        self._thread = threading.Thread(target=self._serve, name=f"b2b-internet-invite-{self.nameplate}", daemon=True)
        self._thread.start()

    @property
    def code(self) -> str:
        return format_internet_code(self.nameplate, self._invite.code)

    @property
    def attempts_left(self) -> int:
        return self._invite.attempts_left

    def is_open(self) -> bool:
        return self.state == "open" and self._invite.is_open()

    def status(self) -> dict[str, Any]:
        left = (self.expires_at - datetime.now(UTC)).total_seconds()
        return {
            "code": self.code,
            "open": self.is_open(),
            "attempts_left": self.attempts_left,
            "state": self.state,
            "error": self.error,
            "expires_at": self.expires_at.isoformat(timespec="seconds"),
            "expires_in_s": max(0, int(left)),
        }

    def cancel(self) -> None:
        if self.state == "open":
            self.state = "cancelled"
            with contextlib.suppress(ConnectionClosed, OSError):
                _send_json(self._ws, {"t": "release"})
        self._ws.close()
        self._thread.join(timeout=5)

    def _serve(self) -> None:
        try:
            while self.state == "open":
                self._answer(_recv_json(self._ws, timeout=None))
        except ConnectionClosed:
            if self.state == "open":
                self.state, self.error = "relay_lost", "the relay closed the invite"
        except (PairingError, ValueError, KeyError) as exc:
            self.state, self.error = "relay_lost", f"bad frame from the relay: {exc}"
            self._ws.close()

    def _finish(self, frame: dict[str, Any]) -> None:
        sealed = self._invite.finish(str(frame["session"]), str(frame["confirm"]), extra={"room": self._room})
        paired = self._invite.paired
        assert paired is not None, "finish returned without pairing"
        _send_json(self._ws, {"t": "sealed", **sealed})
        _send_json(self._ws, {"t": "release"})
        self.state = "paired"
        self._on_paired(
            InternetPairing(
                peer_device_id="", peer_label="", token=paired.token, room=self._room, role="inviter", paired_at=_now()
            )
        )

    def _answer(self, frame: dict[str, Any]) -> None:
        kind = frame.get("t")
        if kind == "closed":
            reason = str(frame.get("reason"))
            if not self._invite.is_open():
                self.state = "burned"
            elif reason == RELAY_EXPIRED_REASON:
                self.state = "expired"
            else:
                self.state = "relay_lost"
            self.error = reason
            return
        if kind not in ("pake", "confirm"):
            raise PairingError("bad_message", f"unexpected rendezvous frame {kind!r}")
        try:
            if kind == "pake":
                leg = self._invite.start(str(frame["msg"]), {"door_port": 0}, "internet-relay")
                _send_json(
                    self._ws, {"t": "pake", "session": leg["session"], "msg": leg["msg_b"], "confirm": leg["confirm_b"]}
                )
            elif kind == "confirm":
                self._finish(frame)
        except PairingError as exc:
            _send_json(
                self._ws, {"t": "error", "code": exc.code, "message": str(exc), "attempts_left": self.attempts_left}
            )
            if not self._invite.is_open():
                self.state = "burned"
                _send_json(self._ws, {"t": "release"})


def _release_nameplate(base: str, nameplate: str, claim: str, cause: PairingError) -> None:
    """B2BNET-06: give back a nameplate whose inviter socket never opened. When the relay cannot be
    told, ``cause`` says so (its unclaimed TTL frees the slot anyway) rather than hiding it."""
    try:
        response = httpx.delete(f"{base}/v1/nameplates/{nameplate}", params={"claim": claim}, timeout=CONNECT_TIMEOUT_S)
    except httpx.HTTPError as exc:
        cause.add_note(
            f"nameplate {nameplate} not released ({type(exc).__name__}: {exc}); the relay frees it on its TTL"
        )
        return
    if response.status_code not in (204, 410):
        cause.add_note(
            f"nameplate {nameplate} not released (relay answered {response.status_code}); it frees it on its TTL"
        )


def join_over_relay(base: str, typed_code: str) -> InternetPairing:
    """Type the inviter's ``12-K7Q-4MX``; SPAKE2 through the relay; the sealed token and room come back."""
    nameplate, code = parse_internet_code(typed_code)
    handshake = JoinerHandshake(code)
    ws = _open_socket(base, f"/v1/nameplates/{nameplate}/ws?side=joiner")
    try:
        _send_json(ws, {"t": "pake", "msg": handshake.message()})
        answer = _expect(ws, "pake")
        confirm_a = handshake.check_inviter(str(answer["msg"]), str(answer["confirm"]))
        _send_json(ws, {"t": "confirm", "session": answer["session"], "confirm": confirm_a})
        sealed = _expect(ws, "sealed")
        outcome = handshake.open_sealed({"nonce": str(sealed["nonce"]), "sealed": str(sealed["sealed"])})
    finally:
        ws.close()
    room = outcome.extra.get("room", "")
    if len(room) != 43:
        raise PairingError("bad_seal", "the inviter sealed no internet room id", 502)
    return InternetPairing(
        peer_device_id=outcome.inviter_device_id,
        peer_label=outcome.inviter_label,
        token=outcome.token,
        room=room,
        role="joiner",
        paired_at=_now(),
    )


def _expect(ws: ClientConnection, kind: str) -> dict[str, Any]:
    try:
        frame = _recv_json(ws, timeout=PAIRING_LEG_TIMEOUT_S)
    except TimeoutError as exc:
        raise PairingError("peer_unreachable", "the inviting laptop did not answer through the relay", 504) from exc
    except ConnectionClosed as exc:
        raise PairingError(
            "invite_closed", "the relay closed this invite (used, cancelled or too many wrong codes)", 410
        ) from exc
    if frame.get("t") == "error":
        code = str(frame.get("code"))
        raise PairingError(
            code, str(frame.get("message") or code), {"wrong_code": 403, "attempts_exhausted": 410}.get(code, 409)
        )
    if frame.get("t") == "closed":
        raise PairingError("invite_closed", f"the relay closed this invite: {frame.get('reason')}", 410)
    if frame.get("t") != kind:
        raise PairingError("bad_message", f"expected {kind!r} from the inviter, got {frame.get('t')!r}")
    return frame
