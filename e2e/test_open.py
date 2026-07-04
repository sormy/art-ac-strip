"""open — no auth by design: control and reads work with no key or pairing, and nothing persists."""

import pytest

import wire as proto
from harness import connect

pytestmark = pytest.mark.open


async def test_control_without_any_auth(strip):
    """Anyone in range flips outlets — no key, no pairing, no prompt (control succeeds unencrypted)."""
    await strip.set_port(0, True)
    assert proto.port_states(await strip.read_status())[0] is True
    await strip.set_port(0, False)
    assert proto.port_states(await strip.read_status())[0] is False


async def test_reads_open(strip):
    await strip.read_status()
    await strip.read_info()


async def test_nothing_is_stored(strip):
    """Open firmware bonds nothing — the state line must always report zero bonds."""
    assert strip.debug.latest.bonds == 0


async def test_reconnects_with_no_repair(strip, strip_addr):
    await strip.set_port(0, True)
    async with connect(strip_addr) as s2:   # reconnect: nothing stored to restore, control just works
        assert proto.port_states(await s2.read_status())[0] is True
    await strip.set_port(0, False)
