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

from bleak.backends.device import BLEDevice
from bleak.exc import BleakCharacteristicNotFoundError, BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo

from .const import (
    ADV_COMPANY_ID,
    ADV_SETTINGS_BONDED,
    ADV_SETTINGS_HMAC,
    ADV_SETTINGS_WIFI,
    AUTH_TAG_LEN,
    BOND_TIMEOUT,
    CHR_COUNTER,
    CHR_ENROLL,
    CHR_INFO,
    CHR_NAME,
    CHR_POLICY,
    CHR_PORTS,
    CHR_WIFI,
    CONNECT_TIMEOUT,
    COUNTER_LEN,
    DISCONNECT_DELAY,
    MAX_ATTEMPTS,
    OP_PORT_OFF,
    OP_PORT_ON,
    OP_TIMEOUT,
    READ_TIMEOUT,
    WIFI_JOIN_POLL,
    WIFI_JOIN_TIMEOUT,
    WIFI_JOINING,
)
from .pairing_agent import is_bonded, just_works_agent, remove_bond
from .protocol import WifiLink, decode_policy, decode_status, decode_wifi_link, encode_policy, encode_wifi_join
from .strip import PowerOnPolicy, Strip, StripInfo

_LOGGER = logging.getLogger(__name__)


def _advert_settings(manufacturer_data: dict[int, bytes]) -> int:
    """Manufacturer-data byte 0 is the settings byte; 0 without one."""
    data = manufacturer_data.get(ADV_COMPANY_ID)
    return data[0] if data else 0


def advert_requires_bonding(manufacturer_data: dict[int, bytes]) -> bool:
    return bool(_advert_settings(manufacturer_data) & ADV_SETTINGS_BONDED)


def advert_says_wifi(manufacturer_data: dict[int, bytes]) -> bool:
    """A Wi-Fi build: HA reaches it over the LAN, not over Bluetooth."""
    return bool(_advert_settings(manufacturer_data) & ADV_SETTINGS_WIFI)


def advert_says_hmac(manufacturer_data: dict[int, bytes]) -> bool:
    """open+hmac-cmd per the advert. Firmware from before the bit leaves it clear."""
    return bool(_advert_settings(manufacturer_data) & ADV_SETTINGS_HMAC)


def sign_command(secret: bytes, counter: int, command: bytes) -> bytes:
    """Wrap a control command in its open+hmac-cmd envelope: command ‖ counter ‖ tag."""
    body = command + counter.to_bytes(COUNTER_LEN, "little")
    return body + hmac.new(secret, body, hashlib.sha256).digest()[:AUTH_TAG_LEN]


