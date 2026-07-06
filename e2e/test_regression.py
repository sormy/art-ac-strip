"""Regression: one test per bug we actually shipped and fixed. These must never come back.

Each test names the symptom and the fix commit. Some need a bonded/hmac build or a second
connection or a factory reset — they carry the matching marker and skip when not applicable, but the
intent stays recorded so the check is real the day the environment can run it.
"""

import asyncio
import re

import pytest
from bleak.exc import BleakError

import hostbt
import wire as proto
from harness import REFUSED_READ_S, connect

pytestmark = pytest.mark.regression

RECONNECT_SETTLE_S = 1.0   # pause between a drop and the reconnect — a back-to-back reconnect can hang connect


# fd644b9 + bonded spec — a bonded reconnect must re-materialise the persisted CCCD server-side, with no
# client re-subscribe, so notifications resume (the track-on-first-sight fix keeps that restore alive).
# Subscribe (persist the CCCD), drop, reconnect WITHOUT re-subscribing ports, and confirm the strip logs
# the restore. bleak rewrites the CCCD on every start_notify, so asserting the restore — not a fresh
# subscribe — is the only way to actually exercise the spec path.
@pytest.mark.bonded
async def test_notify_alive_after_reconnect(strip_addr):
    async with connect(strip_addr) as s:
        await s.subscribe_status(lambda _m: None)   # persist the ports CCCD for this bond
        await asyncio.sleep(0.5)
    await asyncio.sleep(RECONNECT_SETTLE_S)         # let the link fully drop + re-advertise before reconnecting
    async with connect(strip_addr) as s:            # reconnect — do NOT re-subscribe ports
        logs = await s.start_logs()
        await logs.replay()
        await asyncio.sleep(1.0)
        after = logs.text[logs.text.rfind("enc_change") :]   # this reconnect onward
        assert re.search(r"subscribe conn=\d+ .*notify=1.*reason=restore", after), \
            "bonded reconnect did not restore a persisted subscription server-side"


# df326b3 / store_write — the enrollment window closed on ANY bonded reconnect; it must close only on
# a genuinely new bond. Open the window, drop, then reconnect (a restore): the window must survive it,
# breathing intact — the returning peer is not a new enrolment.
@pytest.mark.bonded
async def test_window_survives_a_returning_bonded_client(strip_addr):
    async with connect(strip_addr) as s:
        await s.debug.open_window()
        await asyncio.sleep(0.3)
        assert s.debug.latest.window_open
    await asyncio.sleep(RECONNECT_SETTLE_S)
    async with connect(strip_addr) as s:      # a bonded reconnect = a restore, not a new bond
        await s.read_info()                    # force encryption → the restore path
        st = await s.debug.refresh()           # connect() already subscribed debug; just re-read
        assert st and st.led == "BREATHE", "a bonded reconnect clobbered the armed LED"
        assert st.window_open, "a bonded reconnect wrongly closed the window"
        await s.debug.button(200)              # cancel the window we opened — don't leak it to later tests


# fd644b9 (restore race) + the window-close family — a bonded reconnect must RESTORE (re-encrypt with the
# stored LTK), not re-pair. GATT can't tell them apart; the firmware's log is the oracle. The backlog
# survives the client drop, so read it on the fresh link: the most recent enc_change must be a restore.
@pytest.mark.bonded
async def test_reconnect_restores_does_not_repair(strip_addr):
    async with connect(strip_addr) as s:
        await s.read_info()                   # establish an encrypted, bonded link
    await asyncio.sleep(RECONNECT_SETTLE_S)
    async with connect(strip_addr) as s:      # reconnect
        logs = await s.start_logs()
        await logs.replay()                   # since-boot backlog includes this reconnect's enc_change
        await asyncio.sleep(1.0)
        seen = re.findall(r"enc_change conn=\d+ bonded=1 ok \((restored|new bond)\)", logs.text)
        assert seen, "no bonded enc_change in the backlog"
        assert seen[-1] == "restored", f"a bonded reconnect re-paired instead of restoring: {seen[-1]!r}"
        assert "store write failed" not in logs.text


# store_entry_unchanged — NimBLE re-persists identical CCCD/CSFC entries on every bonded reconnect
# (delete + rewrite, no same-value check), so each reconnect used to burn a flash write. The dedup must
# skip them: a genuine descriptor write logs "descriptor persisted"; a restore of an unchanged one must
# not. Subscribe (persist the CCCDs), reconnect, and check no persist line follows the restore.
@pytest.mark.bonded
async def test_reconnect_does_not_rewrite_unchanged_cccd(strip_addr):
    async with connect(strip_addr) as s:
        await s.subscribe_status(lambda _m: None)   # persist the ports + logs CCCDs
        await s.start_logs()
        await asyncio.sleep(1.0)
    await asyncio.sleep(RECONNECT_SETTLE_S)
    async with connect(strip_addr) as s:            # bonded reconnect: restores identical CCCDs
        logs = await s.start_logs()
        await logs.replay()
        await asyncio.sleep(1.5)
        after = logs.text[logs.text.rfind("enc_change") :]   # this reconnect's restore onward
        assert "descriptor persisted" not in after, "a bonded reconnect rewrote an unchanged descriptor"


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
@pytest.mark.pairing_poison
async def test_unbonded_read_denied(unbonded_strip):
    # No bond → the strip refuses the read. macOS turns that refusal into a re-pair attempt that hangs (window
    # shut, so it never completes) rather than a clean error, so accept either — both mean "got nothing".
    with pytest.raises((BleakError, asyncio.TimeoutError)):
        await asyncio.wait_for(unbonded_strip.client.read_gatt_char(proto.CHR_PORTS), REFUSED_READ_S)
    await hostbt.cancel_pairing_dialog()   # dismiss the dialog the read popped


# OTA regressions (0663604 erase-storm, mid-flash safety) are NOT here — automating them needs a real
# ~1 MB image, a second adapter, and watching the flash, which BLE-from-one-host can't do. They stay
# in docs/E2E.md as manual checks.


# fd644b9 (log framing) — truncated/over-long lines used to emit a NUL and drop their newline; the
# drain used to cut chunks mid-line. Every streamed log line must be clean UTF-8, newline-framed.
@pytest.mark.slow
async def test_log_stream_is_clean_lines(strip_addr):
    for attempt in range(2):
        try:
            async with connect(strip_addr) as s:
                chunks: list[bytes] = []
                got = asyncio.Event()

                def on(_s: object, data: bytearray) -> None:
                    chunks.append(bytes(data))
                    got.set()

                await s.client.start_notify(proto.CHR_LOGS, on)
                await s.debug.button(200)   # generate some log traffic (a gesture)
                await asyncio.wait_for(got.wait(), timeout=8.0)
                blob = b"".join(chunks)
                assert b"\x00" not in blob, "a NUL leaked into the log stream"
                blob.decode("utf-8")        # must be valid UTF-8, not a mid-codepoint cut
            return
        except BleakError:   # transient link drop — reconnect and retry
            if attempt == 1:
                raise
            await asyncio.sleep(2.0)
