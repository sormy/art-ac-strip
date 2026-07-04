"""Smoke: 1-minute liveness. If these fail, don't bother running the rest."""

import pytest

from art_ac_strip_cli import protocol as proto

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
    assert version == 1                      # contract v1
    assert port_count == proto.PORTS_COUNT
