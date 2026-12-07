"""The art-ac-strip integration."""

from __future__ import annotations

import asyncio
import logging

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_HOST, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    CONF_DEVICE_ID,
    CONF_KEY,
    CONF_PORT_COUNT,
    POLICY_POLL_INTERVAL,
    POLICY_RETRY_INTERVAL,
    STATUS_ADVERT_GRACE,
)
from .device import StripDevice
from .pairing_agent import remove_bond
from .strip import Strip
from .wifi_device import WifiStripDevice

PLATFORMS = [Platform.SWITCH, Platform.SELECT]

_LOGGER = logging.getLogger(__name__)

type StripConfigEntry = ConfigEntry[Strip]


async def async_setup_entry(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    """Set up art-ac-strip from a config entry: over the LAN if it has a host, else over BLE."""
    if CONF_HOST in entry.data:
        return await _setup_wifi(hass, entry)
    return await _setup_ble(hass, entry)


async def _setup_wifi(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    host: str = entry.data[CONF_HOST]
    _LOGGER.info("%s: setting up '%s' at %s", entry.data[CONF_DEVICE_ID], entry.title, host)
    key_hex: str = entry.data.get(CONF_KEY) or ""
    device = WifiStripDevice(
        async_get_clientsession(hass),
        host,
        entry.data[CONF_DEVICE_ID],
        entry.title,
        entry.data[CONF_PORT_COUNT],
        bytes.fromhex(key_hex) if key_hex else None,
    )
    device.on_auth_failed = lambda: entry.async_start_reauth(hass)
    entry.runtime_data = device
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(hass, device.async_follow_events(), "art_ac_strip_events")
    return True


async def _setup_ble(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    address: str = entry.data[CONF_ADDRESS]
    _LOGGER.info(
        "%s: setting up '%s' (port_count=%d, key=%s)",
        address,
        entry.title,
        entry.data[CONF_PORT_COUNT],
        "yes" if entry.data.get(CONF_KEY) else "no",
    )
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if not ble_device:
        raise ConfigEntryNotReady(f"Could not find art-ac-strip with address {address}")

    key_hex: str = entry.data.get(CONF_KEY) or ""
    device = StripDevice(ble_device, entry.title, bytes.fromhex(key_hex) if key_hex else None)
    device.port_count = entry.data[CONF_PORT_COUNT]  # discovered once at config-flow, persisted in the entry
    device.on_auth_failed = lambda: entry.async_start_reauth(hass)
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
    entry.async_create_background_task(hass, _poll_policy(device), "art_ac_strip_policy")
    entry.async_create_background_task(hass, _poll_status(device), "art_ac_strip_status")
    _LOGGER.info("%s: setup complete", address)
    return True


async def _poll_policy(device: StripDevice) -> None:
    """Keep the power-on selects fresh — the idle-gap fallback beneath the free train.

    `async_load_policy` READS the current value (reliable on a bonded/open link) and subscribes for
    changes while the link is held. Any command connection already refreshes policy on the way (the
    free train), so this only bridges long idle stretches: it re-reads on its cadence when nothing
    else has touched the strip (the held-link subscription dies at the 30 s idle disconnect). Retry
    fast until the first read lands (selects light up), then relax.
    """
    was_loaded = False
    failing = False  # warn once per outage streak, not every tick
    while True:
        try:
            await device.async_load_policy()
            failing = False
        except Exception as e:  # noqa: BLE001 — best-effort; heal the link, retry next tick
            if not failing:
                _LOGGER.warning("%s: power-on policy load failing: %r", device.address, e)
                failing = True
            await device.async_reset_connection()
        loaded = device.policy is not None
        if loaded and not was_loaded:
            _LOGGER.info("%s: power-on policy loaded", device.address)  # selects populate
        was_loaded = loaded
        await asyncio.sleep(POLICY_POLL_INTERVAL if loaded else POLICY_RETRY_INTERVAL)


async def _poll_status(device: StripDevice) -> None:
    """Hold a CHR_PORTS notify subscription only for strips that don't advertise status.

    When the strip advertises its status (`CONFIG_APP_ADV_STATUS_BYTE=y`, the default), every change
    rides a *changed* advert while no link is held; HA delivers it instantly and de-dups the unchanged
    rebroadcasts — so "no advert callback lately" means "state unchanged", not "adverts gone", and
    holding a connection for status would needlessly pin the link. We fall back to a held subscription only when the strip's
    adverts carry no status (`=n`, `advert_has_status is False`), healing the link on failure. A command
    connection pulls + subscribes status on any build (the free train): BlueZ reports no adverts from a
    peer it's connected to. This is the idle-time fallback that
    re-opens the subscription for `=n` builds when nothing else has.
    """
    failing = False  # warn once per outage streak, not every tick
    while True:
        await asyncio.sleep(STATUS_ADVERT_GRACE)
        if device.advert_has_status is not False:
            continue  # True: adverts carry status. None: no advert yet — wait for one, don't pin a link.
        _LOGGER.debug("%s: adverts carry no status → subscribing over connection", device.address)
        try:
            await device.async_load_status()
            failing = False
        except Exception as e:  # noqa: BLE001 — best-effort; heal the link, retry next tick
            if not failing:
                _LOGGER.warning("%s: status subscribe failing: %r", device.address, e)
                failing = True
            await device.async_reset_connection()


async def async_unload_entry(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    """Unload a config entry."""
    _LOGGER.info("%s: unloading", entry.unique_id)
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: StripConfigEntry) -> None:
    """On device removal, clear the host's BlueZ bond so removal leaves nothing stale behind."""
    if CONF_ADDRESS not in entry.data:
        return  # a LAN entry holds no bond
    _LOGGER.info("%s: removed — clearing host bond", entry.data[CONF_ADDRESS])
    await remove_bond(entry.data[CONF_ADDRESS])  # best-effort; a no-op off BlueZ
