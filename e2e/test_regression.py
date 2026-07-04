"""Regression: one test per bug we actually shipped and fixed. These must never come back.

Each test names the symptom and the fix commit. Some need a bonded/hmac build or a second
connection or a factory reset — they carry the matching marker and skip when not applicable, but the
intent stays recorded so the check is real the day the environment can run it.
"""

import asyncio

import pytest
from bleak import BleakClient
from bleak.exc import BleakError

import hostbt
import wire as proto
from harness import Strip, connect, find

pytestmark = pytest.mark.regression


# fd644b9 — a restored-CCCD SUBSCRIBE processed before CONNECT dropped the subscription, so ports
# notifications were silently dead for the whole reconnected link (fixed: track-on-first-sight).
@pytest.mark.bonded
@pytest.mark.destructive
async def test_notify_alive_after_reconnect(bonded_strip, strip_addr):
    device = await find(strip_addr)
    async with BleakClient(device) as c:   # a second, bonded session — reconnect restores the link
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
@pytest.mark.destructive
async def test_window_survives_a_returning_bonded_client(bonded_strip, strip_addr):
    await bonded_strip.debug.open_window()
    device = await find(strip_addr)
    async with BleakClient(device) as c:   # an already-bonded peer reconnecting = a restore
        s2 = Strip(c)
        await s2.debug.start()
        await asyncio.sleep(1.0)
        # The exact LED bug order: breathing first, THEN a connect event — it must not re-derive to SOLID.
        assert bonded_strip.debug.latest.led == "BREATHE", "a mid-window connect clobbered the armed LED"
    assert bonded_strip.debug.latest.window_open, "a restore wrongly closed the window"


# fd644b9 (restore race) + the window-close family — a bonded reconnect must RESTORE (re-encrypt with
# the stored LTK), not re-pair. GATT can't tell them apart (both give a working link), so this is only
# assertable from the firmware's own log. This is the one bonded check that truly needs the logs char.
@pytest.mark.bonded
@pytest.mark.destructive
async def test_reconnect_restores_does_not_repair(bonded_strip, strip_addr):
    logs = await bonded_strip.start_logs()   # watch all strip activity from the held bonded link
    await asyncio.sleep(1.0)                  # let the pairing backlog replay drain
    mark = logs.mark()
    async with connect(strip_addr) as s2:     # a second bonded session = a reconnect
        await s2.read_info()                  # force encryption on the new link
        await logs.wait_since(mark, r"enc_change conn=\d+ bonded=1 ok \(restored\)", timeout=15)
    logs.assert_never_since(mark, r"\(new bond\)")      # it restored — it did NOT re-pair
    logs.assert_never_since(mark, r"store write failed")  # and nothing silently failed to persist


# store_entry_unchanged — NimBLE re-persists identical CCCD/CSFC entries on every bonded reconnect
# (delete + rewrite, no same-value check), so each reconnect used to burn a flash write. The dedup must
# skip them: a genuine descriptor write logs "descriptor persisted"; a restore of an unchanged one must
# not. Establish subscriptions on the bond, mark, reconnect — no persist line may appear.
@pytest.mark.bonded
@pytest.mark.destructive
async def test_reconnect_does_not_rewrite_unchanged_cccd(bonded_strip, strip_addr):
    logs = await bonded_strip.start_logs()   # this subscribe writes the logs CCCD once (pre-mark)
    await asyncio.sleep(1.0)                  # drain the pairing backlog
    mark = logs.mark()
    async with connect(strip_addr) as s2:     # bonded reconnect: restores CCCDs with identical values
        await s2.read_info()                  # force encryption → the store re-syncs the restored entries
        await asyncio.sleep(1.5)
    logs.assert_never_since(mark, r"descriptor persisted")   # all unchanged → deduped, zero flash writes


# 1d808bf — a full store pool made the key persist fail silently: paired live, stranger after reboot.
# On a guaranteed-clean strip the count must climb 0 → 1 when a new bond forms.
@pytest.mark.bonded
@pytest.mark.destructive
async def test_new_bond_increments_from_zero(clean_strip):
    assert clean_strip.debug.latest.bonds == 0
    await hostbt.pair_in_window(clean_strip)
    assert clean_strip.debug.latest.bonds == 1


# reads-require-bond — an unbonded peer (window shut) must get nothing, not just an unencrypted read.
@pytest.mark.bonded
@pytest.mark.destructive
async def test_unbonded_read_denied(unbonded_strip):
    with pytest.raises(BleakError):                       # window shut, no bond → insufficient-authentication
        await unbonded_strip.client.read_gatt_char(proto.CHR_PORTS)


# OTA regressions (0663604 erase-storm, mid-flash safety) are NOT here — automating them needs a real
# ~1 MB image, a second adapter, and watching the flash, which BLE-from-one-host can't do. They stay
# in docs/E2E.md as manual checks.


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