class StripDevice(Strip):
    """One art-ac-strip over BLE: passive status + a reused, retrying write connection."""

    transport_errors = (BleakError,)

    def __init__(self, ble_device: BLEDevice, name: str, secret: bytes | None = None) -> None:
        super().__init__(ble_device.address, name)
        self._ble_device = ble_device
        self._secret = secret  # open+hmac-cmd signing key; None for bonding/open strips
        self.advert_has_status: bool | None = (
            None  # None: no advert yet; True/False: adverts carry status (False = ADV_STATUS_BYTE=n)
        )
        self._advert_status_warned = False  # warn once if the advert can't carry status for every outlet
        self._operation_lock = asyncio.Lock()  # serialises whole operations
        self._connect_lock = asyncio.Lock()  # serialises connection setup
        self._client: BleakClientWithServiceCache | None = None
        self._disconnect_timer: asyncio.TimerHandle | None = None
        self._is_hmac = False  # strip exposes the counter characteristic (open+hmac-cmd)
        self._signing = False  # _is_hmac AND we hold the key → sign control writes
        self._counter = 0  # next counter to sign with; read from the strip per connection
        self._policy_subscribed = False  # CHR_POLICY notify active on the held connection
        self._status_subscribed = False  # CHR_PORTS notify active (advert-off fallback)

    @property
    def _known_ports(self) -> int:
        return self.port_count or 0  # decode no outlets while the count is unknown

    @property
    def device_info(self) -> DeviceInfo:
        """Shared HA device identity for every entity on this strip."""
        return DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, self.address)},
            name=self.name,
            manufacturer="art-ac-strip",
        )

    def _set_policy(self, data: bytes) -> None:
        self._apply_policy(decode_policy(data, self._known_ports))

    def update_advertisement(self, ble_device: BLEDevice, manufacturer_data: dict[int, bytes]) -> None:
        """Refresh the BLE handle and state from an advert: byte 0 = settings, bytes 1.. = ceil(N/8) status."""
        self._ble_device = ble_device
        data = manufacturer_data.get(ADV_COMPANY_ID)
        _LOGGER.debug("%s: advert rx — mfg=%s", self.address, data.hex() if data else "none")
        if data is None or self.port_count is None:
            return  # no mfg data, or the count isn't discovered yet (runtime always has it by setup)
        status_bytes = len(data) - 1
        needed = (self.port_count + 7) // 8  # ceil(N/8) bytes cover every outlet
        if status_bytes >= needed:
            self.advert_has_status = True
            self._set_mask(decode_status(data[1:], self.port_count))
        elif status_bytes:
            # Advert too narrow for this outlet count (>16 outlets can't fit the budget) — read over the link.
            if not self._advert_status_warned:
                _LOGGER.warning(
                    "%s: advert carries %d status byte(s) but %d outlets need %d — using the connection instead",
                    self.address,
                    status_bytes,
                    self.port_count,
                    needed,
                )
                self._advert_status_warned = True
            self.advert_has_status = False
        elif self.advert_has_status is None:
            self.advert_has_status = False  # status-less advert before any with status ⇒ ADV_STATUS_BYTE=n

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
                use_services_cache=False,  # always discover fresh: a stale handle hangs reads ~20s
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
            mode = (
                "open+hmac-cmd signing"
                if self._signing
                else "open+hmac-cmd (no key)"
                if self._is_hmac
                else "open/bonded"
            )
            _LOGGER.info("%s: connected [%s]", self.address, mode)
            return client

    def _on_disconnected(self, _client: BleakClientWithServiceCache) -> None:
        _LOGGER.info("%s: disconnected", self.address)
        self._client = None
        self._signing = False
        self._policy_subscribed = self._status_subscribed = False  # subscriptions die with the link

    def _reset_disconnect_timer(self) -> None:
        if self._disconnect_timer is not None:
            self._disconnect_timer.cancel()
        self._disconnect_timer = asyncio.get_running_loop().call_later(DISCONNECT_DELAY, self._disconnect_timeout)
        _LOGGER.debug("%s: idle-disconnect timer armed (+%ds)", self.address, DISCONNECT_DELAY)

    def _disconnect_timeout(self) -> None:
        self._disconnect_timer = None
        _LOGGER.info("%s: idle %ds → disconnecting", self.address, DISCONNECT_DELAY)
        asyncio.ensure_future(self._async_disconnect())  # noqa: RUF006 — fire-and-forget cleanup

    async def _async_disconnect(self) -> None:
        async with self._connect_lock:
            if self._disconnect_timer is not None:
                self._disconnect_timer.cancel()
                self._disconnect_timer = None
            client, self._client, self._signing = self._client, None, False
            self._policy_subscribed = self._status_subscribed = False  # subscriptions die with the link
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
                    async with asyncio.timeout(CONNECT_TIMEOUT):  # the slow, flaky step
                        client = await self._ensure_connected()
                    async with asyncio.timeout(op_timeout):  # live-link op is quick; a stall = wedged
                        await action(client)
                    self._reset_disconnect_timer()
                    await self._refresh_polled_state(client)  # free train: pull polled state on this link
                    return
                except ConfigEntryAuthFailed:
                    raise  # a missing key won't fix itself by retrying
                except asyncio.CancelledError:
                    await self._async_disconnect()  # interrupted mid-op → drop the link so BlueZ
                    raise  # can't leave the read "in progress" (InProgress)
                except TimeoutError:
                    last = BleakError("timed out")
                    _LOGGER.debug("%s: op timed out (%d/%d)", self.address, attempt + 1, MAX_ATTEMPTS)
                    await self._async_disconnect()  # clear BlueZ's pending read; next attempt reconnects
                except BleakCharacteristicNotFoundError as e:
                    last = e
                    _LOGGER.info("%s: %s — the strip was reflashed? rediscovering", self.address, e)
                    await self._async_disconnect()
                    await self._forget_stale_table()
                except BleakError as e:
                    last = e
                    _LOGGER.debug("%s: op failed (%d/%d): %r", self.address, attempt + 1, MAX_ATTEMPTS, e)
                    await self._async_disconnect()
            assert last is not None
            _LOGGER.warning("%s: operation failed after %d attempts: %r", self.address, MAX_ATTEMPTS, last)
            raise last

    async def _forget_stale_table(self) -> None:
        """BlueZ serves an unbonded peer the GATT table it cached before a reflash: forget its record, so
        the next connect discovers afresh. A bonded peer keeps its record — it holds the bond."""
        if not await is_bonded(self.address):
            await remove_bond(self.address)

    def _signed(self, command: bytes) -> bytes:
        """Wrap a control command for open+hmac-cmd, or pass it through. Raises if a key is needed."""
        if self._is_hmac and self._secret is None:
            raise ConfigEntryAuthFailed("art-ac-strip needs an HMAC key — reconfigure the integration and enter it")
        if not self._signing:
            return command
        assert self._secret is not None  # _signing implies a key (set in _ensure_connected)
        payload = sign_command(self._secret, self._counter, command)
        self._counter += 1
        return payload

    async def async_detect_mode(self) -> str:
        """'hmac' if the counter characteristic is present, else 'open' — for firmware whose advert
        doesn't flag hmac. A discovery cut short reads as 'open', which is why the advert flag wins.

        Bonding is detected from the advert's mode byte, not here — so this only ever runs against an
        open/open+hmac-cmd strip, and never reads or writes (just discovery), so it can't touch an
        encrypted characteristic on an unbonded link.
        """
        _LOGGER.debug("%s: probing firmware mode", self.address)
        async with self._operation_lock:
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT):  # never hang the config flow on connect
                    client = await self._ensure_connected()
                has_counter = client.services.get_characteristic(CHR_COUNTER) is not None
            except BaseException:
                await self._async_disconnect()
                raise
            _LOGGER.debug("%s: counter characteristic %s", self.address, "present" if has_counter else "absent")
            self._reset_disconnect_timer()  # the next setup step reuses the link: a fresh connect can stall
            return "hmac" if has_counter else "open"

    async def async_read_info(self) -> StripInfo:
        """Read the outlet count (`info`) and the strip's name (one-shot: connect, read, disconnect).

        Called once during the config flow so entities and wire codecs size to the actual strip,
        1..255. Bonded strips gate the read, so this runs after the bond (or when already bonded). The
        flow's last step: it reuses the link earlier steps held, and drops it before runtime takes over.
        """
        _LOGGER.debug("%s: reading info", self.address)
        read: list[StripInfo] = []

        async def read_info(client: BleakClientWithServiceCache) -> None:
            raw = bytes(await client.read_gatt_char(CHR_INFO))
            if len(raw) < 2:
                raise BleakError(f"info char returned {len(raw)} bytes")  # no count to trust
            read.append(StripInfo(port_count=raw[1], name=await self._read_name(client)))

        try:
            await self._execute(read_info, op_timeout=READ_TIMEOUT)
        finally:
            await self._async_disconnect()  # never hold the link into runtime
        info = read[-1]
        self.port_count = info.port_count
        _LOGGER.info("%s: %d outlets, name %r", self.address, info.port_count, info.name)
        return info

    @staticmethod
    async def _read_name(client: BleakClientWithServiceCache) -> str | None:
        if client.services.get_characteristic(CHR_NAME) is None:
            return None  # firmware from before names
        return bytes(await client.read_gatt_char(CHR_NAME)).decode(errors="replace") or None

    async def async_bond(self) -> None:
        """Bond with a `bonded` strip, HA-natively.

        HA's stack registers no BlueZ pairing agent, so we bring our own: register a Just-Works
        agent on the system bus, connect, then pair (which also trusts the device). Needs the
        strip's button window open. Local BlueZ only — bonds don't roam ESPHome proxies.
        """
        _LOGGER.info("%s: bonding (Just-Works) — button window must be open", self.address)
        async with self._operation_lock:
            try:
                async with asyncio.timeout(BOND_TIMEOUT):  # never hang the config flow on a stalled pair
                    client = await self._ensure_connected()
                    if sys.platform == "linux":
                        async with just_works_agent():  # BlueZ needs an agent to authorise Just Works
                            await client.pair()
                    else:
                        await client.pair()  # CoreBluetooth/WinRT pair natively, no agent
            except BaseException:
                await self._async_disconnect()
                raise
            self._reset_disconnect_timer()  # the info read follows on this link

    async def async_enroll(self, secret: bytes) -> None:
        """Hand the strip a secret to remember — only sticks while its button window is open.

        The confirmed write is its own proof: an ACK means the strip stored the secret (and the
        firmware closes the window). Raises on failure so the caller never commits a key it didn't take.
        """
        _LOGGER.debug("%s: enrolling secret (button window must be open)", self.address)
        await self._execute(lambda c: c.write_gatt_char(CHR_ENROLL, secret, response=True))

    async def async_set_secret(self, secret: bytes) -> None:
        """Sign with this open+hmac-cmd key from now on. Drops the link: signing starts on the next connect."""
        self._secret = secret
        await self._async_disconnect()

    async def async_read_wifi(self) -> WifiLink:
        """How the strip's Wi-Fi stands: mode, state, the last join error, and its address."""
        read: list[WifiLink] = []

        async def read_wifi(client: BleakClientWithServiceCache) -> None:
            read.append(decode_wifi_link(bytes(await client.read_gatt_char(CHR_WIFI))))

        await self._execute(read_wifi, op_timeout=READ_TIMEOUT)
        return read[-1]

    async def async_join_wifi(self, ssid: str, psk: str) -> WifiLink:
        """Hand the strip a network over BLE, then wait for the join to settle: a lease, the reason it
        failed, or — after WIFI_JOIN_TIMEOUT — the last reading. Bad lengths raise before anything is sent.
        """
        payload = encode_wifi_join(ssid, psk)
        _LOGGER.info("%s: joining Wi-Fi network %r", self.address, ssid)
        await self._execute(lambda c: c.write_gatt_char(CHR_WIFI, self._signed(payload), response=True))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + WIFI_JOIN_TIMEOUT
        link = await self.async_read_wifi()
        while link.state == WIFI_JOINING and loop.time() < deadline:
            await asyncio.sleep(WIFI_JOIN_POLL)
            link = await self.async_read_wifi()
        _LOGGER.info("%s: Wi-Fi %s, error %s, address %s", self.address, link.state, link.error, link.ip)
        return link

    def _on_policy_notify(self, _sender: object, data: bytearray) -> None:
        """CHR_POLICY change notify (while the connection is held)."""
        self._set_policy(bytes(data))

    async def _read_and_subscribe_policy(self, client: BleakClientWithServiceCache) -> None:
        """Read the current policy and, if not already, subscribe for later changes on the held link."""
        self._set_policy(bytes(await client.read_gatt_char(CHR_POLICY)))
        if not self._policy_subscribed:
            await client.start_notify(CHR_POLICY, self._on_policy_notify)
            self._policy_subscribed = True

    async def async_load_policy(self) -> None:
        """Read the current power-on policy, then subscribe for later changes.

        Read for the initial value, not a notify-on-subscribe wait: on a bonded reconnect the
        restored-CCCD initial push is dropped before BlueZ arms its handler, and the peer's same-value
        StartNotify fires no fresh subscribe. The subscription only carries changes during the held link.
        """
        await self._execute(self._read_and_subscribe_policy, op_timeout=READ_TIMEOUT)

    def _on_status_notify(self, _sender: object, data: bytearray) -> None:
        """CHR_PORTS change notify while the connection is held — BlueZ drops a connected peer's adverts."""
        self._set_mask(decode_status(bytes(data), self._known_ports))

    async def _read_and_subscribe_status(self, client: BleakClientWithServiceCache) -> None:
        """Read port state and, if not already, subscribe for later changes on the held link."""
        self._set_mask(decode_status(bytes(await client.read_gatt_char(CHR_PORTS)), self._known_ports))
        if not self._status_subscribed:
            await client.start_notify(CHR_PORTS, self._on_status_notify)
            self._status_subscribed = True

    async def async_load_status(self) -> None:
        """Read port state, then subscribe — the fallback when a build doesn't advertise the status byte.

        Same as the policy path: the initial value comes from a read (reliable on a bonded or open link);
        the subscription only carries later changes, for advert-off builds while the link is held.
        """
        await self._execute(self._read_and_subscribe_status, op_timeout=READ_TIMEOUT)

    async def _refresh_polled_state(self, client: BleakClientWithServiceCache) -> None:
        """Free train: on a link we already have open (a command, or a poll), pull + subscribe policy and
        port status, so an external change lands now instead of at the next tick. Status too on builds that
        advertise it: BlueZ stops reporting a peer's adverts while connected to it. Best-effort and only on
        a fresh link (subscriptions persist while it's held), so a reused link does no extra I/O. Not during
        setup: the outlet count isn't known yet, so a mask would be truncated to nothing.
        """
        if self.port_count is None:
            return
        try:
            if not self._policy_subscribed:
                async with asyncio.timeout(READ_TIMEOUT):
                    await self._read_and_subscribe_policy(client)
            if not self._status_subscribed:
                async with asyncio.timeout(READ_TIMEOUT):
                    await self._read_and_subscribe_status(client)
        except Exception as e:  # noqa: BLE001 — opportunistic; the poll loops still bridge any gap
            _LOGGER.debug("%s: opportunistic state refresh skipped: %r", self.address, e)

    async def _load_policy(self) -> None:
        await self.async_load_policy()

    async def _write_policy(self, policy: PowerOnPolicy) -> None:
        """Write the policy; apply the known result locally (the notify reconciles)."""
        assert self.port_count is not None  # set at setup, before any runtime operation
        _LOGGER.debug("%s: writing policy system=%d per_port=%s", self.address, policy.system, policy.per_port)
        payload = encode_policy(policy, self.port_count)
        await self._execute(lambda c: c.write_gatt_char(CHR_POLICY, self._signed(payload), response=True))
        self._set_policy(payload)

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

    async def _set_port(self, port: int, on: bool) -> None:
        op = OP_PORT_ON if on else OP_PORT_OFF
        await self._write_ports(bytes([op, port]), self._with_bit(port, on))  # op + index
