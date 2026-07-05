"""The `logs` char: live streaming and since-boot backlog replay (debug builds)."""

import asyncio

import pytest

from harness import connect

pytestmark = pytest.mark.extended


@pytest.mark.slow
async def test_replay_delivers_since_boot(strip_addr):
    async with connect(strip_addr) as s:
        await s.debug.reboot()
    await asyncio.sleep(6.0)   # let it restart + re-advertise
    async with connect(strip_addr) as s:
        sink = await s.start_logs()
        await sink.replay()
        await sink.wait_since(0, r"button: init", timeout=10.0)   # a boot-only line ⇒ history replayed
        assert "led: init" in sink.text
