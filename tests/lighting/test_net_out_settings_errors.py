"""Named bad-host and bad-port codes for the lighting network output settings (#11799).

[if] a malformed destination or out-of-range port slips past validate() to a socket error [then] callers cannot name it, [else stop].
"""

from __future__ import annotations

import pytest

from apps.lighting.settings import NetOutSettingError, NetOutSettings

pytestmark = pytest.mark.requirement("LIGHT-15921")


@pytest.mark.parametrize("host", ["10.0.0.999", "not a host"])
def test_a_bad_sacn_destination_is_a_bad_host(host: str) -> None:
    """[if] sacn_destination is 10.0.0.999 or not a host [then] validate raises lighting_output_bad_host naming sacn_destination, [else stop]."""
    with pytest.raises(NetOutSettingError) as refused:
        NetOutSettings(protocol="sacn", universes=(1,), sacn_destination=host).validate()
    assert refused.value.code == "lighting_output_bad_host"
    assert refused.value.key == "lighting.net_out.sacn_destination"


def test_a_bad_artnet_poll_address_is_a_bad_host() -> None:
    """[if] artnet_poll_address is not an IPv4 address [then] validate raises lighting_output_bad_host naming it, [else stop]."""
    with pytest.raises(NetOutSettingError) as refused:
        NetOutSettings(protocol="artnet", universes=(1,), artnet_poll_address="show-lan").validate()
    assert (refused.value.code, refused.value.key) == (
        "lighting_output_bad_host",
        "lighting.net_out.artnet_poll_address",
    )


@pytest.mark.parametrize(
    ("field", "port"),
    [("sacn_port", 0), ("sacn_port", 65536), ("artnet_port", -1)],
)
def test_an_out_of_range_port_is_a_bad_port_naming_its_key(field: str, port: int) -> None:
    """[if] sacn_port is 0 or 65536, or artnet_port is -1 [then] validate raises lighting_output_bad_port naming that key, [else stop]."""
    settings = NetOutSettings(protocol="sacn", universes=(1,), sacn_destination="multicast", **{field: port})
    with pytest.raises(NetOutSettingError) as refused:
        settings.validate()
    assert (refused.value.code, refused.value.key) == ("lighting_output_bad_port", f"lighting.net_out.{field}")


@pytest.mark.parametrize("destination", ["multicast", "192.168.1.20"])
def test_valid_settings_pass_and_other_refusals_keep_the_default_code(destination: str) -> None:
    """[if] the settings are valid (multicast or 192.168.1.20, port 5568) [then] validate returns, [else stop]."""
    NetOutSettings(protocol="sacn", universes=(1,), sacn_destination=destination, sacn_port=5568).validate()
    with pytest.raises(NetOutSettingError) as refused:
        NetOutSettings(protocol="sacn", universes=()).validate()
    assert refused.value.code == "lighting_output_setting"
