"""Connection + wire-format layer for one strip.

State comes from the advertised status byte (no held connection). Writes open a
short-lived connection via bleak-retry-connector, routed through HA's adapters.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .const import (
    ADV_COMPANY_ID,
    CHR_DEFAULTS,
    CHR_PORTS,
    OP_ALL_OFF,
    OP_ALL_ON,
    OP_SET_PORT,
    OP_TOGGLE,
    PORTS_COUNT,
    PORTS_MASK_ALL,
)

_LOGGER = logging.getLogger(__name__)

# Upper bound on a full connect + GATT exchange; releases the lock if a read stalls.
OP_TIMEOUT = 20


@dataclass(slots=True)
class Defaults:
    """The `defaults` characteristic: per-port power-on policy + system policy."""

    system: int
    per_port: list[int]


class StripDevice:
    """One art-ac-strip: passive status + short-lived write connections."""

    def __init__(self, ble_device: BLEDevice, name: str) -> None:
        self._ble_device = ble_device
        self.name = name
        self.address = ble_device.address
        self.mask: int | None = None
        self.defaults: Defaults | None = None
        self.port_count = PORTS_COUNT
        self._lock = asyncio.Lock()
        self._callbacks: list[Callable[[], None]] = []

    def is_on(self, port: int) -> bool | None:
        if self.mask is None:
            return None
        return bool(self.mask & (1 << port))

    def register_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        self._callbacks.append(callback)

        def unregister() -> None:
            self._callbacks.remove(callback)

        return unregister

    def _notify(self) -> None:
        for callback in self._callbacks:
            callback()

    def _set_mask(self, mask: int | None) -> None:
        if mask == self.mask:
            return
        self.mask = mask
        self._notify()

    def _set_defaults(self, data: bytes) -> None:
        self.port_count = max(1, len(data) - 1)
        self.defaults = Defaults(system=data[0], per_port=list(data[1:]))
        self._notify()

    def update_advertisement(
        self, ble_device: BLEDevice, manufacturer_data: dict[int, bytes]
    ) -> None:
        """Refresh the BLE device handle and the status byte from an advert."""
        self._ble_device = ble_device
        if data := manufacturer_data.get(ADV_COMPANY_ID):
            self._set_mask(data[0] & PORTS_MASK_ALL)

    @contextlib.asynccontextmanager
    async def _connect(self) -> AsyncIterator[BleakClientWithServiceCache]:
        # Mode-agnostic: an `open` strip needs no bond, a `bonding_required` one
        # needs a bond to already exist (HA can't initiate pairing — see README).
        # Either way we just connect and run GATT; the OS supplies the bond when the
        # device demands encryption. The whole exchange is bounded so a stalled read
        # (e.g. a bonded link with no bond) can't wedge the lock for every operation.
        async with self._lock, asyncio.timeout(OP_TIMEOUT):
            _LOGGER.debug("%s: connecting", self.address)
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._ble_device,
                self.name,
                # Rediscover services each time: a cache from before bonding points
                # at stale BlueZ object paths, so encrypted reads stall / 404.
                use_services_cache=False,
            )
            _LOGGER.debug("%s: connected", self.address)
            try:
                yield client
            finally:
                await client.disconnect()
                _LOGGER.debug("%s: disconnected", self.address)

    async def async_read_defaults(self) -> None:
        """Read `defaults` — sets the port count and power-on policies."""
        async with self._connect() as client:
            self._set_defaults(await client.read_gatt_char(CHR_DEFAULTS))

    async def _write_defaults(self, system: int, per_port: list[int]) -> None:
        payload = bytes([system, *per_port])
        async with self._connect() as client:
            await client.write_gatt_char(CHR_DEFAULTS, payload, response=True)
            self._set_defaults(await client.read_gatt_char(CHR_DEFAULTS))

    async def set_port_default(self, port: int, policy: int) -> None:
        if self.defaults is None:
            await self.async_read_defaults()
        assert self.defaults is not None
        per_port = list(self.defaults.per_port)
        per_port[port] = policy
        await self._write_defaults(self.defaults.system, per_port)

    async def set_system_default(self, policy: int) -> None:
        if self.defaults is None:
            await self.async_read_defaults()
        assert self.defaults is not None
        await self._write_defaults(policy, self.defaults.per_port)

    async def _write(self, payload: bytes) -> None:
        _LOGGER.debug("%s: writing ports %s", self.address, payload.hex())
        async with self._connect() as client:
            await client.write_gatt_char(CHR_PORTS, payload, response=True)
            status = await client.read_gatt_char(CHR_PORTS)
        _LOGGER.debug("%s: ports now %02x", self.address, status[0])
        self._set_mask(status[0] & PORTS_MASK_ALL)

    async def set_port(self, port: int, on: bool) -> None:
        await self._write(bytes([OP_SET_PORT, port, 1 if on else 0]))

    async def toggle(self, port: int) -> None:
        await self._write(bytes([OP_TOGGLE, port, 0]))

    async def all_on(self) -> None:
        await self._write(bytes([OP_ALL_ON, 0, 0]))

    async def all_off(self) -> None:
        await self._write(bytes([OP_ALL_OFF, 0, 0]))
