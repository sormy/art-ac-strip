"""Main: the control contract — flip, bulk, mask, and reject-don't-clamp.

Assumes a controllable link (open build, or an already-bonded/enrolled strip; see conftest modes).
"""

import asyncio

import pytest
from bleak.exc import BleakError

import wire as proto

pytestmark = pytest.mark.main


async def test_flip_each_outlet(strip):
    _, n = await strip.read_info()
    for port in range(n):
        await strip.set_port(port, True)
        assert proto.port_states(await strip.read_status())[port] is True
        await strip.set_port(port, False)
        assert proto.port_states(await strip.read_status())[port] is False


async def test_all_on_all_off(strip):
    _, n = await strip.read_info()
    await strip.write_ports(proto.encode_all_on())
    assert await strip.read_status() == (1 << n) - 1
    await strip.write_ports(proto.encode_all_off())
    assert await strip.read_status() == 0


async def test_set_mask(strip):
    _, n = await strip.read_info()
    mask = 0b0101 & ((1 << n) - 1)
    await strip.set_mask(mask)
    assert await strip.read_status() == mask


# 2-byte frame at N=6: out-of-range port (99), bad mask (bits above outlet 5 set), unknown op.
@pytest.mark.parametrize("command", [b"\x02\x63", b"\x01\xff", b"\x09\x00"])
async def test_invalid_rejected_no_change(strip, command):
    """Out-of-range port / bad-mask / unknown op → rejected whole, outlets untouched."""
    await strip.write_ports(proto.encode_all_off())
    with pytest.raises(BleakError):
        await strip.write_ports(command)
    assert await strip.read_status() == 0


async def test_notify_echoes_a_flip(strip):
    _, n = await strip.read_info()
    got: list[int] = []
    ev = asyncio.Event()
    await strip.subscribe_status(lambda m: (got.append(m), ev.set()))
    await strip.set_port(0, True)
    await asyncio.wait_for(ev.wait(), timeout=5.0)
    assert got and proto.port_states(got[-1])[0] is True
