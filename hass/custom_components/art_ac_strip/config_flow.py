"""Config flow for art-ac-strip — Bluetooth discovery by name."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import CONF_PORT_COUNT, DOMAIN, NAME_PREFIX, PORTS_COUNT, PORTS_MAX


class ArtAcStripConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle discovery and outlet count of an art-ac-strip."""

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle a strip discovered over Bluetooth."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name}
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick a strip (or confirm the discovered one) and its outlet count."""
        if user_input is not None:
            info = self._discovery or self._discovered[user_input[CONF_ADDRESS]]
            await self.async_set_unique_id(info.address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=info.name,
                data={
                    CONF_ADDRESS: info.address,
                    CONF_PORT_COUNT: user_input[CONF_PORT_COUNT],
                },
            )

        port_count = vol.Required(CONF_PORT_COUNT, default=PORTS_COUNT)
        port_count_field = vol.All(int, vol.Range(min=1, max=PORTS_MAX))

        if self._discovery:
            schema = vol.Schema({port_count: port_count_field})
            return self.async_show_form(step_id="user", data_schema=schema)

        current = self._async_current_ids()
        for info in async_discovered_service_info(self.hass):
            if info.address not in current and info.name.startswith(NAME_PREFIX):
                self._discovered[info.address] = info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

        schema = vol.Schema(
            {
                vol.Required(CONF_ADDRESS): vol.In(
                    {a: i.name for a, i in self._discovered.items()}
                ),
                port_count: port_count_field,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)
