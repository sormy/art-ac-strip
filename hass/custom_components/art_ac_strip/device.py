"""Connection + wire-format layer for one strip.

Holds a single BLE connection and reuses it across commands (the pattern HA's
reference BLE integrations use — yalexs-ble, pySwitchbot, led-ble): connecting is
the expensive, flaky step, so it's amortised, dropped only after an idle timeout.
Operations retry on transient drops; passive adverts still drive state.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo

from .const import (
    ADV_COMPANY_ID,
    AUTH_TAG_LEN,
    BOND_TIMEOUT,
    CHR_COUNTER,
    CHR_DEFAULTS,
    CHR_ENROLL,
    CHR_PORTS,
    CONNECT_TIMEOUT,
    COUNTER_LEN,
    DISCONNECT_DELAY,
    MAX_ATTEMPTS,
    OP_ALL_OFF,
    OP_ALL_ON,
    OP_SET_PORT,
    OP_TIMEOUT,
    OP_TOGGLE,
    PORTS_COUNT,
    PORTS_MASK_ALL,
    READ_TIMEOUT,
)
from .pairing_agent import just_works_agent

_LOGGER = logging.getLogger(__name__)

def advert_requires_bonding(manufacturer_data: dict[int, bytes]) -> bool:
    """Manufacturer-data byte 0 is the security-mode flag: 1 = bonding-required firmware."""
    data = manufacturer_data.get(ADV_COMPANY_ID)
    return bool(data and data[0])


def sign_command(secret: bytes, counter: int, command: bytes) -> bytes:
    """Wrap a control command in its open+hmac envelope: command ‖ counter ‖ tag."""
    body = command + counter.to_bytes(COUNTER_LEN, "little")
    return body + hmac.new(secret, body, hashlib.sha256).digest()[:AUTH_TAG_LEN]


@dataclass(slots=True)
class Defaults:
    """The `defaults` characteristic: per-port power-on policy + system policy."""

    system: int
    per_port: list[int]


class StripDevice:
    """One art-ac-strip: passive status + a reused, retrying write connection."""

    def __init__(
        self, ble_device: BLEDevice, name: str, secret: bytes | None = None
    ) -> None:
        self._ble_device = ble_device
        self.name = name
        self.address = ble_device.address
        self._secret = secret   # open+hmac signing key; None for bonding/open strips
        self.mask: int | None = None
        self.defaults: Defaults | None = None
        self.advert_count = 0   # status-bearing adverts seen; a poll watches this for freshness
        self.port_count = PORTS_COUNT
        self._callbacks: list[Callable[[], None]] = []
        self._operation_lock = asyncio.Lock()   # serialises whole operations
        self._connect_lock = asyncio.Lock()     # serialises connection setup
        self._client: BleakClientWithServiceCache | None = None
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._is_hmac = False   # strip exposes the counter characteristic (open+hmac)
        self._signing = False   # _is_hmac AND we hold the key → sign control writes
        self._counter = 0       # next counter to sign with; read from the strip per connection
        self._defaults_subscribed = False     # CHR_DEFAULTS notify active on the held connection
        self._defaults_event = asyncio.Event()  # set when a defaults notify (initial or change) lands
        self._status_subscribed = False       # CHR_PORTS notify active (advert-off fallback)
        self._status_event = asyncio.Event()  # set when a status notify (initial or change) lands

    @property
    def device_info(self) -> DeviceInfo:
        """Shared HA device identity for every entity on this strip."""
        return DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, self.address)},
            name=self.name,
            manufacturer="art-ac-strip",
        )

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
        """Refresh the BLE handle and state from an advert: byte 0 = security mode, byte 1 = status."""
        self._ble_device = ble_device
        if (data := manufacturer_data.get(ADV_COMPANY_ID)) and len(data) > 1:
            self.advert_count += 1   # marks status freshness even when the value is unchanged
            self._set_mask(data[1] & PORTS_MASK_ALL)

    # ---- connection management ------------------------------------------------

    async def _ensure_connected(self) -> BleakClientWithServiceCache:
        """Return a live connection, establishing one if needed. Reused across operations."""
        if self._client is not None and self._client.is_connected:
            return self._client
        async with self._connect_lock:
            if self._client is not None and self._client.is_connected:
                return self._client
            _LOGGER.debug("%s: connecting", self.address)
            client = await establish_connection(
                BleakClientWithServiceCache,
                self._ble_device,
                self.name,
                disconnected_callback=self._on_disconnected,
                use_services_cache=False,   # always discover fresh: a stale handle hangs reads ~20s
            )
            # Fail fast on a half-discovered link: the control characteristic exists in every mode,
            # so its absence means discovery didn't finish — never proceed and misread it as "open".
            if client.services.get_characteristic(CHR_PORTS) is None:
                await client.disconnect()
                raise BleakError("incomplete GATT discovery — strip service not found")
            self._is_hmac = client.services.get_characteristic(CHR_COUNTER) is not None
            self._signing = self._is_hmac and self._secret is not None
            if self._signing:
                raw = await client.read_gatt_char(CHR_COUNTER)
                self._counter = int.from_bytes(bytes(raw), "little") + 1
            self._client = client
            mode = "open+hmac signing" if self._signing else "open+hmac (no key)" if self._is_hmac else "open/bonded"
            _LOGGER.debug("%s: connected [%s]", self.address, mode)
            return client

    def _on_disconnected(self, _client: BleakClientWithServiceCache) -> None:
        _LOGGER.debug("%s: disconnected", self.address)
        self._client = None
        self._signing = False
        self._defaults_subscribed = self._status_subscribed = False   # subscriptions die with the link

    def _reset_disconnect_timer(self) -> None:
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
        self._disconnect_timer = asyncio.get_running_loop().call_later(
            DISCONNECT_DELAY, self._disconnect_timeout
        )

    def _disconnect_timeout(self) -> None:
        self._disconnect_timer = None
        asyncio.ensure_future(self._async_disconnect())   # noqa: RUF006 — fire-and-forget cleanup

    async def _async_disconnect(self) -> None:
        async with self._connect_lock:
            if self._disconnect_timer is not None:
                self._disconnect_timer.cancel()
                self._disconnect_timer = None
            client, self._client, self._signing = self._client, None, False
            self._defaults_subscribed = self._status_subscribed = False   # subscriptions die with the link
        if client is not None:
            with contextlib.suppress(Exception):
                await client.disconnect()

    async def async_shutdown(self) -> None:
        """Drop the held connection — call on entry unload."""
        await self._async_disconnect()

    async def async_reset_connection(self) -> None:
        """Heal a wedged link: drop it so the next operation reconnects fresh."""
        await self._async_disconnect()

    async def _execute(
        self,
        action: Callable[[BleakClientWithServiceCache], Awaitable[None]],
        *,
        op_timeout: float = OP_TIMEOUT,
    ) -> None:
        """Run one operation on the held connection, retrying transient drops on a fresh link."""
        async with self._operation_lock:
            last: BleakError | None = None
            for attempt in range(MAX_ATTEMPTS):
                try:
                    async with asyncio.timeout(CONNECT_TIMEOUT):   # the slow, flaky step
                        client = await self._ensure_connected()
                    async with asyncio.timeout(op_timeout):        # live-link op is quick; a stall = wedged
                        await action(client)
                    self._reset_disconnect_timer()
                    return
                except ConfigEntryAuthFailed:
                    raise                                 # a missing key won't fix itself by retrying
                except asyncio.CancelledError:
                    await self._async_disconnect()        # interrupted mid-op → drop the link so BlueZ
                    raise                                 # can't leave the read "in progress" (InProgress)
                except TimeoutError:
                    last = BleakError("timed out")
                    _LOGGER.debug("%s: op timed out (%d/%d)", self.address, attempt + 1, MAX_ATTEMPTS)
                    await self._async_disconnect()        # clear BlueZ's pending read; next attempt reconnects
                except BleakError as e:
                    last = e
                    _LOGGER.debug("%s: op failed (%d/%d): %r", self.address, attempt + 1, MAX_ATTEMPTS, e)
                    await self._async_disconnect()
            assert last is not None
            raise last

    def _signed(self, command: bytes) -> bytes:
        """Wrap a control command for open+hmac, or pass it through. Raises if a key is needed."""
        if self._is_hmac and self._secret is None:
            raise ConfigEntryAuthFailed(
                "art-ac-strip needs an HMAC key — reconfigure the integration and enter it"
            )
        if not self._signing:
            return command
        assert self._secret is not None   # _signing implies a key (set in _ensure_connected)
        payload = sign_command(self._secret, self._counter, command)
        self._counter += 1
        return payload

    # ---- operations -----------------------------------------------------------

    async def async_detect_mode(self) -> str:
        """'hmac' if the counter characteristic is present, else 'open'.

        Bonding is detected from the advert's mode byte, not here — so this only ever runs against an
        open/open+hmac strip, and never reads or writes (just discovery), so it can't touch an
        encrypted characteristic on an unbonded link.
        """
        async with self._operation_lock:
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):   # never hang the config flow on connect
                    client = await self._ensure_connected()
                return "hmac" if client.services.get_characteristic(CHR_COUNTER) is not None else "open"
            finally:
                await self._async_disconnect()   # probe only — never hold the link into runtime

    async def async_bond(self) -> None:
        """Bond with a `bonding_required` strip, HA-natively.

        HA's stack registers no BlueZ pairing agent, so we bring our own: register a Just-Works
        agent on the system bus, connect, then pair (which also trusts the device). Needs the
        strip's button window open. Local BlueZ only — bonds don't roam ESPHome proxies.
        """
        async with self._operation_lock:
            try:
                async with asyncio.timeout(BOND_TIMEOUT):   # never hang the config flow on a stalled pair
                    client = await self._ensure_connected()
                    if sys.platform == "linux":
                        async with just_works_agent():   # BlueZ needs an agent to authorise Just Works
                            await client.pair()
                    else:
                        await client.pair()              # CoreBluetooth/WinRT pair natively, no agent
            finally:
                await self._async_disconnect()

    async def async_enroll(self, secret: bytes) -> None:
        """Hand the strip a secret to remember — only sticks while its button window is open.

        The confirmed write is its own proof: an ACK means the strip stored the secret (and the
        firmware closes the window). Raises on failure so the caller never commits a key it didn't take.
        """
        await self._execute(lambda c: c.write_gatt_char(CHR_ENROLL, secret, response=True))

    def _on_defaults_notify(self, _sender: object, data: bytearray) -> None:
        """CHR_DEFAULTS notify (initial value on subscribe, or a later change)."""
        self._set_defaults(bytes(data))
        self._defaults_event.set()

    async def async_load_defaults(self) -> None:
        """Get power-on policies via NOTIFY, never a read.

        A read of the encrypted `defaults` char on an unbonded link wedges it (bluez#21); the strip
        notifies instead — the current value arrives the moment we subscribe, then on every change.
        Subscribe once per connection and wait for that first push.
        """
        async def action(client: BleakClientWithServiceCache) -> None:
            if self._defaults_subscribed:
                return
            self._defaults_event.clear()
            await client.start_notify(CHR_DEFAULTS, self._on_defaults_notify)
            self._defaults_subscribed = True
            await self._defaults_event.wait()   # the initial push; bounded by _execute's op_timeout

        await self._execute(action, op_timeout=READ_TIMEOUT)

    def _on_status_notify(self, _sender: object, data: bytearray) -> None:
        """CHR_PORTS notify (initial value on subscribe, or a later state change)."""
        self._set_mask(data[0] & PORTS_MASK_ALL)
        self._status_event.set()

    async def async_load_status(self) -> None:
        """Get port state via NOTIFY — the fallback when a build doesn't advertise the status byte.

        Same as the defaults path: a read of `CHR_PORTS` on a bonded link wedges it (bluez#21), so we
        subscribe and the strip pushes the current value plus every change. Lets a full-private build
        (bonding + advert off) still drive switches.
        """
        async def action(client: BleakClientWithServiceCache) -> None:
            if self._status_subscribed:
                return
            self._status_event.clear()
            await client.start_notify(CHR_PORTS, self._on_status_notify)
            self._status_subscribed = True
            await self._status_event.wait()   # the initial push; bounded by _execute's op_timeout

        await self._execute(action, op_timeout=READ_TIMEOUT)

    async def _write_defaults(self, system: int, per_port: list[int]) -> None:
        """Write power-on policies; apply the known result locally (the defaults notify reconciles)."""
        payload = bytes([system, *per_port])
        await self._execute(
            lambda c: c.write_gatt_char(CHR_DEFAULTS, self._signed(payload), response=True)
        )
        self._set_defaults(payload)

    async def set_port_default(self, port: int, policy: int) -> None:
        if self.defaults is None:
            await self.async_load_defaults()
        assert self.defaults is not None
        per_port = list(self.defaults.per_port)
        per_port[port] = policy
        await self._write_defaults(self.defaults.system, per_port)

    async def set_system_default(self, policy: int) -> None:
        if self.defaults is None:
            await self.async_load_defaults()
        assert self.defaults is not None
        await self._write_defaults(policy, self.defaults.per_port)

    async def _write_ports(self, command: bytes, resulting_mask: int | None) -> None:
        """Send a ports command; on success apply the known result locally (adverts reconcile)."""
        _LOGGER.debug("%s: writing ports %s", self.address, command.hex())
        await self._execute(lambda c: c.write_gatt_char(CHR_PORTS, self._signed(command), response=True))
        if resulting_mask is not None:
            self._set_mask(resulting_mask)

    def _with_bit(self, port: int, on: bool) -> int | None:
        if self.mask is None:
            return None
        return self.mask | (1 << port) if on else self.mask & ~(1 << port)

    async def set_port(self, port: int, on: bool) -> None:
        await self._write_ports(bytes([OP_SET_PORT, port, 1 if on else 0]), self._with_bit(port, on))

    async def toggle(self, port: int) -> None:
        flipped = None if self.mask is None else self.mask ^ (1 << port)
        await self._write_ports(bytes([OP_TOGGLE, port, 0]), flipped)

    async def all_on(self) -> None:
        await self._write_ports(bytes([OP_ALL_ON, 0, 0]), PORTS_MASK_ALL)

    async def all_off(self) -> None:
        await self._write_ports(bytes([OP_ALL_OFF, 0, 0]), 0)
