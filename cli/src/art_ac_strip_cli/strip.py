"""What every transport offers: ble_client.StripClient over BLE, wifi_client.WifiStrip over the LAN."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Protocol

from . import protocol as proto


class Strip(Protocol):
    port_count: int
    disconnected: asyncio.Event  # set when the link (BLE) or the event stream (LAN) drops
    link_error: Exception | None  # what ended it, when it wasn't a plain drop

    async def read_serial(self) -> str: ...
    async def read_name(self) -> str | None: ...  # None while unset; NameUnsupported on old firmware
    async def set_name(self, name: str | None) -> None: ...  # None clears
    async def read_status(self) -> int: ...  # bit n = outlet n on
    async def read_policy(self) -> proto.PowerOnPolicy: ...
    async def ensure_controllable(self) -> None: ...  # raises if this link may not control the strip
    async def set_port(self, port: int, on: bool) -> None: ...
    async def toggle(self, port: int) -> None: ...
    async def set_mask(self, mask: int) -> None: ...
    async def all_on(self) -> None: ...
    async def all_off(self) -> None: ...
    async def write_policy(self, policy: proto.PowerOnPolicy) -> None: ...
    async def subscribe_status(self, callback: Callable[[int], None]) -> None: ...
    async def subscribe_policy(self, callback: Callable[[proto.PowerOnPolicy], None]) -> None: ...


async def set_port_policy(strip: Strip, port: int, value: proto.PortPowerOnPolicy) -> None:
    """Read-modify-write one port's power-on policy (the wire carries the whole policy)."""
    proto.check_port(port, strip.port_count)
    policy = await strip.read_policy()
    policy.per_port[port] = value
    await strip.write_policy(policy)


async def set_system_policy(strip: Strip, value: proto.PortPowerOnPolicy) -> None:
    """Read-modify-write the system policy that INHERIT ports follow."""
    policy = await strip.read_policy()
    policy.system = value
    await strip.write_policy(policy)
