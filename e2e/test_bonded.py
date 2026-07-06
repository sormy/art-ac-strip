"""Bonded-mode lifecycle gaps — window-shuts-on-bond, factory reset, forgotten-client re-pair.

All bonded + destructive (they mint/drop bonds or factory-reset), so they auto-skip on non-bonded
firmware. Each asserts observable state (bonds count / window / control allowed-or-denied); only the
restore-vs-re-pair check (in test_regression) needs the logs char.
"""

import asyncio

import pytest
from bleak.exc import BleakError

import hostbt
from harness import FACTORY_HOLD_MS, REBOOT_SETTLE_S, REFUSED_READ_S, connect

pytestmark = [pytest.mark.bonded, pytest.mark.destructive]


async def test_window_shuts_after_a_new_bond(clean_strip):
    """One bond admitted, then the window closes — the guard that keeps a second bond from slipping in."""
    await hostbt.pair_in_window(clean_strip)
    assert clean_strip.debug.latest.window == "closed"
    assert clean_strip.debug.latest.bonds == 1


@pytest.mark.slow
@pytest.mark.pairing_poison
async def test_factory_reset_forgets_bonds(bonded_strip, strip_addr):
    """A factory-length hold wipes bonds; a returning client is a stranger again."""
    assert bonded_strip.debug.latest.bonds >= 1
    await bonded_strip.debug.button(FACTORY_HOLD_MS)      # ~10.5 s hold → BTN_FACTORY → reset + reboot
    await asyncio.sleep(FACTORY_HOLD_MS / 1000 + REBOOT_SETTLE_S)   # hold plays out, then reboot
    await hostbt.forget(strip_addr)                       # strip wiped its half; drop the host's stale half
    async with connect(strip_addr) as s2:                 # else macOS reconnect fails "Peer removed pairing information"
        assert s2.debug.latest.bonds == 0                 # wiped (the real check — via the open debug char)
        with pytest.raises((BleakError, asyncio.TimeoutError)):   # window shut → refused; macOS hangs re-pairing
            await asyncio.wait_for(s2.read_info(), REFUSED_READ_S)
    await hostbt.cancel_pairing_dialog()                  # dismiss the dialog the refused read popped


@pytest.mark.slow
async def test_forgotten_client_re_pairs_not_locked_out(bonded_strip, strip_addr):
    """A client that dropped its half of the bond is NOT locked out: with the window reopened it re-pairs
    (REPEAT_PAIRING — the strip deletes its stale half and re-bonds) and access is restored.

    The refusal-while-shut half is test_unbonded_read_denied: a bond-gated read to prove it makes macOS
    refuse to re-pair the (shared, single) connection afterwards, so the two halves can't run against one
    Mac in one test — verified by serial (window reopens, but no repeat_pairing follows the poisoned read)."""
    await bonded_strip.client.disconnect()                # host-side forget can't target a "Connected" row
    await asyncio.sleep(2.0)                              # let System Settings drop the Connected state
    await hostbt.forget(strip_addr)                       # host drops its half; the strip keeps its bond
    async with connect(strip_addr) as s2:                # window reopened → REPEAT_PAIRING → access restored
        await hostbt.pair_in_window(s2)
        assert s2.debug.latest.bonds >= 1
        await s2.read_info()
