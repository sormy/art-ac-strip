"""The `logs` char: live streaming and since-boot backlog replay (debug builds)."""

import asyncio

import pytest
from bleak.exc import BleakError

from harness import connect

pytestmark = pytest.mark.extended


@pytest.mark.slow
async def test_replay_delivers_since_boot(strip_addr):
    async with connect(strip_addr) as s:
        await s.debug.reboot()
    await asyncio.sleep(9.0)   # restart + CONFIG_APP_BOOT_DELAY_MS (debug: 5 s) + re-advertise, with margin
    for attempt in range(2):
        try:
            async with connect(strip_addr) as s:
                sink = await s.start_logs()
                await sink.replay()
                await sink.wait_since(0, r"button: init", timeout=10.0)   # a boot-only line ⇒ history replayed
                assert "led: init" in sink.text
            return
        except BleakError:   # a marginal link drops mid-replay — reconnect and replay again
            if attempt == 1:
                raise
            await asyncio.sleep(2.0)
