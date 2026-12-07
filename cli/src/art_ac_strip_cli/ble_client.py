"""Bleak wrapper for the AC strip — UUIDs in, decoded values out.

Thin IO layer: all wire-format logic lives in `protocol`. Tested with bleak's
client/scanner faked (see tests/test_ble_client.py).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError, BleakGATTProtocolError, BleakGATTProtocolErrorCode

from . import protocol as proto

# A refused control op maps to NotAuthorized: a bonded strip returns a link-security error
# (INSUFFICIENT_AUTHEN/AUTHOR/ENC — the central pairs to satisfy it), an open+hmac-cmd strip the
# AUTH_FAILED application error (wrong/missing key, no pairing). Only these skip the counter-resync retry.
_AUTH_ERROR_CODES = frozenset(
    {
        int(BleakGATTProtocolErrorCode.INSUFFICIENT_AUTHENTICATION),
        int(BleakGATTProtocolErrorCode.INSUFFICIENT_AUTHORIZATION),
        int(BleakGATTProtocolErrorCode.INSUFFICIENT_ENCRYPTION),
        proto.ATT_AUTH_FAILED,
    }
)

# Why the strip refuses a `name` write (docs/BLE.md#name).
_NAME_REFUSALS = {
    int(BleakGATTProtocolErrorCode.WRITE_REQUEST_REJECTED): "the strip rejected the name",
    int(BleakGATTProtocolErrorCode.INVALID_ATTRIBUTE_VALUE_LENGTH): "the strip rejected the name as too long",
    int(BleakGATTProtocolErrorCode.UNLIKELY_ERROR): "the strip couldn't save the name",
}

ATT_DEFAULT_MTU = 23
ATT_WRITE_HEADER = 3  # opcode + handle
OTA_CHUNK_MIN = 20  # the default MTU's payload: a write that always fits
REBOOT_DROP_TIMEOUT_S = 10.0

_CONTROL_REFUSED = (
    "control refused — this client isn't paired with the strip. "
    "Put it in pairing mode (hold the button) and pair again."
)


class NotAuthorized(RuntimeError):
    """The strip refused access — not a cryptic ATT code. Re-pair (bonded) or fix the key (hmac)."""


class NameRefused(RuntimeError):
    """The strip refused a `name` write: bad text, too long, or it couldn't save it."""


def _is_auth_refusal(e: BaseException) -> bool:
    # args[0] is the raw ATT code — read it directly (0x80 isn't a named bleak enum member).
    if isinstance(e, BleakGATTProtocolError) and e.args and e.args[0] in _AUTH_ERROR_CODES:
        return True
    return "insufficient authentication" in str(e).lower()


@dataclass(frozen=True, slots=True)
class Found:
    name: str
    address: str
    status_mask: int | None  # from the advert; None when not advertised
    window_open: bool
    security: str  # bonded | hmac | open, per the advert
    wifi: bool  # a Wi-Fi build, per the advert


async def scan(timeout: float = proto.SCAN_TIMEOUT_S) -> list[Found]:
    """Discover `art-ac-strip-*` peers and their advertised status byte."""
    results = await BleakScanner.discover(timeout=timeout, return_adv=True)
    found: list[Found] = []
    for device, adv in results.values():
        name = adv.local_name or device.name or ""
        if not name.startswith(proto.ADV_NAME_PREFIX):
            continue
        mfg = adv.manufacturer_data
        found.append(
            Found(
                name,
                device.address,
                proto.decode_adv_status(mfg),
                proto.decode_adv_window_open(mfg),
                proto.decode_adv_security(mfg),
                proto.decode_adv_wifi(mfg),
            )
        )
    return sorted(found, key=lambda f: f.address)


