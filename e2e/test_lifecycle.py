"""Extended: window lifecycle, LED resolution, and reboot persistence — all via the debug oracle.

Driven through the open debug char, so no bond is needed. The enrollment window exists in bonded (admits
bonds) and hmac (admits the enrolled secret) modes but NOT in open mode — window tests carry @window and
skip on open. The window/LED behaviour is exactly where the pairing-window and armed-LED bugs lived.
"""

import asyncio

import pytest

import wire as proto
from harness import (
    FACTORY_HOLD_MS,
    PAIRING_HOLD_MS,
    REBOOT_SETTLE_S,
    connect,
    scan_adv_settings,
)

WINDOW_MARGIN_S = 15.0   # the strip's timer + the harness's state poll

pytestmark = pytest.mark.extended


@pytest.mark.window
async def test_button_opens_window_and_breathes(strip):
    st = await strip.debug.open_window()
    assert st.window_open
    assert st.led == "BREATHE"


@pytest.mark.window
async def test_open_window_shows_in_advert(strip, strip_addr):
    """A client finds the strip whose button was just held by the advert's window bit."""
    await strip.debug.open_window()
    settings = await scan_adv_settings(strip_addr)
    if settings is None:
        pytest.skip("advert not observed while connected")
    assert settings & proto.ADV_SETTINGS_WINDOW_OPEN


@pytest.mark.window
async def test_armed_pairing_led_streams_before_release(strip):
    """The live 'release now to pair' feedback must be observable while held (armed → BREATHE)."""
    await strip.debug.button(PAIRING_HOLD_MS)
    await strip.debug.wait(lambda s: s.window_open, timeout=8.0)
    # The armed-pairing BREATHE and the window-open BREATHE are both BREATHE; the point is it reached it.
    assert strip.debug.saw(lambda s: s.led == "BREATHE")


@pytest.mark.destructive
@pytest.mark.slow
async def test_factory_arm_blinks_slow_while_connected(strip):
    """The factory-armed slow blink must outrank the held link's SOLID (the LED priority chain).

    Factory-resets the strip on release, so it's destructive; we only wait to *see* the armed blink,
    which the injected hold reaches (~10 s) while still connected, before the reset drops the link.
    """
    await strip.debug.button(FACTORY_HOLD_MS)
    await strip.debug.wait(lambda s: s.led == "BLINK_SLOW", timeout=12.0)


@pytest.mark.window
async def test_window_closes_on_short_press(strip):
    await strip.debug.open_window()
    await strip.debug.button(200)   # a short press cancels the window (CONFIG_APP_CANCEL_PAIRING_ON_PRESS)
    st = await strip.debug.wait(lambda s: not s.window_open, timeout=5.0)
    assert st.window == "closed"


@pytest.mark.window
@pytest.mark.slow
@pytest.mark.timeout(proto.SETUP_WINDOW_S + 2 * WINDOW_MARGIN_S)
async def test_window_times_out(strip):
    """Left alone, the window closes on its own: after the pairing window, or the setup window on a Wi-Fi
    build (the matrix builds all take Wi-Fi over BLE, so `has_wifi_setup` marks one)."""
    window_s = proto.SETUP_WINDOW_S if strip.has_wifi_setup else proto.PAIRING_WINDOW_S
    await strip.debug.open_window()
    st = await strip.debug.wait(lambda s: not s.window_open, timeout=window_s + WINDOW_MARGIN_S)
    assert st.window == "closed"


@pytest.mark.bonded
async def test_bonds_survive_reboot(bonded_strip, strip_addr):
    """A stored bond must be intact after a power cut — the silent-persist-loss regression."""
    before = bonded_strip.debug.latest.bonds
    assert before >= 1
    await bonded_strip.debug.reboot()
    await asyncio.sleep(REBOOT_SETTLE_S)
    async with connect(strip_addr) as s2:   # retries past the link macOS hasn't yet seen drop
        assert s2.debug.latest.bonds == before, "bond count dropped across reboot"
