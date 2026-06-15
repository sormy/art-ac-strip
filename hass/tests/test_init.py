"""Setup / unload and entity-creation tests."""

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.art_ac_strip.const import DOMAIN
from tests.helpers import ADDRESS, setup_integration

from pytest_homeassistant_custom_component.common import MockConfigEntry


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
