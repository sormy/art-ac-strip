"""Extended: power-on policy round-trips over the wire and survives a reboot."""

import asyncio

import pytest

from art_ac_strip_cli import protocol as proto
from harness import Strip, find

pytestmark = pytest.mark.extended


async def test_policy_round_trips(strip):
    _, n = await strip.read_info()
    want = proto.PowerOnPolicy(
        per_port=[proto.PortPowerOnPolicy.ON, proto.PortPowerOnPolicy.LAST]
        + [proto.PortPowerOnPolicy.INHERIT] * (n - 2),
        system=proto.PortPowerOnPolicy.OFF,
    )
    await strip.write_policy(want)
    assert await strip.read_policy() == want


async def test_system_policy_out_of_range_rejected(strip):
    from bleak.exc import BleakError

    bad = bytes([0x03]) + bytes(proto.POLICY_LEN - 1)   # system=INHERIT is illegal (byte0 > LAST)
    with pytest.raises(BleakError):
        await strip.client.write_gatt_char(proto.CHR_POLICY, bad, response=True)


@pytest.mark.destructive
async def test_policy_persists_across_reboot(strip, strip_addr):
    _, n = await strip.read_info()
    want = proto.PowerOnPolicy(
        per_port=[proto.PortPowerOnPolicy.LAST] * n, system=proto.PortPowerOnPolicy.ON
    )
    await strip.write_policy(want)
    await strip.debug.reboot()
    await asyncio.sleep(5.0)
    device = await find(strip_addr)
    from bleak import BleakClient

    async with BleakClient(device) as c:
        s2 = Strip(c)
        await s2.debug.start()
        assert await s2.read_policy() == want
