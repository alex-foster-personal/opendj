"""Frozen value types for the public B2B transport contract."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

ChannelKind = Literal["lan", "internet"]
INTERNET_LABEL = "internet relay"
InternetState = Literal[
    "unconfigured",
    "idle",
    "inviting",
    "expired",
    "burned",
    "connecting",
    "waiting_for_partner",
    "connected",
    "relay_unreachable",
]


class ChannelTimeout(BaseModel):
    """The finite read and connect budgets for one sealed exchange."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    read_s: float
    connect_s: float


class ChannelResponse(BaseModel):
    """The response data a sealed exchange exposes without leaking HTTPX."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status_code: int
    body: bytes
    text: str
