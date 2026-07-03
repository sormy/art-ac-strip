"""Setup / unload and entity-creation tests."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.art_ac_strip.const import DOMAIN
from tests.helpers import ADDRESS, setup_integration

from pytest_homeassistant_custom_component.common import MockConfigEntry


class _StopLoop(Exception):
    """Sentinel raised from a patched sleep to break an otherwise-infinite poll loop."""


async def test_setup_creates_switches_and_selects(
    hass: HomeAssistant, mock_ble
) -> None:
    await setup_integration(hass, mock_ble, port_count=4, mask=0b0101)
    # 4 outlet switches + (4 outlet selects + 1 system select)
    assert len(hass.states.async_entity_ids("switch")) == 4
    assert len(hass.states.async_entity_ids("select")) == 5


async def test_setup_not_ready_without_ble_device(
    hass: HomeAssistant, enable_bluetooth
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, data={"address": ADDRESS, "port_count": 6}
    )
    entry.add_to_hass(hass)
    with patch(
        "homeassistant.components.bluetooth.async_ble_device_from_address",
        return_value=None,
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(hass: HomeAssistant, mock_ble) -> None:
    entry = await setup_integration(hass, mock_ble)
    assert entry.state is ConfigEntryState.LOADED
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_poll_policy_heals_and_retries_on_failure() -> None:
    """A failed policy read is swallowed, the link is healed, and the loop retries sooner."""
    from bleak.exc import BleakError
    from custom_components.art_ac_strip import _poll_policy
    from custom_components.art_ac_strip.const import POLICY_RETRY_INTERVAL

    class FakeDevice:
        policy = None
        address = ADDRESS

        def __init__(self) -> None:
            self.heals = 0

        async def async_load_policy(self) -> None:
            raise BleakError("link wedged")

        async def async_reset_connection(self) -> None:
            self.heals += 1

    device = FakeDevice()
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)
        if len(sleeps) == 2:
            raise _StopLoop   # two ticks: the 2nd failure exercises the warn-once guard

    with patch("custom_components.art_ac_strip.asyncio.sleep", fake_sleep):
        with pytest.raises(_StopLoop):
            await _poll_policy(device)  # type: ignore[arg-type]
    assert device.heals == 2                          # each failed tick healed the wedged link
    assert sleeps == [POLICY_RETRY_INTERVAL] * 2      # not loaded → retry sooner, every tick


async def test_poll_policy_populates_then_relaxes() -> None:
    """A successful read populates the selects; once loaded the loop polls on the relaxed cadence."""
    from custom_components.art_ac_strip import _poll_policy
    from custom_components.art_ac_strip.const import POLICY_POLL_INTERVAL

    class FakeDevice:
        address = ADDRESS

        def __init__(self) -> None:
            self.policy: object | None = None

        async def async_load_policy(self) -> None:
            self.policy = object()

        async def async_reset_connection(self) -> None:
            raise AssertionError("must not heal on a successful read")

    device = FakeDevice()
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)
        raise _StopLoop

    with patch("custom_components.art_ac_strip.asyncio.sleep", fake_sleep):
        with pytest.raises(_StopLoop):
            await _poll_policy(device)  # type: ignore[arg-type]
    assert device.policy is not None
    assert sleeps == [POLICY_POLL_INTERVAL]           # loaded → relaxed cadence


async def test_poll_status_subscribes_when_adverts_lack_status() -> None:
    """A strip whose adverts carry no status (ADV_STATUS_BYTE=n) → subscribe over a link; heal + retry."""
    from bleak.exc import BleakError
    from custom_components.art_ac_strip import _poll_status

    class FakeDevice:
        address = ADDRESS
        advert_has_status = False   # adverts carry no status → must subscribe over a connection

        def __init__(self) -> None:
            self.mask: int | None = None
            self.pulls = 0
            self.heals = 0

        async def async_load_status(self) -> None:
            self.pulls += 1
            if self.pulls == 1:
                raise BleakError("link wedged")   # first tick fails → must heal + retry
            self.mask = 0b0101

        async def async_reset_connection(self) -> None:
            self.heals += 1

    device = FakeDevice()
    ticks = 0

    async def fake_sleep(_delay: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 3:
            raise _StopLoop   # sleep tops the loop: 3 ticks ⇒ 2 pull cycles, then break

    with patch("custom_components.art_ac_strip.asyncio.sleep", fake_sleep):
        with pytest.raises(_StopLoop):
            await _poll_status(device)  # type: ignore[arg-type]
    assert device.pulls == 2          # retried after the first failure
    assert device.heals == 1          # healed the wedged link
    assert device.mask == 0b0101      # second pull landed


async def test_poll_status_skips_when_adverts_carry_status() -> None:
    """A strip that advertises status (default) never pins a link — HA de-dups the stable repeats."""
    from custom_components.art_ac_strip import _poll_status

    class FakeDevice:
        address = ADDRESS
        advert_has_status = True   # adverts deliver every change → no link needed

        def __init__(self) -> None:
            self.pulls = 0

        async def async_load_status(self) -> None:
            self.pulls += 1

    device = FakeDevice()
    ticks = 0

    async def fake_sleep(_delay: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks >= 3:
            raise _StopLoop

    with patch("custom_components.art_ac_strip.asyncio.sleep", fake_sleep):
        with pytest.raises(_StopLoop):
            await _poll_status(device)  # type: ignore[arg-type]
    assert device.pulls == 0   # adverts carry status → never subscribed


async def test_poll_status_waits_when_no_advert_yet() -> None:
    """No advert seen yet (advert_has_status is None) → wait for one, don't pin a link."""
    from custom_components.art_ac_strip import _poll_status

    class FakeDevice:
        address = ADDRESS
        advert_has_status = None   # cold start, no advert observed

        def __init__(self) -> None:
            self.pulls = 0

        async def async_load_status(self) -> None:
            self.pulls += 1

    device = FakeDevice()
    ticks = 0

    async def fake_sleep(_delay: float) -> None:
        nonlocal ticks
        ticks += 1
        if ticks >= 3:
            raise _StopLoop

    with patch("custom_components.art_ac_strip.asyncio.sleep", fake_sleep):
        with pytest.raises(_StopLoop):
            await _poll_status(device)  # type: ignore[arg-type]
    assert device.pulls == 0   # unknown → wait, don't subscribe


async def test_remove_entry_clears_bond(hass: HomeAssistant, mock_ble) -> None:
    """Removing the device must forget the host's BlueZ bond — no stale pairing left behind."""
    entry = await setup_integration(hass, mock_ble)
    with patch("custom_components.art_ac_strip.remove_bond", AsyncMock()) as remove:
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    remove.assert_awaited_once_with(ADDRESS)
