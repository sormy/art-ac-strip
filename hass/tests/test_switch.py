"""Switch platform tests."""

from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant

from custom_components.art_ac_strip.const import CHR_PORTS, OP_PORT_OFF, OP_PORT_ON
from tests.helpers import setup_integration


async def test_switch_state_from_advert(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, mask=0b000101)  # outlets 0 and 2 on
    assert hass.states.get("switch.art_ac_strip_f4e5a2_outlet_1").state == STATE_ON
    assert hass.states.get("switch.art_ac_strip_f4e5a2_outlet_2").state == STATE_OFF
    assert hass.states.get("switch.art_ac_strip_f4e5a2_outlet_3").state == STATE_ON


async def test_switch_unavailable_without_advert(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, mask=None)
    assert hass.states.get("switch.art_ac_strip_f4e5a2_outlet_1").state == STATE_UNAVAILABLE


async def test_turn_on_writes_command(hass: HomeAssistant, mock_ble) -> None:
    # State display is advert-driven (test_switch_state_from_advert); here we only check the write.
    await setup_integration(hass, mock_ble, mask=0)
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: "switch.art_ac_strip_f4e5a2_outlet_3"},
        blocking=True,
    )
    assert (CHR_PORTS, bytes([OP_PORT_ON, 2, 0])) in mock_ble.written


async def test_turn_off_writes_command(hass: HomeAssistant, mock_ble) -> None:
    await setup_integration(hass, mock_ble, mask=0b111111)
    await hass.services.async_call(
        "switch",
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: "switch.art_ac_strip_f4e5a2_outlet_1"},
        blocking=True,
    )
    assert (CHR_PORTS, bytes([OP_PORT_OFF, 0, 0])) in mock_ble.written
