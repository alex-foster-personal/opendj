"""Delivery adapter from concrete B2B channels to the public contract."""

from __future__ import annotations

import threading
from collections.abc import Callable

import httpx

from apps.b2b_transport.channel import HttpPairedChannel
from apps.b2b_transport.contract import ChannelResponse, ChannelTimeout, ChannelTransportError, PairedChannel


class _BoundChannel:
    def __init__(self, session: SealedChannelSession, raw: HttpPairedChannel) -> None:
        self._session = session
        self._raw = raw

    @property
    def kind(self):
        return self._raw.kind

    @property
    def label(self) -> str:
        return self._raw.label

    @property
    def token(self) -> str | None:
        return self._raw.token

    def post_sealed(self, path: str, body: bytes, timeout: ChannelTimeout) -> ChannelResponse:
        client = self._session._client()
        try:
            response = self._raw.bind(client).post_sealed(
                path,
                body,
                httpx.Timeout(timeout.read_s, connect=timeout.connect_s),
            )
        except httpx.HTTPError as exc:
            raise ChannelTransportError(type(exc).__name__, str(exc)) from exc
        return ChannelResponse(status_code=response.status_code, body=response.content, text=response.text)

    def close(self) -> None:
        self._session.close_current()


class SealedChannelSession:
    """Own one lazily-created HTTP client per worker thread for sealed exchanges."""

    def __init__(self, client_factory: Callable[[], httpx.Client] | None = None) -> None:
        self._client_factory = client_factory or httpx.Client
        self._local = threading.local()

    def wrap(self, raw: HttpPairedChannel) -> PairedChannel:
        return _BoundChannel(self, raw)

    def _client(self) -> httpx.Client:
        client = getattr(self._local, "client", None)
        if client is None:
            client = self._client_factory()
            self._local.client = client
        return client

    def close_current(self) -> None:
        client = getattr(self._local, "client", None)
        if client is not None:
            del self._local.client
            client.close()
