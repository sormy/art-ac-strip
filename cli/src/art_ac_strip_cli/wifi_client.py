"""LAN transport: the strip's REST API and mDNS discovery (docs/WIFI.md)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import socket
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar, cast

import aiohttp
from zeroconf import ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from . import protocol as proto

AP_HOST = "192.168.4.1"  # the strip's address on its own network (setup or AP mode)
MDNS_SERVICE = "_art-ac-strip._tcp.local."
TXT_PORTS = "n"  # mDNS TXT keys (docs/WIFI.md)
TXT_SECURITY = "sec"
TXT_FIRMWARE = "fw"
TXT_NAME = "name"
API = "/v1"
API_VERSION = 1
REQUEST_TIMEOUT_S = 15.0  # a join scans for the network before answering
INFO_TIMEOUT_MS = 3000
EVENT_IDLE_S = 45.0  # three missed keepalives
OTA_TIMEOUT_S = 300.0  # ~2 MB over a weak link, with flash erases along the way
POLICY_TOKENS = {p.name.lower(): p for p in proto.PortPowerOnPolicy}
SECURITY_HMAC = "hmac"
COUNTER_HEADER = "X-Strip-Counter"
SIGNATURE_HEADER = "X-Strip-Signature"
DIGEST_HEADER = "X-Strip-Image-Digest"
WIFI_KEY_LABEL = b"art-ac-strip wifi"
STALE_COUNTER = "stale_counter"
BAD_SIGNATURE = "bad_signature"
BAD_RESPONSE = "bad_response"
UNSUPPORTED_VERSION = "unsupported_version"
WINDOW_CLOSED = "window_closed"
TABLE_FULL = "table_full"
JSON_TYPE = "application/json"
IMAGE_TYPE = "application/octet-stream"

T = TypeVar("T")


class WifiError(Exception):
    """The strip answered with an error, or with something that isn't its API."""

    def __init__(self, code: str, detail: str | None = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class WifiStatus:
    mode: str  # none | station | ap
    state: str  # idle | joining | connected | retrying | serving
    setup: bool  # the setup network is up
    window: bool  # the button window is open
    ssid: str | None
    ip: str | None
    clients: int  # devices joined to the strip's own network
    rssi: int | None
    error: str | None  # why the last join failed


@dataclass(frozen=True, slots=True)
class Info:
    version: int
    ports: int
    id: str
    firmware: str
    security: str
    name: str | None  # None while unset


@dataclass(frozen=True, slots=True)
class WifiFound:
    id: str
    host: str  # "name.local:port": the mDNS name follows the strip to a new lease
    ports: int | None
    security: str | None
    firmware: str | None
    name: str | None
    ip: str | None = None  # what the name resolved to at discovery, for people; connect by the name


def _field(doc: dict[str, object], key: str, kind: type[T]) -> T:
    value = doc.get(key)
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise WifiError(BAD_RESPONSE, f"{key}: expected {kind.__name__}")
    return value


def _optional(doc: dict[str, object], key: str, kind: type[T]) -> T | None:
    return None if doc.get(key) is None else _field(doc, key, kind)


def _object(body: object) -> dict[str, object]:
    if not isinstance(body, dict):
        raise WifiError(BAD_RESPONSE, "expected a JSON object")
    return {str(k): v for k, v in body.items()}


def decode_wifi_status(body: object) -> WifiStatus:
    doc = _object(body)
    return WifiStatus(
        mode=_field(doc, "mode", str),
        state=_field(doc, "state", str),
        setup=_field(doc, "setup", bool),
        window=_field(doc, "window", bool),
        ssid=_optional(doc, "ssid", str),
        ip=_optional(doc, "ip", str),
        clients=_field(doc, "clients", int),
        rssi=_optional(doc, "rssi", int),
        error=_optional(doc, "error", str),
    )


def decode_info(body: object) -> Info:
    doc = _object(body)
    version = _field(doc, "version", int)
    if version != API_VERSION:
        raise WifiError(UNSUPPORTED_VERSION, f"strip speaks API v{version}, this client v{API_VERSION}")
    return Info(
        version=version,
        ports=_field(doc, "ports", int),
        id=_field(doc, "id", str),
        firmware=_field(doc, "firmware", str),
        security=_field(doc, "security", str),
        name=_optional(doc, "name", str),
    )


def decode_error(body: object, status: int) -> WifiError:
    try:
        doc = _object(body)
        return WifiError(_field(doc, "error", str), _optional(doc, "detail", str))
    except WifiError:
        return WifiError(f"http_{status}")


def _list(doc: dict[str, object], key: str, length: int) -> list[object]:
    value = doc.get(key)
    if not isinstance(value, list) or len(cast(list[object], value)) != length:
        raise WifiError(BAD_RESPONSE, f"{key}: expected {length} items")
    return cast(list[object], value)


def decode_ports(body: object, port_count: int) -> int:
    """{"on":[…]} → mask, bit n = outlet n."""
    mask = 0
    for i, on in enumerate(_list(_object(body), "on", port_count)):
        if not isinstance(on, bool):
            raise WifiError(BAD_RESPONSE, "on: expected booleans")
        mask |= on << i
    return mask


def _policy(token: object) -> proto.PortPowerOnPolicy:
    if not isinstance(token, str) or token not in POLICY_TOKENS:
        raise WifiError(BAD_RESPONSE, f"unknown policy {token!r}")
    return POLICY_TOKENS[token]


def decode_policy(body: object, port_count: int) -> proto.PowerOnPolicy:
    doc = _object(body)
    return proto.PowerOnPolicy([_policy(p) for p in _list(doc, "ports", port_count)], _policy(doc.get("system")))


def encode_policy(policy: proto.PowerOnPolicy) -> dict[str, object]:
    return {"system": policy.system.name.lower(), "ports": [p.name.lower() for p in policy.per_port]}


def decode_counter(body: object) -> int:
    value = _field(_object(body), "counter", str)
    if not (value.isascii() and value.isdecimal()):
        raise WifiError(BAD_RESPONSE, "counter: expected decimal digits")
    return int(value)


def derive_wifi_key(secret: bytes) -> bytes:
    """The LAN signing key: kept apart from BLE, which signs with the secret itself."""
    return hmac.new(secret, WIFI_KEY_LABEL, hashlib.sha256).digest()


def sign_request(key: bytes, method: str, path: str, counter: int, payload: bytes) -> str:
    """hex(HMAC-SHA256(key, METHOD \\n path \\n counter \\n payload)[:16]), as the strip checks it."""
    message = f"{method}\n{path}\n{counter}\n".encode() + payload
    return hmac.new(key, message, hashlib.sha256).digest()[: proto.AUTH_TAG_LEN].hex()


class Signer:
    """Signs writes with an enrolled secret, counting up from the strip's last honoured counter."""

    def __init__(self, secret: bytes) -> None:
        self._key = derive_wifi_key(secret)
        self._counter: int | None = None  # unknown until read from the strip
        self._lock = asyncio.Lock()  # one write in flight, so counters reach the strip in order

    async def send(
        self,
        session: aiohttp.ClientSession,
        host: str,
        method: str,
        path: str,
        payload: bytes,
        attempt: Callable[[dict[str, str]], Awaitable[T]],
    ) -> T:
        """Run `attempt` with signed headers; on a stale counter, resync once and run it again."""
        async with self._lock:
            try:
                return await attempt(await self._headers(session, host, method, path, payload))
            except WifiError as e:
                if e.code != STALE_COUNTER:
                    raise
                self._counter = None  # the strip refused that counter, so nothing happened: resending is safe
                return await attempt(await self._headers(session, host, method, path, payload))

    async def _headers(
        self, session: aiohttp.ClientSession, host: str, method: str, path: str, payload: bytes
    ) -> dict[str, str]:
        if self._counter is None:
            self._counter = decode_counter(await _call(session, "GET", host, "/auth/counter"))
        self._counter += 1
        signature = sign_request(self._key, method, API + path, self._counter, payload)
        return {COUNTER_HEADER: str(self._counter), SIGNATURE_HEADER: signature}


async def _read(resp: aiohttp.ClientResponse) -> object:
    try:
        body: object = await resp.json(content_type=None)
    except ValueError:
        body = None
    if not resp.ok:
        raise decode_error(body, resp.status)
    return body


async def _send(
    session: aiohttp.ClientSession,
    method: str,
    host: str,
    path: str,
    data: bytes,
    headers: dict[str, str],
    signer: Signer | None,
    signed_payload: bytes,
    timeout: aiohttp.ClientTimeout,
) -> object:
    """Send exactly `data`; a signer signs `signed_payload`."""

    async def attempt(signed: dict[str, str]) -> object:
        async with session.request(
            method, f"http://{host}{API}{path}", data=data or None, headers=headers | signed, timeout=timeout
        ) as resp:
            return await _read(resp)

    if signer is None:
        return await attempt({})
    return await signer.send(session, host, method, path, signed_payload, attempt)


async def _call(
    session: aiohttp.ClientSession, method: str, host: str, path: str, body: object = None, signer: Signer | None = None
) -> object:
    data = b"" if body is None else json.dumps(body, separators=(",", ":")).encode()
    headers = {} if body is None else {"Content-Type": JSON_TYPE}
    return await _send(session, method, host, path, data, headers, signer, data, session.timeout)


def _session() -> aiohttp.ClientSession:
    # IPv4 only: a strip has no IPv6 address, and macOS waits seconds on the AAAA query a .local name gets.
    connector = aiohttp.TCPConnector(family=socket.AF_INET)
    return aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S))


