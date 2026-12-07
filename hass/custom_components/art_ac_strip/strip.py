"""What entities see of a strip, whatever the transport: BLE (device.StripDevice) or LAN
(wifi_device.WifiStripDevice). Holds the shared state; each transport supplies the writes."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace

from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo

from .const import MAC_OCTETS, NAME_PREFIX, NAME_SUFFIX_OCTETS

_LOGGER = logging.getLogger(__name__)


def device_id_for_address(address: str) -> str | None:
    """The device id a strip shows on the LAN, from its BLE identity address; None for a non-MAC address."""
    octets = address.split(":")
    if len(octets) != MAC_OCTETS:
        return None
    return NAME_PREFIX + "".join(octets[-NAME_SUFFIX_OCTETS:]).lower()


@dataclass(frozen=True, slots=True)
class StripInfo:
    """What a strip reports about itself at setup; `name` is None while unset."""

    port_count: int
    name: str | None


@dataclass(slots=True)
class PowerOnPolicy:
    """Per-port power-on policy + the system policy "Inherit" ports follow (wire values 0..3)."""

    system: int
    per_port: list[int]

    def with_port(self, port: int, policy: int) -> PowerOnPolicy:
        per_port = list(self.per_port)
        per_port[port] = policy
        return PowerOnPolicy(self.system, per_port)


class Strip(ABC):
    transport_errors: tuple[type[Exception], ...] = ()  # how the transport fails a write

    def __init__(self, address: str, name: str) -> None:
        self.address = address  # unique-id stem: the BLE address, or the device id on the LAN
        self.name = name
        self.mask: int | None = None  # bit n = outlet n on; None while unknown
        self.policy: PowerOnPolicy | None = None
        self.port_count: int | None = None
        self._callbacks: list[Callable[[], None]] = []
        self.on_auth_failed: Callable[[], None] | None = None  # the config entry's reauth
        self._policy_lock = asyncio.Lock()  # policy writes are read-modify-write of the whole policy

    @property
    @abstractmethod
    def device_info(self) -> DeviceInfo: ...

    @abstractmethod
    async def _set_port(self, port: int, on: bool) -> None: ...

    @abstractmethod
    async def _load_policy(self) -> None:
        """Read the strip's policy into self.policy."""

    @abstractmethod
    async def _write_policy(self, policy: PowerOnPolicy) -> None: ...

    async def set_port(self, port: int, on: bool) -> None:
        await self._command(self._set_port(port, on))

    async def set_port_policy(self, port: int, policy: int) -> None:
        await self._edit_policy(lambda current: current.with_port(port, policy))

    async def set_system_policy(self, policy: int) -> None:
        await self._edit_policy(lambda current: replace(current, system=policy))

    async def _edit_policy(self, edit: Callable[[PowerOnPolicy], PowerOnPolicy]) -> None:
        async with self._policy_lock:
            await self._command(self._rewrite_policy(edit))

    async def _rewrite_policy(self, edit: Callable[[PowerOnPolicy], PowerOnPolicy]) -> None:
        """Read-modify-write: the wire carries the whole policy. Reads only while it is unknown."""
        if self.policy is None:
            await self._load_policy()
        assert self.policy is not None
        await self._write_policy(edit(self.policy))

    async def _command(self, write: Awaitable[None]) -> None:
        """Run a write for an entity: a failure reaches HA as HomeAssistantError; a key problem starts reauth."""
        try:
            await write
        except ConfigEntryAuthFailed as e:
            if self.on_auth_failed is not None:
                self.on_auth_failed()
            raise HomeAssistantError(str(e)) from e
        except self.transport_errors as e:
            raise HomeAssistantError(f"{self.address}: {str(e) or type(e).__name__}") from e

    @abstractmethod
    async def async_shutdown(self) -> None:
        """Release whatever the transport holds open; on entry unload."""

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
        _LOGGER.debug("%s: status → %s", self.address, "unknown" if mask is None else f"0x{mask:03x}")
        self._notify()

    def _apply_policy(self, policy: PowerOnPolicy | None) -> None:
        self.policy = policy
        if policy is not None:
            _LOGGER.debug("%s: policy → system=%d per_port=%s", self.address, policy.system, policy.per_port)
        self._notify()