class StripClient:
    """Per-connection façade around a connected BleakClient."""

    def __init__(
        self,
        client: BleakClient,
        disconnected: asyncio.Event,
        secret: bytes | None = None,
        counter: int = 0,
        port_count: int = 0,
    ) -> None:
        self._c = client
        self.disconnected = disconnected  # set when the peripheral drops the link
        self.link_error: Exception | None = None  # a BLE link only ever drops
        self._secret = secret  # set → sign control writes (open+hmac-cmd); None → write bare
        self._counter = counter  # next counter to sign with (read from the strip at connect)
        self.port_count = port_count  # outlets, from the `info` char at connect — sizes the wire codecs

    @property
    def address(self) -> str:
        return self._c.address

    async def read_serial(self) -> str:
        raw = await self._c.read_gatt_char(proto.CHR_DIS_SERIAL)
        return bytes(raw).decode("utf-8", errors="replace")

    async def read_name(self) -> str | None:
        """None while unset; NameUnsupported on firmware without the characteristic."""
        if self._c.services.get_characteristic(proto.CHR_NAME) is None:
            raise proto.NameUnsupported
        return proto.decode_name(bytes(await self._c.read_gatt_char(proto.CHR_NAME)))

    async def set_name(self, name: str | None) -> None:
        """Name the strip; None clears it. Invalid text raises ValueError before anything is sent."""
        payload = proto.encode_name(name)
        try:
            await self._write_cmd(proto.CHR_NAME, payload)
        except BleakGATTProtocolError as e:
            refusal = _NAME_REFUSALS.get(e.args[0]) if e.args else None
            if refusal is None:
                raise
            raise NameRefused(refusal) from e

    def _check_wifi_setup(self) -> None:
        if self._c.services.get_characteristic(proto.CHR_WIFI) is None:
            raise proto.WifiSetupUnsupported

    async def read_wifi(self) -> proto.WifiLink:
        self._check_wifi_setup()
        return proto.decode_wifi_link(bytes(await self._c.read_gatt_char(proto.CHR_WIFI)))

    async def join_wifi(self, ssid: str, psk: str) -> None:
        """Hand the strip a network to join; read_wifi tells how it went. Bad lengths raise before sending."""
        payload = proto.encode_wifi_join(ssid, psk)
        self._check_wifi_setup()
        await self._write_cmd(proto.CHR_WIFI, payload)

    async def read_version(self) -> str:
        raw = await self._c.read_gatt_char(proto.CHR_FW_REVISION)
        return bytes(raw).decode("utf-8", errors="replace")

    async def update_firmware(self, path: str, progress: Callable[[int, int], None] | None = None) -> bool:
        """Stream a firmware .bin over BLE: BEGIN → chunks → END (validate+stage) → REBOOT.

        Raises on any transfer or validation failure. The device only sets its boot partition
        inside END, after validating the whole image, so a raised error means nothing was staged
        or booted — the running firmware is untouched and the transfer can be retried safely.
        Returns True if the device dropped the link in response to REBOOT (i.e. it restarted).
        """
        image = Path(path).read_bytes()
        total = len(image)
        await self._write_cmd(proto.CHR_OTA_CTRL, proto.encode_ota_begin(total))
        # Leave room for the signed envelope (counter + tag) within the MTU when open+hmac-cmd.
        overhead = (proto.COUNTER_LEN + proto.AUTH_TAG_LEN) if self._secret is not None else 0
        chunk = max(OTA_CHUNK_MIN, (self._c.mtu_size or ATT_DEFAULT_MTU) - ATT_WRITE_HEADER - overhead)
        sent = 0
        for off in range(0, total, chunk):
            piece = image[off : off + chunk]
            await self._write_cmd(proto.CHR_OTA_DATA, piece)
            sent += len(piece)
            if progress:
                progress(sent, total)
        # END validates the full image and stages it; an ATT error here raises before REBOOT, so a
        # corrupt/short image is never booted.
        await self._write_cmd(proto.CHR_OTA_CTRL, proto.encode_ota_end())
        # Reboot via a *confirmed* write: a write-without-response gets silently dropped in the
        # post-transfer congestion, leaving the device on the old image. The device resets before it can
        # ACK, so this raises on the disconnect — expected.
        with contextlib.suppress(Exception):
            await self._write_cmd(proto.CHR_OTA_CTRL, proto.encode_ota_reboot())
        # Confirm the link actually dropped — proof it rebooted rather than just staging the image.
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self.disconnected.wait(), timeout=REBOOT_DROP_TIMEOUT_S)
        return self.disconnected.is_set()

    async def _raw_write(self, char: str, data: bytes) -> None:
        """Confirmed write; a refused control op (ATT Insufficient Authentication) becomes NotAuthorized."""
        try:
            await self._c.write_gatt_char(char, data, response=True)
        except Exception as e:  # noqa: BLE001 — translate auth, re-raise the rest
            if _is_auth_refusal(e):
                raise NotAuthorized(_CONTROL_REFUSED) from e
            raise

    async def _write_cmd(self, char: str, command: bytes) -> None:
        """Write a control command, wrapped in its open+hmac-cmd envelope when signing.

        On a counter rejection (the strip rebooted, or another client advanced it) resync from the
        strip and retry once — the signed envelope is replay-protected, so a retry is safe. A real auth
        refusal raises NotAuthorized (not a BleakError), so it skips the resync and surfaces at once.
        """
        if self._secret is None:
            await self._raw_write(char, command)
            return
        try:
            await self._raw_write(char, self._sign(command))
        except BleakError:
            self._counter = proto.decode_counter(bytes(await self._c.read_gatt_char(proto.CHR_COUNTER))) + 1
            await self._raw_write(char, self._sign(command))

    async def ensure_controllable(self) -> None:
        """Verify this link may control the strip before relying on it, with no side effect: rewrite the
        current mask (the firmware drives no relays when the mask is unchanged). A bonded strip refuses the
        read too; open+hmac-cmd refuses the signed write — both raise NotAuthorized."""
        try:
            mask = await self.read_status()
        except Exception as e:  # noqa: BLE001 — bonded reads are refused too
            if _is_auth_refusal(e):
                raise NotAuthorized(_CONTROL_REFUSED) from e
            raise
        await self.set_mask(mask)

    def _sign(self, command: bytes) -> bytes:
        assert self._secret is not None
        payload = proto.sign_command(self._secret, self._counter, command)
        self._counter += 1
        return payload

    async def read_info(self) -> tuple[int, int]:
        """(contract_version, port_count) from the `info` characteristic."""
        return proto.decode_info(bytes(await self._c.read_gatt_char(proto.CHR_INFO)))

    async def read_status(self) -> int:
        return proto.decode_status(bytes(await self._c.read_gatt_char(proto.CHR_PORTS)))

    async def read_policy(self) -> proto.PowerOnPolicy:
        return proto.decode_policy(bytes(await self._c.read_gatt_char(proto.CHR_POLICY)), self.port_count)

    async def _write_ports(self, payload: bytes) -> None:
        await self._write_cmd(proto.CHR_PORTS, payload)

    async def set_port(self, port: int, on: bool) -> None:
        await self._write_ports(proto.encode_set_port(port, on, self.port_count))

    async def toggle(self, port: int) -> None:
        await self._write_ports(proto.encode_toggle(port, self.port_count))

    async def set_mask(self, mask: int) -> None:
        await self._write_ports(proto.encode_set_mask(mask, self.port_count))

    async def all_on(self) -> None:
        await self._write_ports(proto.encode_all_on())

    async def all_off(self) -> None:
        await self._write_ports(proto.encode_all_off())

    async def write_policy(self, policy: proto.PowerOnPolicy) -> None:
        await self._write_cmd(proto.CHR_POLICY, proto.encode_policy(policy))

    async def enroll(self, secret: bytes) -> None:
        """Hand the strip a secret to remember — only sticks while its window is open."""
        await self._c.write_gatt_char(proto.CHR_ENROLL, secret, response=True)

    async def subscribe_status(self, callback: Callable[[int], None]) -> None:
        """Invoke callback(mask) on every ports-state change notification."""

        def on_notify(_sender: object, data: bytearray) -> None:
            callback(proto.decode_status(bytes(data)))  # length-driven; any width decodes

        await self._c.start_notify(proto.CHR_PORTS, on_notify)

    async def subscribe_policy(self, callback: Callable[[proto.PowerOnPolicy], None]) -> None:
        """Invoke callback(policy) on every power-on-policy change notification."""

        def on_notify(_sender: object, data: bytearray) -> None:
            try:
                callback(proto.decode_policy(bytes(data), self.port_count))
            except proto.ProtocolError:
                pass

        await self._c.start_notify(proto.CHR_POLICY, on_notify)

    async def subscribe_logs(self, callback: Callable[[str], None]) -> None:
        """Stream log lines (debug builds); the write requests the since-boot backlog (see docs/BLE.md)."""

        def on_notify(_sender: object, data: bytearray) -> None:
            callback(bytes(data).decode("utf-8", errors="replace"))

        await self._c.start_notify(proto.CHR_LOGS, on_notify)
        await self._c.write_gatt_char(proto.CHR_LOGS, b"\x00", response=True)  # replay backlog


