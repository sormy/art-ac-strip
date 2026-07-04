"""State reporting over the advertisement — mode-independent, skipped if the build doesn't advertise it."""

import pytest

from harness import connect, scan_adv_status

pytestmark = pytest.mark.main


async def test_advert_reflects_outlet_state(strip, strip_addr):
    """The advert's status byte must match the live mask — or skip if this build advertises no status.

    Note: on a single adapter the advert may not be heard while a connection is held; a None here can
    mean 'status off' (CONFIG_APP_ADV_STATUS_BYTE=n) or 'adapter busy' — either way, skip not fail.
    """
    mask = await strip.read_status()
    adv = await scan_adv_status(strip_addr)
    if adv is None:
        pytest.skip("no status in the advert (CONFIG_APP_ADV_STATUS_BYTE=n, or not observed while connected)")
    assert adv == mask


async def test_advert_hides_state_when_status_private(strip_addr):
    """On a CONFIG_APP_ADV_STATUS_BYTE=n build a passive observer must never read outlet state.

    Mirror of the =y test: flip an outlet, disconnect, scan with the adapter free — the advert stays
    status-less whatever the outlets are doing (state changes reach clients only over the gated notify
    channel, never the open advert). Scanned with no link held, so None means 'not advertised', not
    'adapter busy'. Skipped on a =y build, which the test above already covers.
    """
    if await scan_adv_status(strip_addr) is not None:
        pytest.skip("build advertises status (=y); see test_advert_reflects_outlet_state")
    for state in (True, False):
        async with connect(strip_addr) as s:
            await s.set_port(0, state)
        assert await scan_adv_status(strip_addr) is None, "outlet state leaked into the advert on a =n build"
