"""Shared typed errors for separation capability boundaries."""

from __future__ import annotations


class StemEnqueueUnavailable(RuntimeError):
    """The existing stems job stack cannot honestly start a separation job."""


__all__ = ["StemEnqueueUnavailable"]
