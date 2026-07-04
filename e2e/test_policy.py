"""Power-on policy — round-trip, rejection, and (the big functional gap) the resolve-at-boot scenarios.

The scenarios set a policy, power-cycle via the debug char, and assert the status mask the strip boots
into. Not covered here (needs an oscilloscope, not BLE): glitch-free boot — the sub-second Off→settle
transient is gone by the time we reconnect. That stays manual in docs/E2E.md.
"""

import asyncio

import pytest
from bleak.exc import BleakError

import wire as proto
from harness import connect, reboot_and_read_status

pytestmark = pytest.mark.extended

_P = proto.PortPowerOnPolicy


def _policy(n: int, system: _P, per_port: list[_P]) -> proto.PowerOnPolicy:
    return proto.PowerOnPolicy(per_port=per_port + [_P.INHERIT] * (n - len(per_port)), system=system)


async def test_policy_round_trips(strip):
    _, n = await strip.read_info()
    want = _policy(n, _P.OFF, [_P.ON, _P.LAST])
    await strip.write_policy(want)
    assert await strip.read_policy() == want


async def test_system_policy_out_of_range_rejected(strip):
    bad = bytes([0x03]) + bytes(proto.POLICY_LEN - 1)   # system=INHERIT is illegal (byte0 > LAST)
    with pytest.raises(BleakError):
        await strip.client.write_gatt_char(proto.CHR_POLICY, bad, response=True)


@pytest.mark.destructive
async def test_policy_persists_across_reboot(strip, strip_addr):
    _, n = await strip.read_info()
    want = _policy(n, _P.ON, [_P.LAST] * n)
    await strip.write_policy(want)
    await strip.debug.reboot()
    await asyncio.sleep(6.0)
    async with connect(strip_addr) as s2:
        assert await s2.read_policy() == want


@pytest.mark.destructive
@pytest.mark.slow
async def test_system_on_boots_inherit_ports_on(strip, strip_addr):
    _, n = await strip.read_info()
    await strip.write_policy(_policy(n, _P.ON, [_P.INHERIT] * n))
    assert await reboot_and_read_status(strip, strip_addr) == (1 << n) - 1   # all inherit ON → all on


@pytest.mark.destructive
@pytest.mark.slow
async def test_system_off_boots_inherit_ports_off(strip, strip_addr):
    _, n = await strip.read_info()
    await strip.write_policy(_policy(n, _P.OFF, [_P.INHERIT] * n))
    assert await reboot_and_read_status(strip, strip_addr) == 0


@pytest.mark.destructive
@pytest.mark.slow
async def test_per_port_override_wins_over_system(strip, strip_addr):
    _, n = await strip.read_info()
    await strip.write_policy(_policy(n, _P.OFF, [_P.ON]))   # system Off, port 0 forced On
    assert await reboot_and_read_status(strip, strip_addr) == 0b1


@pytest.mark.destructive
@pytest.mark.slow
async def test_last_state_restores_across_reboot(strip, strip_addr):
    _, n = await strip.read_info()
    await strip.write_policy(_policy(n, _P.OFF, [_P.LAST] * n))
    live = 0b0011 & ((1 << n) - 1)
    await strip.set_mask(live)
    await asyncio.sleep(7.0)   # > CONFIG_APP_PORTS_COMMIT_DEBOUNCE_MS (5 s) so last-state hits NVS
    assert await reboot_and_read_status(strip, strip_addr) == live
