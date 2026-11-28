"""Protocols and errors in the public B2B transport contract."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import ChannelKind, ChannelResponse, ChannelTimeout


class ChannelTransportError(Exception):
    """An HTTP transport failure translated at the delivery boundary."""

    original_error_type: str
    message: str

    def __init__(self, original_error_type: str, message: str) -> None:
        self.original_error_type = original_error_type
        self.message = message
        super().__init__(f"{original_error_type}: {message}")


@runtime_checkable
class ChannelIdentity(Protocol):
    @property
    def kind(self) -> ChannelKind: ...

    @property
    def label(self) -> str: ...

    @property
    def token(self) -> str | None: ...


@runtime_checkable
class PairedChannel(ChannelIdentity, Protocol):
    def post_sealed(self, path: str, body: bytes, timeout: ChannelTimeout) -> ChannelResponse: ...

    def close(self) -> None: ...
