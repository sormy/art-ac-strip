"""The art-ac-strip integration."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .const import (
    CONF_KEY,
    CONF_PORT_COUNT,
    DEFAULTS_POLL_INTERVAL,
    DEFAULTS_RETRY_INTERVAL,
    PORTS_COUNT,
    STATUS_ADVERT_GRACE,
)
from .device import StripDevice
from .pairing_agent import remove_bond

PLATFORMS = [Platform.SWITCH, Platform.SELECT]

_LOGGER = logging.getLogger(__name__)

type StripConfigEntry = ConfigEntry[StripDevice]


async def async_setup_entry(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    """Set up art-ac-strip from a config entry."""
    address: str = entry.data[CONF_ADDRESS]
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if not ble_device:
        raise ConfigEntryNotReady(f"Could not find art-ac-strip with address {address}")

    key_hex: str = entry.data.get(CONF_KEY) or ""
    device = StripDevice(ble_device, entry.title, bytes.fromhex(key_hex) if key_hex else None)
    device.port_count = entry.data.get(CONF_PORT_COUNT, PORTS_COUNT)
    entry.runtime_data = device

    @callback
    def _async_update_ble(
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        device.update_advertisement(service_info.device, service_info.manufacturer_data)

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _async_update_ble,
            BluetoothCallbackMatcher({ADDRESS: address}),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )
    # Seed state from the scanner's cached advert, if any.
    if service_info := bluetooth.async_last_service_info(hass, address, connectable=True):
        device.update_advertisement(service_info.device, service_info.manufacturer_data)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Selects need a connection that may not exist yet; switches fall back to a pull if the build
    # doesn't advertise the status byte. Both run in the background so neither blocks setup.
    entry.async_create_background_task(
        hass, _poll_defaults(device), "art_ac_strip_defaults"
    )
    entry.async_create_background_task(
        hass, _poll_status(device), "art_ac_strip_status"
    )
    return True


async def _poll_defaults(device: StripDevice) -> None:
    """Keep the power-on selects populated, self-healing on failure.

    `async_load_defaults` SUBSCRIBES (no read) — the strip pushes the current value on subscribe and
    every change after, so this never reads an encrypted char on an unbonded link (which would wedge
    it). Retry fast until the first push lands (selects light up), then relax — the subscription keeps
    them fresh; the poll just re-establishes it after an idle disconnect.
    """
    was_loaded = False
    failing = False   # warn once per outage streak, not every tick
    while True:
        try:
            await device.async_load_defaults()
            failing = False
        except Exception as e:  # noqa: BLE001 — best-effort; heal the link, retry next tick
            if not failing:
                _LOGGER.warning("%s: power-on defaults load failing: %r", device.address, e)
                failing = True
            await device.async_reset_connection()
        loaded = device.defaults is not None
        if loaded and not was_loaded:
            _LOGGER.info("%s: power-on defaults loaded", device.address)   # selects populate
        was_loaded = loaded
        await asyncio.sleep(DEFAULTS_POLL_INTERVAL if loaded else DEFAULTS_RETRY_INTERVAL)


async def _poll_status(device: StripDevice) -> None:
    """Keep switch state fresh when adverts stop arriving, self-healing on failure.

    Switches normally take state from passive adverts (instant, no connection). If none arrives for
    STATUS_ADVERT_GRACE, `async_load_status` SUBSCRIBES to CHR_PORTS (no read, never wedges the link)
    and keep retrying — healing the link each time — relentlessly until the first push lands or adverts
    resume. A fresh advert (advert_count moved) clears the need, so a recovered scanner ends the
    polling on its own.
    """
    seen = device.advert_count
    failing = False   # warn once per outage streak, not every tick
    while True:
        await asyncio.sleep(STATUS_ADVERT_GRACE)
        if device.advert_count != seen:
            seen = device.advert_count          # adverts are flowing → state is current, no pull
            failing = False
            continue
        try:
            await device.async_load_status()
            failing = False
        except Exception as e:  # noqa: BLE001 — best-effort; heal the link, retry next tick
            if not failing:
                _LOGGER.warning("%s: status poll failing (no advert): %r", device.address, e)
                failing = True
            await device.async_reset_connection()
        seen = device.advert_count


async def async_unload_entry(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()   # drop the held BLE connection
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: StripConfigEntry) -> None:
    """On device removal, clear the host's BlueZ bond so removal leaves nothing stale behind."""
    await remove_bond(entry.data[CONF_ADDRESS])   # best-effort; a no-op off BlueZ
