"""Select platform tests."""

from unittest.mock import AsyncMock, patch

from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from custom_components.art_ac_strip.const import CHR_POLICY
from tests.helpers import setup_integration

OUTLET1 = "select.art_ac_strip_f4e5a2_outlet_1_power_on"
SYSTEM = "select.art_ac_strip_f4e5a2_system_power_on"

# system policy On; per-port = Off, On, Last state, System, System, System → packed [1, 0xE4, 0x0F]
POLICY = bytes([1, 0xE4, 0x0F])


async def test_select_state_from_policy(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, policy=POLICY)
    assert hass.states.get(OUTLET1).state == "Off"
    assert hass.states.get(SYSTEM).state == "On"
    assert (
        hass.states.get("select.art_ac_strip_f4e5a2_outlet_3_power_on").state
        == "Last state"
    )


async def test_select_outlet_option_writes(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, policy=POLICY)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: OUTLET1, ATTR_OPTION: "System"},
        blocking=True,
    )
    assert (CHR_POLICY, bytes([1, 0xE7, 0x0F])) in mock_ble.written   # port 0 → System (wire 3)
    assert hass.states.get(OUTLET1).state == "System"


async def test_select_system_option_writes(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, policy=POLICY)
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: SYSTEM, ATTR_OPTION: "Last state"},
        blocking=True,
    )
    assert (CHR_POLICY, bytes([2, 0xE4, 0x0F])) in mock_ble.written   # system → Last state
    assert hass.states.get(SYSTEM).state == "Last state"


async def test_outlet_select_blank_past_payload_ports(
    hass: HomeAssistant, mock_ble
) -> None:
    # Configured for 16 outlets but the policy payload only carries up to 8 (3 bytes).
    await setup_integration(hass, mock_ble, port_count=16, policy=POLICY)
    assert hass.states.get(OUTLET1).state == "Off"
    assert (
        hass.states.get("select.art_ac_strip_f4e5a2_outlet_16_power_on").state
        == STATE_UNKNOWN
    )


async def test_select_unavailable_when_policy_unreadable(
    hass: HomeAssistant, mock_ble
) -> None:
    # Background policy read fails (not bonded) → selects have no value.
    with patch(
        "custom_components.art_ac_strip.device.establish_connection",
        AsyncMock(side_effect=TimeoutError),
    ):
        await setup_integration(hass, mock_ble)
    assert hass.states.get(OUTLET1).state == STATE_UNAVAILABLE
    assert hass.states.get(SYSTEM).state == STATE_UNAVAILABLE