async def _request(method: str, host: str, path: str, body: object = None, signer: Signer | None = None) -> object:
    async with _session() as session:
        return await _call(session, method, host, path, body, signer)


class WifiStrip:
    """A strip over its REST API; the same surface as ble_client.StripClient (strip.Strip)."""

    def __init__(self, session: aiohttp.ClientSession, host: str, info: Info) -> None:
        self._session = session
        self._host = host
        self._signer: Signer | None = None
        self.info = info
        self.port_count = info.ports
        self.disconnected = asyncio.Event()  # the event stream ended
        self.link_error: Exception | None = None
        self._on_status: list[Callable[[int], None]] = []
        self._on_policy: list[Callable[[proto.PowerOnPolicy], None]] = []
        self._on_log: list[Callable[[str], None]] = []
        self._events: asyncio.Task[None] | None = None

    def use_secret(self, secret: bytes | None) -> None:
        """Sign writes with this enrolled secret (a strip with LAN `hmac` refuses unsigned ones)."""
        self._signer = None if secret is None else Signer(secret)

    async def _call(self, method: str, path: str, body: object = None) -> object:
        return await _call(self._session, method, self._host, path, body, None if method == "GET" else self._signer)

    async def read_wifi(self) -> proto.WifiLink:
        st = decode_wifi_status(await self._call("GET", "/wifi"))
        return proto.WifiLink(st.mode, st.state, st.error, st.ip)

    async def join_wifi(self, ssid: str, psk: str) -> None:
        """Hand the strip a network to join; read_wifi tells how it went. Joining another network takes the
        strip off this one."""
        await self._call("PUT", "/wifi", _wifi_body("station", ssid, psk, None))

    async def enroll(self, secret: bytes) -> None:
        """Hand the strip a new secret; it takes one per button window."""
        await _call(self._session, "POST", self._host, "/auth/secrets", {"secret": secret.hex()})

    async def read_serial(self) -> str:
        return self.info.id

    async def read_name(self) -> str | None:
        self.info = decode_info(await self._call("GET", "/info"))
        return self.info.name

    async def set_name(self, name: str | None) -> None:
        """Name the strip; None clears it. Invalid text raises ValueError before anything is sent."""
        if name is not None:
            proto.check_name(name)
        self.info = decode_info(await self._call("PUT", "/name", {"name": name}))

    async def read_status(self) -> int:
        return decode_ports(await self._call("GET", "/ports"), self.port_count)

    async def read_policy(self) -> proto.PowerOnPolicy:
        return decode_policy(await self._call("GET", "/policy"), self.port_count)

    async def ensure_controllable(self) -> None:
        await self.read_status()  # the setup network refuses control: 403 setup_network

    async def set_port(self, port: int, on: bool) -> None:
        await self._call("PUT", f"/ports/{port}", {"on": on})

    async def toggle(self, port: int) -> None:
        await self._call("POST", f"/ports/{port}/toggle")

    async def set_mask(self, mask: int) -> None:
        await self._call("PUT", "/ports", {"on": [bool(mask >> i & 1) for i in range(self.port_count)]})

    async def all_on(self) -> None:
        await self.set_mask((1 << self.port_count) - 1)

    async def all_off(self) -> None:
        await self.set_mask(0)

    async def write_policy(self, policy: proto.PowerOnPolicy) -> None:
        await self._call("PUT", "/policy", encode_policy(policy))

    async def update_firmware(self, path: str) -> None:
        """Upload an image (staged and validated by the strip), then reboot into it."""
        with open(path, "rb") as f:
            image = f.read()
        digest = hashlib.sha256(image).digest()
        headers = {"Content-Type": IMAGE_TYPE}
        if self._signer is not None:
            headers[DIGEST_HEADER] = digest.hex()  # lets the strip check the signature before the upload
        await _send(
            self._session,
            "POST",
            self._host,
            "/ota",
            image,
            headers,
            self._signer,
            digest,  # an upload signs its image's digest
            aiohttp.ClientTimeout(total=OTA_TIMEOUT_S),
        )
        await self._call("POST", "/reboot")

    async def subscribe_status(self, callback: Callable[[int], None]) -> None:
        self._on_status.append(callback)
        await self._stream()

    async def subscribe_policy(self, callback: Callable[[proto.PowerOnPolicy], None]) -> None:
        self._on_policy.append(callback)
        await self._stream()

    async def subscribe_logs(self, callback: Callable[[str], None]) -> None:
        """Stream the firmware log, a line per call (debug builds). Subscribe before anything else: the
        one stream opens with the first subscription. The strip's first log stream gets the backlog."""
        self._on_log.append(callback)
        await self._stream()

    async def _stream(self) -> None:
        """Open /v1/events once; a refusal (503, 403, 400) raises here, not in the background."""
        if self._events is not None:
            return
        timeout = aiohttp.ClientTimeout(total=None, sock_read=EVENT_IDLE_S)
        params = {"include": "log"} if self._on_log else None
        resp = await self._session.get(f"http://{self._host}{API}/events", params=params, timeout=timeout)
        if not resp.ok:
            async with resp:
                await _read(resp)
        self._events = asyncio.create_task(self._pump(resp))

    async def _pump(self, resp: aiohttp.ClientResponse) -> None:
        event = ""
        try:
            async with resp:
                async for raw in resp.content:
                    line = raw.decode(errors="replace").rstrip("\r\n")
                    if not line:
                        event = ""  # a blank line ends the event
                    elif line.startswith("event:"):
                        event = line.removeprefix("event:").strip()
                    elif line.startswith("data:"):
                        self._dispatch(event, line.removeprefix("data:").removeprefix(" "))
        except (aiohttp.ClientError, TimeoutError):
            pass  # a dropped stream
        except (ValueError, WifiError) as e:
            self.link_error = e  # an event this client can't read: say so, not just "closed"
        finally:
            self.disconnected.set()

    def _dispatch(self, event: str, data: str) -> None:
        if event == "log":
            for log in self._on_log:
                log(data + "\n")
        elif event == "ports":
            mask = decode_ports(json.loads(data), self.port_count)
            for cb in self._on_status:
                cb(mask)
        elif event == "policy":
            policy = decode_policy(json.loads(data), self.port_count)
            for cb in self._on_policy:
                cb(policy)

    async def close(self) -> None:
        if self._events is not None:
            self._events.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._events


