"""Bleak wrapper for the AC strip — UUIDs in, decoded values out.

Thin IO layer: all wire-format logic lives in `protocol`. Tested with bleak's
client/scanner faked (see tests/test_ble_client.py).
"""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path

from bleak import BleakClient, BleakScanner

from . import protocol as proto


@dataclass(frozen=True, slots=True)
class Found:
    name: str
    address: str
    status_mask: int | None   # from the advert; None when not advertised


async def scan(timeout: float = 5.0) -> list[Found]:
    """Discover `art-ac-strip-*` peers and their advertised status byte."""
    results = await BleakScanner.discover(timeout=timeout, return_adv=True)
    found: list[Found] = []
    for device, adv in results.values():
        name = adv.local_name or device.name or ""
        if not name.startswith(proto.ADV_NAME_PREFIX):
            continue
        found.append(Found(name, device.address, proto.decode_adv_status(adv.manufacturer_data)))
    return sorted(found, key=lambda f: f.address)


class StripClient:
    """Per-connection façade around a connected BleakClient."""

    def __init__(self, client: BleakClient, disconnected: asyncio.Event) -> None:
        self._c = client
        self.disconnected = disconnected   # set when the peripheral drops the link

    @property
    def address(self) -> str:
        return self._c.address

    async def read_serial(self) -> str:
        raw = await self._c.read_gatt_char(proto.CHR_DIS_SERIAL)
        return bytes(raw).decode("utf-8", errors="replace")

    async def read_version(self) -> str:
        raw = await self._c.read_gatt_char(proto.CHR_FW_REVISION)
        return bytes(raw).decode("utf-8", errors="replace")

    async def update_firmware(
        self, path: str, progress: Callable[[int, int], None] | None = None
    ) -> bool:
        """Stream a firmware .bin over BLE: BEGIN → chunks → END (validate+stage) → REBOOT.

        Raises on any transfer or validation failure. The device only sets its boot partition
        inside END, after validating the whole image, so a raised error means nothing was staged
        or booted — the running firmware is untouched and the transfer can be retried safely.
        Returns True if the device dropped the link in response to REBOOT (i.e. it restarted).
        """
        image = Path(path).read_bytes()
        total = len(image)
        await self._c.write_gatt_char(proto.CHR_OTA_CTRL, proto.encode_ota_begin(total), response=True)
        chunk = max(20, (self._c.mtu_size or 23) - 3)
        sent = 0
        for off in range(0, total, chunk):
            piece = image[off:off + chunk]
            await self._c.write_gatt_char(proto.CHR_OTA_DATA, piece, response=True)
            sent += len(piece)
            if progress:
                progress(sent, total)
        # END validates the full image and stages it; an ATT error here raises before REBOOT, so a
        # corrupt/short image is never booted.
        await self._c.write_gatt_char(proto.CHR_OTA_CTRL, proto.encode_ota_end(), response=True)
        # Reboot via a *confirmed* write: a write-without-response gets silently dropped in the
        # post-transfer congestion, leaving the device on the old image. The device resets before it can
        # ACK, so this raises on the disconnect — expected.
        with contextlib.suppress(Exception):
            await self._c.write_gatt_char(proto.CHR_OTA_CTRL, proto.encode_ota_reboot(), response=True)
        # Confirm the link actually dropped — proof it rebooted rather than just staging the image.
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.disconnected.wait(), timeout=10.0)
        return self.disconnected.is_set()

    async def read_status(self) -> int:
        return proto.decode_status(bytes(await self._c.read_gatt_char(proto.CHR_PORTS)))

    async def read_defaults(self) -> proto.Defaults:
        return proto.decode_defaults(bytes(await self._c.read_gatt_char(proto.CHR_DEFAULTS)))

    async def _write_ports(self, payload: bytes) -> None:
        await self._c.write_gatt_char(proto.CHR_PORTS, payload, response=True)

    async def set_port(self, port: int, on: bool) -> None:
        await self._write_ports(proto.encode_set_port(port, on))

    async def toggle(self, port: int) -> None:
        await self._write_ports(proto.encode_toggle(port))

    async def set_mask(self, mask: int) -> None:
        await self._write_ports(proto.encode_set_mask(mask))

    async def all_on(self) -> None:
        await self._write_ports(proto.encode_all_on())

    async def all_off(self) -> None:
        await self._write_ports(proto.encode_all_off())

    async def write_defaults(self, defaults: proto.Defaults) -> None:
        await self._c.write_gatt_char(proto.CHR_DEFAULTS, proto.encode_defaults(defaults), response=True)

    async def set_default(self, port: int, value: proto.PortDefault) -> None:
        """Read-modify-write one port's policy (the characteristic is the whole array)."""
        proto._check_port(port)
        defaults = await self.read_defaults()
        defaults.per_port[port] = value
        await self.write_defaults(defaults)

    async def set_system_default(self, value: proto.PortDefault) -> None:
        """Read-modify-write the system-default policy that SYSTEM ports inherit."""
        defaults = await self.read_defaults()
        defaults.system = value
        await self.write_defaults(defaults)

    async def subscribe_status(self, callback: Callable[[int], None]) -> None:
        """Invoke callback(mask) on every ports-state change notification."""
        def on_notify(_sender, data: bytearray) -> None:
            try:
                callback(proto.decode_status(bytes(data)))
            except proto.ProtocolError:
                pass
        await self._c.start_notify(proto.CHR_PORTS, on_notify)


@contextlib.asynccontextmanager
async def connect(address: str) -> AsyncIterator[StripClient]:
    loop = asyncio.get_running_loop()
    disconnected = asyncio.Event()
    client = BleakClient(address, disconnected_callback=lambda _c: loop.call_soon_threadsafe(disconnected.set))
    await client.connect()
    try:
        yield StripClient(client, disconnected)
    finally:
        with contextlib.suppress(Exception):
            await client.disconnect()
