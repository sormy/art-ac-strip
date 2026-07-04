"""Power-on policy selects for art-ac-strip.

One select per outlet (Off/On/Last state/System) plus the system policy that
outlets set to "System" follow. Changes affect the next power-up only.
"""

from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import StripConfigEntry
from .const import PORT_POLICY_OPTIONS, SYSTEM_POLICY_OPTIONS
from .device import StripDevice

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StripConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the power-on policy selects."""
    device = entry.runtime_data
    entities: list[SelectEntity] = [SystemPolicySelect(device)]
    entities += [PortPolicySelect(device, port) for port in range(device.port_count or 0)]
    async_add_entities(entities)


class _PolicySelect(SelectEntity):
    """Shared base: maps policy bytes to/from option labels."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:power"        # power-on policy

    def __init__(self, device: StripDevice, options: dict[str, int]) -> None:
        self._device = device
        self._options = options
        self._labels = {value: label for label, value in options.items()}
        self._attr_options = list(options)
        self._attr_device_info = device.device_info

    def _policy(self) -> int | None:  # overridden per entity
        return None

    @property
    def available(self) -> bool:
        return self._device.policy is not None

    @property
    def current_option(self) -> str | None:
        policy = self._policy()
        return None if policy is None else self._labels.get(policy)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._device.register_callback(self.async_write_ha_state))


class PortPolicySelect(_PolicySelect):
    """Power-on policy for one outlet."""

    def __init__(self, device: StripDevice, port: int) -> None:
        super().__init__(device, PORT_POLICY_OPTIONS)
        self._port = port
        self._attr_unique_id = f"{device.address}-{port}-port-policy"
        self._attr_name = f"Outlet {port + 1} power-on"

    def _policy(self) -> int | None:
        policy = self._device.policy
        if policy is None or self._port >= len(policy.per_port):
            return None
        return policy.per_port[self._port]

    async def async_select_option(self, option: str) -> None:
        _LOGGER.info("%s: set outlet %d power-on → %s", self._device.address, self._port + 1, option)
        await self._device.set_port_policy(self._port, self._options[option])


class SystemPolicySelect(_PolicySelect):
    """Strip-level power-on policy that "System" outlets follow."""

    def __init__(self, device: StripDevice) -> None:
        super().__init__(device, SYSTEM_POLICY_OPTIONS)
        self._attr_unique_id = f"{device.address}-system-policy"
        self._attr_name = "System power-on"

    def _policy(self) -> int | None:
        return None if self._device.policy is None else self._device.policy.system

    async def async_select_option(self, option: str) -> None:
        _LOGGER.info("%s: set system power-on → %s", self._device.address, option)
        await self._device.set_system_policy(self._options[option])
