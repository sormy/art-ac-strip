"""open+hmac-cmd — signed control, enrollment window, replay + counter, key persistence.

Auto-skips unless the flashed firmware exposes the counter char (detected as `hmac`). Reads are open
(no key needed) so the non-mutating checks use the plain `strip`; anything that enrolls a key is
destructive and uses `enrolled_strip`.
"""

import asyncio

import pytest
from bleak.exc import BleakError

import wire as proto
from harness import SECRET, SECRET_B, connect

pytestmark = pytest.mark.hmac

_ON0 = proto.encode_set_port(0, True)
_OFF0 = proto.encode_set_port(0, False)
_WRONG = bytes(range(200, 232))   # a key that was never enrolled


async def test_reads_are_open(strip):
    """Status, counter, and info read with no key at all."""
    await strip.read_status()
    await strip.read_counter()
    v, _ = await strip.read_info()
    assert v == proto.CONTRACT_VERSION


async def test_unsigned_write_denied(strip):
    with pytest.raises(BleakError):   # bypass the transport's signing — a bare command has no envelope
        await strip.client.write_gatt_char(proto.CHR_PORTS, _ON0, response=True)


async def test_wrong_key_denied(strip):
    await strip.sync_counter()
    with pytest.raises(BleakError):
        await strip.signed_ports(_WRONG, _ON0)   # envelope ok, key not in table → AUTH_FAILED (0x80), no pairing


async def test_enroll_refused_outside_window(strip):
    with pytest.raises(BleakError):
        await strip.enroll(SECRET)   # window shut → WRITE_REQ_REJECTED, nothing stored


@pytest.mark.destructive
async def test_signed_command_controls(enrolled_strip):
    await enrolled_strip.signed_ports(SECRET, _ON0)
    assert proto.port_states(await enrolled_strip.read_status())[0] is True
    await enrolled_strip.signed_ports(SECRET, _OFF0)
    assert proto.port_states(await enrolled_strip.read_status())[0] is False


@pytest.mark.destructive
async def test_replay_rejected(enrolled_strip):
    used = enrolled_strip.counter
    await enrolled_strip.signed_ports(SECRET, _ON0)          # counter `used` accepted, advances
    with pytest.raises(BleakError):
        await enrolled_strip.signed_ports(SECRET, _OFF0, counter=used)   # same counter → replay


@pytest.mark.destructive
@pytest.mark.slow
async def test_key_persists_and_counter_resyncs_across_reboot(enrolled_strip, strip_addr):
    await enrolled_strip.debug.reboot()
    await asyncio.sleep(8.0)   # restart + CONFIG_APP_BOOT_DELAY_MS (debug: 5 s) + re-advertise, with margin
    async with connect(strip_addr) as s2:
        await s2.sync_counter()                              # counter floor jumped — read + resume
        await s2.signed_ports(SECRET, _ON0)                 # same key still controls, no re-enroll
        assert proto.port_states(await s2.read_status())[0] is True


@pytest.mark.destructive
async def test_second_key_also_controls(enrolled_strip):
    await enrolled_strip.debug.open_window()                 # a fresh window admits another key
    await enrolled_strip.enroll(SECRET_B)
    await enrolled_strip.sync_counter()
    await enrolled_strip.signed_ports(SECRET_B, _ON0)       # key B controls
    assert proto.port_states(await enrolled_strip.read_status())[0] is True
    await enrolled_strip.signed_ports(SECRET, _OFF0)        # key A still controls too
    assert proto.port_states(await enrolled_strip.read_status())[0] is False


@pytest.mark.destructive
@pytest.mark.slow
async def test_table_full_evicts_oldest(clean_strip):
    """Enroll past the table limit → the oldest key is evicted (default EVICT_OLDEST build)."""
    s = clean_strip
    keys = [bytes([i]) * proto.AUTH_SECRET_LEN for i in range(1, proto.AUTH_MAX_SECRETS + 2)]
    for k in keys:                                           # N+1 enrollments, each in its own window
        await s.debug.open_window()
        await s.enroll(k)
    await s.sync_counter()
    await s.signed_ports(keys[-1], _ON0)                    # newest key works
    assert proto.port_states(await s.read_status())[0] is True
    with pytest.raises(BleakError):
        await s.signed_ports(keys[0], _OFF0)               # oldest key was evicted
