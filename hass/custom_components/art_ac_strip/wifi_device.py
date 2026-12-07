"""One strip over its LAN API (docs/WIFI.md): REST writes, state from the event stream."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from http import HTTPStatus
from typing import Final, cast

import aiohttp

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo

from .const import (
    AUTH_TAG_LEN,
    DOMAIN,
    WIFI_API,
    WIFI_API_VERSION,
    WIFI_BACKOFF_GROWTH,
    WIFI_BACKOFF_MAX,
    WIFI_BACKOFF_MIN,
    WIFI_COUNTER_HEADER,
    WIFI_EVENT_IDLE,
    WIFI_KEY_LABEL,
    WIFI_REQUEST_TIMEOUT,
    WIFI_SIGNATURE_HEADER,
)
from .strip import PowerOnPolicy, Strip, StripInfo

_LOGGER = logging.getLogger(__name__)

POLICY_TOKENS: Final = ("off", "on", "last", "inherit")  # index = wire value


BAD_SIGNATURE: Final = "bad_signature"
STALE_COUNTER: Final = "stale_counter"
BAD_RESPONSE: Final = "bad_response"
WINDOW_CLOSED: Final = "window_closed"
TABLE_FULL: Final = "table_full"
JSON_TYPE: Final = "application/json"


class WifiError(Exception):
    """The strip refused a request (`code` is its error), or answered with something that isn't its API."""

    def __init__(self, message: str, code: str = BAD_RESPONSE) -> None:
        super().__init__(message)
        self.code = code


def _list(doc: object, key: str, length: int) -> list[object]:
    value = cast(dict[str, object], doc).get(key) if isinstance(doc, dict) else None
    if not isinstance(value, list) or len(cast(list[object], value)) != length:
        raise WifiError(f"{key}: expected {length} items")
    return cast(list[object], value)


def decode_mask(doc: object, port_count: int) -> int:
    mask = 0
    for i, on in enumerate(_list(doc, "on", port_count)):
        if not isinstance(on, bool):
            raise WifiError("on: expected booleans")
        mask |= on << i
    return mask


def _policy(token: object) -> int:
    if token not in POLICY_TOKENS:
        raise WifiError(f"unknown policy {token!r}")
    return POLICY_TOKENS.index(cast(str, token))


def decode_policy(doc: object, port_count: int) -> PowerOnPolicy:
    per_port = [_policy(p) for p in _list(doc, "ports", port_count)]
    return PowerOnPolicy(system=_policy(cast(dict[str, object], doc).get("system")), per_port=per_port)


def encode_policy(policy: PowerOnPolicy) -> dict[str, object]:
    return {"system": POLICY_TOKENS[policy.system], "ports": [POLICY_TOKENS[p] for p in policy.per_port]}


def _url(host: str, path: str) -> str:
    return f"http://{host}{WIFI_API}{path}"


def derive_wifi_key(secret: bytes) -> bytes:
    """The LAN signing key: kept apart from BLE, which signs with the secret itself."""
    return hmac.new(secret, WIFI_KEY_LABEL, hashlib.sha256).digest()


def sign_request(key: bytes, method: str, path: str, counter: int, payload: bytes) -> str:
    """hex(HMAC-SHA256(key, METHOD \\n path \\n counter \\n payload)[:16]), as the strip checks it."""
    message = f"{method}\n{path}\n{counter}\n".encode() + payload
    return hmac.new(key, message, hashlib.sha256).digest()[:AUTH_TAG_LEN].hex()


def _encode(body: object) -> bytes:
    return json.dumps(body, separators=(",", ":")).encode()  # the exact bytes that get signed and sent


async def _request(
    session: aiohttp.ClientSession,
    host: str,
    method: str,
    path: str,
    body: object = None,
    headers: dict[str, str] | None = None,
) -> object:
    data = None if body is None else _encode(body)
    headers = (headers or {}) | ({} if body is None else {"Content-Type": JSON_TYPE})
    timeout = aiohttp.ClientTimeout(total=WIFI_REQUEST_TIMEOUT)
    async with session.request(method, _url(host, path), data=data, headers=headers, timeout=timeout) as resp:
        try:
            doc: object = await resp.json(content_type=None)
        except ValueError:
            doc = None
        if resp.status >= HTTPStatus.BAD_REQUEST:
            error = cast(dict[str, object], doc).get("error") if isinstance(doc, dict) else None
            code = error if isinstance(error, str) else f"http_{resp.status}"
            raise WifiError(f"{method} {path}: {code}", code)
        return doc


def decode_counter(doc: object) -> int:
    value = cast(dict[str, object], doc).get("counter") if isinstance(doc, dict) else None
    if not isinstance(value, str) or not (value.isascii() and value.isdecimal()):
        raise WifiError(f"counter: unexpected {doc!r}")
    return int(value)


async def async_enroll(session: aiohttp.ClientSession, host: str, secret: bytes) -> None:
    """Hand the strip a new secret; only its button window admits one (else WifiError window_closed)."""
    await _request(session, host, "POST", "/auth/secrets", {"secret": secret.hex()})


@dataclass(frozen=True, slots=True)
class WifiInfo(StripInfo):
    security: str