class AuthRequired(RuntimeError):
    """Strip is open+hmac-cmd but we hold no secret — fail fast instead of a cryptic ATT error."""


@contextlib.asynccontextmanager
async def connect(
    address: str, secret: bytes | None = None, *, require_auth: bool = False
) -> AsyncGenerator[StripClient]:
    loop = asyncio.get_running_loop()
    disconnected = asyncio.Event()

    def _on_drop(_client: BleakClient) -> None:
        loop.call_soon_threadsafe(disconnected.set)

    client = BleakClient(address, disconnected_callback=_on_drop)
    await client.connect()
    try:
        # open+hmac-cmd strips expose the counter characteristic; sign control writes against it.
        sign_secret: bytes | None = None
        counter = 0
        if client.services.get_characteristic(proto.CHR_COUNTER) is not None:
            if secret is None:
                if require_auth:
                    raise AuthRequired(
                        "this strip needs a secret to control it — run `art-ac-strip enroll` (hold the button first)"
                    )
            else:
                sign_secret = secret
                counter = proto.decode_counter(bytes(await client.read_gatt_char(proto.CHR_COUNTER))) + 1
        # Discover the outlet count once — it sizes every wire codec, so one CLI drives any strip.
        _, port_count = proto.decode_info(bytes(await client.read_gatt_char(proto.CHR_INFO)))
        yield StripClient(client, disconnected, sign_secret, counter, port_count)
    finally:
        with contextlib.suppress(Exception):
            await client.disconnect()
