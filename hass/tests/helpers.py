"""Factories for BLE test data and a mocked connected client."""

from __future__ import annotations

import contextlib
from unittest.mock import AsyncMock, patch

from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError
from habluetooth import BluetoothServiceInfoBleak

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from custom_components.art_ac_strip import const

from pytest_homeassistant_custom_component.common import MockConfigEntry

ADDRESS = "40:4C:CA:F4:E5:A2"
NAME = f"{const.NAME_PREFIX}f4e5a2"


def ble_device(address: str = ADDRESS, name: str = NAME) -> BLEDevice:
    return BLEDevice(address, name, {})


def service_info(
    address: str = ADDRESS,
    name: str = NAME,
    mask: int | None = None,
    bonding: bool = False,
    hmac: bool = False,
    wifi: bool = False,
) -> BluetoothServiceInfoBleak:
    # mfg payload: byte 0 = settings (security mode bits), bytes 1-2 = 16-bit LE status (omitted if no mask)
    settings = (
        (const.ADV_SETTINGS_BONDED if bonding else 0)
        | (const.ADV_SETTINGS_HMAC if hmac else 0)
        | (const.ADV_SETTINGS_WIFI if wifi else 0)
    )
    payload = bytes([settings]) if mask is None else bytes([settings, mask & 0xFF, (mask >> 8) & 0xFF])
    mfr = {const.ADV_COMPANY_ID: payload}
    adv = AdvertisementData(
        local_name=name,
        manufacturer_data=mfr,
        service_data={},
        service_uuids=[],
        tx_power=-50,
        rssi=-60,
        platform_data=(),
    )
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        rssi=-60,
        manufacturer_data=mfr,
        service_data={},
        service_uuids=[],
        source="local",
        device=ble_device(address, name),
        advertisement=adv,
        connectable=True,
        time=0.0,
        tx_power=-50,
    )


class FakeClient:
    """Minimal connected client: records writes, replays status/policy reads."""

    def __init__(self, policy: bytes = bytes(3)) -> None:
        self._policy = bytes(policy)
        self.advert_mask: int | None = None  # state reaches HA via the advert, not a read
        self.status_mask = 0  # what a CHR_PORTS read returns (the pull fallback)
        self.written: list[tuple[str, bytes]] = []
        self.disconnected = False
        self.is_connected = True  # held-connection model checks this on reuse
        self.fail_connect = False  # when True, establish_connection raises (unreachable strip)

    class _Services:
        @staticmethod
        def get_characteristic(uuid: str):
            # Control characteristic always discovered; no auth char (bonding/open strip).
            return object() if uuid == const.CHR_PORTS else None

    @property
    def services(self) -> "FakeClient._Services":
        return FakeClient._Services()

    async def write_gatt_char(self, uuid: str, payload: bytes, response: bool) -> None:
        self.written.append((uuid, bytes(payload)))
        if uuid == const.CHR_POLICY:
            self._policy = bytes(payload)

    async def read_gatt_char(self, uuid: str) -> bytes:
        if uuid == const.CHR_POLICY:
            return self._policy
        if uuid == const.CHR_PORTS:
            return bytes([self.status_mask])
        return b""

    async def start_notify(self, uuid: str, callback) -> None:
        # the strip pushes the current value on subscribe (mirrors the firmware notify_initial)
        if uuid == const.CHR_POLICY:
            callback(None, bytearray(self._policy))
        elif uuid == const.CHR_PORTS:
            callback(None, bytearray([self.status_mask & 0xFF, (self.status_mask >> 8) & 0xFF]))

    async def disconnect(self) -> None:
        self.disconnected = True
        self.is_connected = False


async def setup_integration(
    hass: HomeAssistant,
    mock_ble: FakeClient,
    *,
    port_count: int = 6,
    mask: int | None = None,
    policy: bytes = bytes(3),
) -> MockConfigEntry:
    """Set up the integration against the `mock_ble` fixture's connection."""
    mock_ble._policy = bytes(policy)
    mock_ble.advert_mask = mask
    mock_ble.status_mask = mask or 0  # one strip, one state: what a held link reads matches the advert
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=ADDRESS,
        title=NAME,
        data={CONF_ADDRESS: ADDRESS, const.CONF_PORT_COUNT: port_count},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@contextlib.contextmanager
def patch_ble(client: FakeClient):
    """Keep BLE mocked for a whole test: device handle, advert, connection."""

    async def _establish(*_a, **_k):
        if client.fail_connect:
            raise BleakError("connect refused (test)")
        return client

    with (
        patch(
            "homeassistant.components.bluetooth.async_ble_device_from_address",
            return_value=ble_device(),
        ),
        patch(
            "homeassistant.components.bluetooth.async_last_service_info",
            side_effect=lambda *a, **k: service_info(mask=client.advert_mask),
        ),
        patch(
            "custom_components.art_ac_strip.device.establish_connection",
            AsyncMock(side_effect=_establish),
        ),
    ):
        yield client
