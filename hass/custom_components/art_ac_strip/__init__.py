"""The art-ac-strip integration."""

from __future__ import annotations

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_PORT_COUNT, PORTS_COUNT
from .device import StripDevice

PLATFORMS = [Platform.SWITCH, Platform.SELECT]

type StripConfigEntry = ConfigEntry[StripDevice]


async def async_setup_entry(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    """Set up art-ac-strip from a config entry."""
    address: str = entry.data[CONF_ADDRESS]
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if not ble_device:
        raise ConfigEntryNotReady(f"Could not find art-ac-strip with address {address}")

    device = StripDevice(ble_device, entry.title)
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
    # Populate the power-on policy selects in the background — it needs a bonded
    # connection that may not exist yet, so it must never block setup.
    entry.async_create_background_task(
        hass, _async_load_defaults(device), "art_ac_strip_defaults"
    )
    return True


async def _async_load_defaults(device: StripDevice) -> None:
    try:
        await device.async_read_defaults()
    except Exception:  # noqa: BLE001 — best-effort; not bonded/reachable yet is fine
        pass


async def async_unload_entry(hass: HomeAssistant, entry: StripConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
