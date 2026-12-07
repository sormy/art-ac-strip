"""Smoke: 1-minute liveness. If these fail, don't bother running the rest."""

import pytest

import wire as proto
from harness import scan_adv_settings

pytestmark = pytest.mark.smoke


async def test_debug_channel_reports_state(strip):
    """The debug oracle streams a parseable snapshot on subscribe."""
    s = strip.debug.latest
    assert s is not None, "no state line arrived on subscribe"
    assert s.led in {"OFF", "SOLID", "BLINK_SLOW", "BLINK_FAST", "BREATHE", "DOUBLE_BLINK"}
    assert s.window in {"open", "closed"}
    assert s.conns >= 1   # we are connected


async def test_info_readable(strip):
    version, port_count = await strip.read_info()
    assert version == proto.CONTRACT_VERSION
    assert port_count == proto.PORTS_COUNT


async def test_advert_declares_mode_and_wifi(strip, strip_addr, detected_mode):
    """Clients read the mode off the advert, never off a GATT table whose discovery can be cut short."""
    settings = await scan_adv_settings(strip_addr)
    if settings is None:
        pytest.skip("advert not observed while connected")
    has_counter = strip.client.services.get_characteristic(proto.CHR_COUNTER) is not None
    assert bool(settings & proto.ADV_SETTINGS_HMAC) == has_counter
    assert bool(settings & proto.ADV_SETTINGS_BONDED) == (detected_mode == "bonded")
    if strip.has_wifi_setup:   # only Wi-Fi builds carry it; it can be configured away on one
        assert settings & proto.ADV_SETTINGS_WIFI
