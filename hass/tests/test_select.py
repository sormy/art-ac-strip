"""Select platform tests."""

from unittest.mock import AsyncMock, patch

from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from custom_components.art_ac_strip.const import CHR_DEFAULTS
from tests.helpers import setup_integration

OUTLET1 = "select.art_ac_strip_f4e5a2_outlet_1_power_on"
SYSTEM = "select.art_ac_strip_f4e5a2_default_power_on"

# byte 0 = system policy On; per-port = Off, On, Last state, Strip default, ...
DEFAULTS = bytes([1, 0, 1, 2, 3, 3, 3])


async def test_select_state_from_defaults(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, defaults=DEFAULTS)
    assert hass.states.get(OUTLET1).state == "Off"
    assert hass.states.get(SYSTEM).state == "On"
    assert (
        hass.states.get("select.art_ac_strip_f4e5a2_outlet_3_power_on").state
        == "Last state"
    )


async def test_select_outlet_option_writes(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, defaults=DEFAULTS)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: OUTLET1, ATTR_OPTION: "Strip default"},
        blocking=True,
    )
    assert (CHR_DEFAULTS, bytes([1, 3, 1, 2, 3, 3, 3])) in mock_ble.written
    assert hass.states.get(OUTLET1).state == "Strip default"


async def test_select_system_option_writes(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, defaults=DEFAULTS)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: SYSTEM, ATTR_OPTION: "Last state"},
        blocking=True,
    )
    assert (CHR_DEFAULTS, bytes([2, 0, 1, 2, 3, 3, 3])) in mock_ble.written
    assert hass.states.get(SYSTEM).state == "Last state"


async def test_outlet_select_blank_past_firmware_port_count(
    hass: HomeAssistant, mock_ble
) -> None:
    # Configured for 8 outlets but the strip reports 6 (7-byte defaults).
    await setup_integration(hass, mock_ble, port_count=8, defaults=DEFAULTS)
    assert hass.states.get(OUTLET1).state == "Off"
    assert (
        hass.states.get("select.art_ac_strip_f4e5a2_outlet_8_power_on").state
        == STATE_UNKNOWN
    )


async def test_select_unavailable_when_defaults_unreadable(
    hass: HomeAssistant, mock_ble
) -> None:
    # Background defaults read fails (not bonded) → selects have no value.
    with patch(
        "custom_components.art_ac_strip.device.establish_connection",
        AsyncMock(side_effect=TimeoutError),
    ):
        await setup_integration(hass, mock_ble)
    assert hass.states.get(OUTLET1).state == STATE_UNAVAILABLE
    assert hass.states.get(SYSTEM).state == STATE_UNAVAILABLE
