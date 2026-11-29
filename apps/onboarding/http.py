"""Delivery surface of ``apps.onboarding`` for the engine (ONBOARD-17120).

The contract stays stdlib-only, so the starter pack's status and config reach
the engine's router (``apps.engine_core.setup.starter_pack_api``) through this
module, which composition roots may import.

-Claude
"""

from __future__ import annotations

from apps.onboarding.starter_pack.config import StarterPackConfig
from apps.onboarding.starter_pack.config import load_config as load_starter_pack_config
from apps.onboarding.starter_pack.status import starter_pack_status

__all__ = ["StarterPackConfig", "load_starter_pack_config", "starter_pack_status"]
