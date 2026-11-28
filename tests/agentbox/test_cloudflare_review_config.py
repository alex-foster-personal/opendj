"""Static safety contract for the opt-in Cloudflare Tunnel template."""

from __future__ import annotations

from pathlib import Path

import yaml

CONFIG = Path("apps/webui/share/cloudflared.sample.yml")


def test_cloudflare_template_is_loopback_access_validated_and_fail_closed() -> None:
    document = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert str(document["tunnel"]).startswith("REPLACE-")

    public, fallback = document["ingress"]
    assert public["service"].startswith("http://127.0.0.1:")
    assert public["originRequest"]["httpHostHeader"] == public["hostname"]

    access = public["originRequest"]["access"]
    assert access["required"] is True
    assert str(access["teamName"]).startswith("REPLACE-")
    assert all(str(tag).startswith("REPLACE-") for tag in access["audTag"])

    assert fallback == {"service": "http_status:404"}
