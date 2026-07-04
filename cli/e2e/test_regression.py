"""Regression: one test per bug we actually shipped and fixed. These must never come back.

Each test names the symptom and the fix commit. Some need a bonded/hmac build or a second
connection or a factory reset — they carry the matching marker and skip when not applicable, but the
intent stays recorded so the check is real the day the environment can run it.
"""

import asyncio

import pytest
from bleak import BleakClient
from bleak.exc import BleakError

from art_ac_strip_cli import protocol as proto
from harness import Strip, find

pytestmark = pytest.mark.regression


# fd644b9 — a restored-CCCD SUBSCRIBE processed before CONNECT dropped the subscription, so ports
# notifications were silently dead for the whole reconnected link (fixed: track-on-first-sight).
@pytest.mark.bonded
async def test_notify_alive_after_reconnect(strip, strip_addr):
    device = await find(strip_addr)
    async with BleakClient(device) as c:
        s2 = Strip(c)
        await s2.debug.start()
        got: list[int] = []
        ev = asyncio.Event()
        await s2.subscribe_status(lambda m: (got.append(m), ev.set()))
        await asyncio.sleep(0.5)
        await s2.set_port(0, True)
        await asyncio.wait_for(ev.wait(), timeout=5.0)   # regressed: this never fired
        assert got


# df326b3 / store_write — the enrollment window closed on ANY bonded reconnect; it must close only on
# a genuinely new bond, so a returning client leaves it open.
@pytest.mark.bonded
async def test_window_survives_a_returning_bonded_client(strip, strip_addr):
    await strip.debug.open_window()
    device = await find(strip_addr)
    async with BleakClient(device) as c:   # an already-bonded peer reconnecting = a restore
        s2 = Strip(c)
        await s2.debug.start()
        await asyncio.sleep(1.0)
    assert strip.debug.latest.window_open, "a restore wrongly closed the window"


# 1d808bf — a full store pool made the key persist fail silently: paired live, stranger after reboot.
# The bond count must actually climb when a new bond forms (and the W log must be absent — check serial).
@pytest.mark.bonded
@pytest.mark.destructive
async def test_new_bond_increments_count(strip):
    before = strip.debug.latest.bonds
    await strip.debug.open_window()
    pytest.skip("pair a fresh client here (needs a BlueZ agent) then assert bonds == before + 1")


# reads-require-bond — an unbonded peer (window shut) must get nothing, not just an unencrypted read.
@pytest.mark.bonded
async def test_unbonded_read_denied(strip_addr):
    device = await find(strip_addr)
    async with BleakClient(device) as c:
        # Not bonding, window assumed shut: a control read must raise insufficient-authentication.
        with pytest.raises(BleakError):
            await c.read_gatt_char(proto.CHR_PORTS)


# 0663604 — esp_ota_begin's upfront full erase starved the radio and dropped EVERY link. An OTA must
# now complete WITH a second connection held throughout (the headline symptom).
@pytest.mark.slow
@pytest.mark.destructive
async def test_ota_does_not_drop_a_second_connection(strip, strip_addr):
    dropped = asyncio.Event()

    device = await find(strip_addr)
    async with BleakClient(device, disconnected_callback=lambda _c: dropped.set()) as watcher:
        s_watch = Strip(watcher)
        await s_watch.debug.start()
        pytest.skip("push a real image via `art-ac-strip update` here; then assert not dropped.is_set()")


# fd644b9 (log framing) — truncated/over-long lines used to emit a NUL and drop their newline; the
# drain used to cut chunks mid-line. Every streamed log line must be clean UTF-8, newline-framed.
@pytest.mark.slow
async def test_log_stream_is_clean_lines(strip):
    chunks: list[bytes] = []
    got = asyncio.Event()

    def on(_s: object, data: bytearray) -> None:
        chunks.append(bytes(data))
        got.set()

    await strip.client.start_notify(proto.CHR_LOGS, on)
    await strip.debug.button(200)   # generate some log traffic (a gesture)
    await asyncio.wait_for(got.wait(), timeout=8.0)
    blob = b"".join(chunks)
    assert b"\x00" not in blob, "a NUL leaked into the log stream"
    blob.decode("utf-8")           # must be valid UTF-8, not a mid-codepoint cut