async def async_read_info(session: aiohttp.ClientSession, host: str) -> WifiInfo:
    doc = await _request(session, host, "GET", "/info")
    fields = cast(dict[str, object], doc) if isinstance(doc, dict) else {}
    version, ports, security = fields.get("version"), fields.get("ports"), fields.get("security")
    name = fields.get("name")  # absent on firmware from before names
    if type(version) is not int or version != WIFI_API_VERSION:
        raise WifiError(f"info: strip speaks API v{version!r}, this integration v{WIFI_API_VERSION}")
    if type(ports) is not int or ports < 1 or not isinstance(security, str) or not isinstance(name, str | None):
        raise WifiError(f"info: unexpected {doc!r}")
    return WifiInfo(port_count=ports, name=name or None, security=security)


class WifiStripDevice(Strip):
    transport_errors = (WifiError, aiohttp.ClientError, TimeoutError)

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        device_id: str,
        name: str,
        port_count: int,
        secret: bytes | None = None,
    ) -> None:
        super().__init__(device_id, name)
        self._session = session
        self.host = host
        self.port_count = port_count
        self._key = None if secret is None else derive_wifi_key(secret)  # None: an open strip
        self._counter: int | None = None  # the strip's last honoured counter, as far as we know
        self._write_lock = asyncio.Lock()  # one signed write in flight, so counters reach the strip in order
        self._backoff = WIFI_BACKOFF_MIN
        self._stream_lost = False  # warned of an outage no event has ended yet

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, self.address)},
            name=self.name,
            manufacturer="art-ac-strip",
            configuration_url=_url(self.host, "/info"),
        )

    async def _call(self, method: str, path: str, body: object = None) -> object:
        if method == "GET":
            return await _request(self._session, self.host, method, path, body)
        try:
            return await self._write(method, path, body)
        except WifiError as e:
            if e.code == BAD_SIGNATURE:  # unsigned to a strip that signs, or a key it doesn't know
                raise ConfigEntryAuthFailed(f"{self.address}: the strip refused our key") from e
            raise

    async def _write(self, method: str, path: str, body: object) -> object:
        if self._key is None:
            return await _request(self._session, self.host, method, path, body)
        async with self._write_lock:
            try:
                return await self._signed(self._key, method, path, body)
            except WifiError as e:
                if e.code != STALE_COUNTER:
                    raise
                self._counter = None  # refused, so nothing happened: resync and resend
                return await self._signed(self._key, method, path, body)

    async def _signed(self, key: bytes, method: str, path: str, body: object) -> object:
        if self._counter is None:
            self._counter = decode_counter(await _request(self._session, self.host, "GET", "/auth/counter"))
        self._counter += 1
        payload = b"" if body is None else _encode(body)
        signature = sign_request(key, method, WIFI_API + path, self._counter, payload)
        headers = {WIFI_COUNTER_HEADER: str(self._counter), WIFI_SIGNATURE_HEADER: signature}
        return await _request(self._session, self.host, method, path, body, headers)

    async def _set_port(self, port: int, on: bool) -> None:
        self._set_mask(decode_mask(await self._call("PUT", f"/ports/{port}", {"on": on}), self._ports()))

    async def _load_policy(self) -> None:
        self._apply_policy(decode_policy(await self._call("GET", "/policy"), self._ports()))

    async def _write_policy(self, policy: PowerOnPolicy) -> None:
        self._apply_policy(decode_policy(await self._call("PUT", "/policy", encode_policy(policy)), self._ports()))

    def _ports(self) -> int:
        assert self.port_count is not None  # set at construction
        return self.port_count

    async def async_shutdown(self) -> None:
        """Nothing to release: the event task belongs to the config entry, which cancels it."""

    async def async_follow_events(self) -> None:
        """Keep state in step with the event stream, reconnecting until cancelled."""
        while True:
            try:
                await self._read_stream()
                reason = "stream closed"
            except (aiohttp.ClientError, TimeoutError, ValueError, WifiError) as e:
                reason = repr(e)
            if not self._stream_lost:
                _LOGGER.warning("%s: event stream lost (%s); retrying", self.address, reason)
                self._stream_lost = True
            self._set_mask(None)
            self._apply_policy(None)
            await asyncio.sleep(self._backoff)
            self._backoff = min(self._backoff * WIFI_BACKOFF_GROWTH, WIFI_BACKOFF_MAX)

    async def _read_stream(self) -> None:
        timeout = aiohttp.ClientTimeout(total=None, sock_read=WIFI_EVENT_IDLE)
        async with self._session.get(_url(self.host, "/events"), timeout=timeout) as resp:
            if resp.status >= HTTPStatus.BAD_REQUEST:
                raise WifiError(f"events: http {resp.status}")
            event = ""
            async for raw in resp.content:
                line = raw.decode(errors="replace").rstrip("\r\n")
                if not line:
                    event = ""  # a blank line ends the event
                elif line.startswith("event:"):
                    event = line.removeprefix("event:").strip()
                elif line.startswith("data:"):
                    self._on_event(event, json.loads(line.removeprefix("data:")))

    def _on_event(self, event: str, data: object) -> None:
        if event == "ports":
            self._set_mask(decode_mask(data, self._ports()))
        elif event == "policy":
            self._apply_policy(decode_policy(data, self._ports()))
        if self._stream_lost:
            _LOGGER.info("%s: event stream restored", self.address)
            self._stream_lost = False
        self._backoff = WIFI_BACKOFF_MIN  # the stream is delivering: a later drop retries fast
