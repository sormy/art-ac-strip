"""Outlet switches for art-ac-strip."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import StripConfigEntry
from .device import StripDevice


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StripConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the outlet switches."""
    device = entry.runtime_data
    async_add_entities(OutletSwitch(device, port) for port in range(device.port_count))


class OutletSwitch(SwitchEntity):
    """One relay-switched outlet."""

    _attr_has_entity_name = True

    def __init__(self, device: StripDevice, port: int) -> None:
        self._device = device
        self._port = port
        self._attr_unique_id = f"{device.address}-{port}"
        self._attr_name = f"Outlet {port + 1}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, device.address)},
            name=device.name,
            manufacturer="art-ac-strip",
        )

    @property
    def is_on(self) -> bool | None:
        return self._device.is_on(self._port)

    @property
    def available(self) -> bool:
        return self._device.mask is not None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._device.set_port(self._port, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._device.set_port(self._port, False)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._device.register_callback(self.async_write_ha_state))
