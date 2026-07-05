"""Bonded-mode lifecycle gaps — window-shuts-on-bond, factory reset, forgotten-client re-pair.

All bonded + destructive (they mint/drop bonds or factory-reset), so they auto-skip on non-bonded
firmware. Each asserts observable state (bonds count / window / control allowed-or-denied); only the
restore-vs-re-pair check (in test_regression) needs the logs char.
"""

import asyncio

import pytest
from bleak.exc import BleakError

import hostbt
from harness import FACTORY_HOLD_MS, connect

pytestmark = [pytest.mark.bonded, pytest.mark.destructive]


async def test_window_shuts_after_a_new_bond(clean_strip):
    """One bond admitted, then the window closes — the guard that keeps a second bond from slipping in."""
    await hostbt.pair_in_window(clean_strip)
    assert clean_strip.debug.latest.window == "closed"
    assert clean_strip.debug.latest.bonds == 1


@pytest.mark.slow
async def test_factory_reset_forgets_bonds(bonded_strip, strip_addr):
    """A factory-length hold wipes bonds; a returning client is a stranger again."""
    assert bonded_strip.debug.latest.bonds >= 1
    await bonded_strip.debug.button(FACTORY_HOLD_MS)      # ~10.5 s hold → BTN_FACTORY → reset + reboot
    await asyncio.sleep(14.0)                             # hold plays out + reboot
    await hostbt.forget(strip_addr)                       # strip wiped its half; drop the host's stale half
    async with connect(strip_addr) as s2:                 # else macOS reconnect fails "Peer removed pairing information"
        assert s2.debug.latest.bonds == 0                 # wiped
        with pytest.raises(BleakError):
            await s2.read_info()                          # window shut → strip refuses to (re)pair


@pytest.mark.slow
async def test_forgotten_client_refused_until_window_reopens(bonded_strip, strip_addr):
    """Client drops its half of the bond: refused while the window is shut, re-pairs when it reopens."""
    await bonded_strip.client.disconnect()                # host-side forget can't target a "Connected" row
    await asyncio.sleep(2.0)                              # let System Settings drop the Connected state
    await hostbt.forget(strip_addr)                       # strip still holds the bond; host no longer does
    async with connect(strip_addr) as s2:
        with pytest.raises(BleakError):
            await s2.read_info()                          # window shut → strip refuses to re-pair
        await hostbt.pair_in_window(s2)                   # open window → delete+retry → access restored
        await s2.read_info()