@contextlib.asynccontextmanager
async def connect(host: str) -> AsyncGenerator[WifiStrip]:
    """A strip at host; call use_secret before writing to one with LAN `hmac`."""
    async with _session() as session:
        strip = WifiStrip(session, host, decode_info(await _call(session, "GET", host, "/info")))
        try:
            yield strip
        finally:
            await strip.close()


async def get_info(host: str) -> Info:
    return decode_info(await _request("GET", host, "/info"))


async def wifi_status(host: str) -> WifiStatus:
    return decode_wifi_status(await _request("GET", host, "/wifi"))


def _wifi_body(mode: str, ssid: str, psk: str, enroll: bytes | None) -> dict[str, object]:
    body: dict[str, object] = {"mode": mode, "ssid": ssid, "psk": psk}
    if enroll is not None:
        body["secret"] = enroll.hex()
    return body


async def wifi_station(
    host: str, ssid: str, psk: str, *, signer: Signer | None = None, enroll: bytes | None = None
) -> WifiStatus:
    """Hand the strip a network to join; it answers once the join has started, not finished. `enroll` rides
    along as a new secret, which only the button window admits."""
    body = _wifi_body("station", ssid, psk, enroll)
    return decode_wifi_status(await _request("PUT", host, "/wifi", body, signer))


