"""State reporting over the advertisement — mode-independent, skipped if the build doesn't advertise it."""

import pytest

from harness import scan_adv_status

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