async def wifi_ap(
    host: str, ssid: str, psk: str, *, signer: Signer | None = None, enroll: bytes | None = None
) -> WifiStatus:
    """Make the strip run its own network ("" ssid = its device id, "" psk = open); it switches just after replying."""
    return decode_wifi_status(await _request("PUT", host, "/wifi", _wifi_body("ap", ssid, psk, enroll), signer))


async def wifi_forget(host: str, *, signer: Signer | None = None) -> WifiStatus:
    return decode_wifi_status(await _request("DELETE", host, "/wifi", signer=signer))


def decode_service(info: AsyncServiceInfo) -> WifiFound | None:
    """A discovered strip from its mDNS record, or None if the record isn't resolved yet."""
    if info.server is None or info.port is None:
        return None
    # Relax on input: a foreign record's bytes needn't be UTF-8.
    txt = {k.decode(errors="replace"): v.decode(errors="replace") for k, v in info.properties.items() if v is not None}
    ports = txt.get(TXT_PORTS)
    return WifiFound(
        id=info.name.removesuffix("." + MDNS_SERVICE),
        host=f"{info.server.removesuffix('.')}:{info.port}",
        ports=int(ports) if ports and ports.isdigit() else None,
        security=txt.get(TXT_SECURITY),
        firmware=txt.get(TXT_FIRMWARE),
        name=txt.get(TXT_NAME),
        ip=next(iter(info.parsed_addresses()), None),
    )


async def discover(timeout: float = proto.SCAN_TIMEOUT_S) -> list[WifiFound]:
    """Strips announcing `_art-ac-strip._tcp` on the LAN."""
    names: set[str] = set()

    def on_change(zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange) -> None:
        if state_change is not ServiceStateChange.Removed:
            names.add(name)

    handlers: list[Callable[..., None]] = [on_change]
    async with AsyncZeroconf() as azc:
        browser = AsyncServiceBrowser(azc.zeroconf, MDNS_SERVICE, handlers=handlers)
        await asyncio.sleep(timeout)
        await browser.async_cancel()
        infos = [AsyncServiceInfo(MDNS_SERVICE, name) for name in sorted(names)]
        await asyncio.gather(*(i.async_request(azc.zeroconf, INFO_TIMEOUT_MS) for i in infos))
    found = (decode_service(i) for i in infos)
    return sorted((f for f in found if f is not None), key=lambda f: f.id)
