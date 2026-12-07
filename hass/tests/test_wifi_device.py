"""WifiStripDevice against a local stand-in for the strip's REST API and event stream."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from collections.abc import AsyncIterator, Callable

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from homeassistant.exceptions import HomeAssistantError

from custom_components.art_ac_strip import wifi_device
from custom_components.art_ac_strip.strip import PowerOnPolicy, device_id_for_address
from custom_components.art_ac_strip.wifi_device import WifiError, WifiInfo, WifiStripDevice, async_read_info

DEVICE_ID = "art-ac-strip-a1b2c3"
END = None  # pushed into an event queue: the strip closes that stream


class FakeStrip:
    def __init__(self) -> None:
        self.on = [False] * 6
        self.policy: dict[str, object] = {"system": "last", "ports": ["inherit"] * 6}
        self.streams: list[asyncio.Queue[str | None]] = []
        self.refuse: tuple[int, str] | None = None
        self.secret: bytes | None = None  # set: writes must be signed with it
        self.counter = 0
        self.info: object = {"version": 1, "ports": 6, "id": DEVICE_ID, "firmware": "1.4.0", "security": "open"}

    def _refused(self) -> web.Response | None:
        if self.refuse is None:
            return None
        status, code = self.refuse
        return web.json_response({"error": code, "detail": None}, status=status)

    @web.middleware
    async def verify(self, request: web.Request, handler):
        if self.secret is None or request.method == "GET":
            return await handler(request)
        body = await request.read()
        counter = request.headers.get("X-Strip-Counter", "0")
        message = f"{request.method}\n{request.path}\n{counter}\n".encode() + body
        key = hmac.new(self.secret, b"art-ac-strip wifi", hashlib.sha256).digest()
        expected = hmac.new(key, message, hashlib.sha256).digest()[:16].hex()
        if request.headers.get("X-Strip-Signature") != expected:
            return web.json_response({"error": "bad_signature", "detail": None}, status=401)
        if int(counter) <= self.counter:
            return web.json_response({"error": "stale_counter", "detail": None}, status=409)
        self.counter = int(counter)
        return await handler(request)

    async def get_counter(self, request: web.Request) -> web.Response:
        return web.json_response({"counter": str(self.counter)})

    async def get_info(self, request: web.Request) -> web.Response:
        return web.json_response(self.info)

    async def put_port(self, request: web.Request) -> web.Response:
        if refused := self._refused():
            return refused
        self.on[int(request.match_info["n"])] = (await request.json())["on"]
        return web.json_response({"on": self.on})

    async def get_policy(self, request: web.Request) -> web.Response:
        return web.json_response(self.policy)

    async def put_policy(self, request: web.Request) -> web.Response:
        self.policy = await request.json()
        return web.json_response(self.policy)

    async def events(self, request: web.Request) -> web.StreamResponse:
        if refused := self._refused():
            return refused
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        self.streams.append(queue)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(f"event: ports\ndata: {json.dumps({'on': self.on})}\n\n".encode())
        await resp.write(f"event: policy\ndata: {json.dumps(self.policy)}\n\n".encode())
        while (chunk := await queue.get()) is not None:  # END
            await resp.write(chunk.encode())
        return resp


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
async def strip(monkeypatch, socket_enabled, session) -> AsyncIterator[tuple[FakeStrip, WifiStripDevice]]:
    monkeypatch.setattr(wifi_device, "WIFI_BACKOFF_MIN", 0)
    fake = FakeStrip()
    app = web.Application(middlewares=[fake.verify])
    app.router.add_get("/v1/auth/counter", fake.get_counter)
    app.router.add_get("/v1/info", fake.get_info)
    app.router.add_put("/v1/ports/{n}", fake.put_port)
    app.router.add_get("/v1/policy", fake.get_policy)
    app.router.add_put("/v1/policy", fake.put_policy)
    app.router.add_get("/v1/events", fake.events)
    server = TestServer(app)
    await server.start_server()
    yield fake, WifiStripDevice(session, f"{server.host}:{server.port}", DEVICE_ID, "Strip", 6)
    await server.close()


@pytest.fixture
async def follow() -> AsyncIterator[Callable[[WifiStripDevice], None]]:
    """Run a device's event loop for the test, as the config entry does."""
    tasks: list[asyncio.Task[None]] = []
    yield lambda device: tasks.append(asyncio.create_task(device.async_follow_events()))
    for task in tasks:
        task.cancel()


async def until(predicate, timeout: float = 5) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_identity(strip) -> None:
    _, device = strip
    assert device.address == DEVICE_ID
    assert device.device_info["identifiers"] == {("art_ac_strip", DEVICE_ID)}
    assert device.mask is None and device.policy is None  # unknown until the stream speaks


async def test_writes_apply_the_reply(strip) -> None:
    fake, device = strip
    changes: list[None] = []
    device.register_callback(lambda: changes.append(None))
    await device.set_port(2, True)
    assert fake.on[2] is True
    assert device.mask == 0b100
    await device.set_port_policy(1, 1)  # loads the policy first
    assert fake.policy == {"system": "last", "ports": ["inherit", "on", "inherit", "inherit", "inherit", "inherit"]}
    await device.set_system_policy(0)
    assert fake.policy["system"] == "off"
    assert device.policy == PowerOnPolicy(system=0, per_port=[3, 1, 3, 3, 3, 3])
    assert changes


async def test_concurrent_policy_changes_both_persist(strip) -> None:
    fake, device = strip
    await asyncio.gather(device.set_port_policy(0, 1), device.set_system_policy(0))
    assert fake.policy == {"system": "off", "ports": ["on"] + ["inherit"] * 5}


async def test_refused_write_raises(strip) -> None:
    fake, device = strip
    fake.refuse = (403, "setup_network")
    with pytest.raises(HomeAssistantError, match="setup_network"):
        await device.set_port(0, True)
    assert device.mask is None


async def test_unreachable_strip_raises(socket_enabled, session) -> None:
    gone = WifiStripDevice(session, "127.0.0.1:1", DEVICE_ID, "Strip", 6)
    with pytest.raises(HomeAssistantError, match=DEVICE_ID):
        await gone.set_port(0, True)


async def test_stream_drives_state_and_recovers(strip, follow, caplog) -> None:
    fake, device = strip
    follow(device)
    await until(lambda: device.policy is not None and device.mask == 0)
    await fake.streams[0].put('event: ports\ndata: {"on":[true,true,false,false,false,false]}\n\n: keepalive\n\n')
    await until(lambda: device.mask == 0b11)
    fake.on = [True] * 6
    with caplog.at_level(logging.INFO):
        await fake.streams[0].put(END)  # strip drops the stream
        await until(lambda: device.mask == 0b111111)  # reconnected; the snapshot catches up
    assert f"{DEVICE_ID}: event stream lost" in caplog.text
    assert f"{DEVICE_ID}: event stream restored" in caplog.text
    assert len(fake.streams) == 2


async def test_outage_is_unknown_and_warned_once(strip, follow, caplog) -> None:
    fake, device = strip
    fake.refuse = (503, "too_many_streams")
    with caplog.at_level(logging.INFO):
        follow(device)
        await asyncio.sleep(0.2)  # many refused retries at zero backoff
    assert device.mask is None
    assert caplog.text.count("event stream lost") == 1
    assert "event stream restored" not in caplog.text


async def test_garbled_event_drops_the_stream(strip, follow) -> None:
    fake, device = strip
    follow(device)
    await until(lambda: device.mask == 0)
    await fake.streams[0].put('event: ports\ndata: {"on":[1]}\n\n')
    await until(lambda: len(fake.streams) == 2)


@pytest.mark.parametrize(
    ("decode", "doc"),
    [
        (wifi_device.decode_mask, {"on": [True] * 5}),
        (wifi_device.decode_mask, {"on": [1, 0, 0, 0, 0, 0]}),
        (wifi_device.decode_mask, ["on"]),
        (wifi_device.decode_policy, {"system": "last_state", "ports": ["on"] * 6}),
        (wifi_device.decode_policy, {"system": "on", "ports": ["On"] * 6}),
        (wifi_device.decode_policy, {"system": "on"}),
    ],
)
def test_decoders_reject(decode, doc) -> None:
    with pytest.raises(WifiError):
        decode(doc, 6)


@pytest.mark.parametrize(
    ("fields", "name"),
    [
        ({}, None),  # firmware from before names
        ({"name": None}, None),
        ({"name": "Grow lights"}, "Grow lights"),
    ],
)
async def test_read_info(strip, session, fields, name) -> None:
    fake, device = strip
    fake.info = {"version": 1, "ports": 6, "id": DEVICE_ID, "security": "open"} | fields
    assert await async_read_info(session, device.host) == WifiInfo(port_count=6, name=name, security="open")


@pytest.mark.parametrize(
    "info",
    [
        {"version": 1, "ports": True, "security": "open"},
        {"version": 1, "ports": 6},
        {"ports": 6, "security": "open"},
        {"version": 2, "ports": 6, "security": "open"},
        {"version": True, "ports": 6, "security": "open"},
        {"version": 1, "ports": 6, "security": "open", "name": 7},
    ],
)
async def test_read_info_rejects(strip, session, info) -> None:
    fake, device = strip
    fake.info = info
    with pytest.raises(WifiError, match="info"):
        await async_read_info(session, device.host)


@pytest.mark.parametrize(
    ("address", "device_id"),
    [
        ("40:4C:CA:F4:E5:A2", "art-ac-strip-f4e5a2"),
        ("4A1B2C3D-0000-1111-2222-333344445555", None),  # macOS hands out UUIDs, not addresses
    ],
)
def test_device_id_for_address(address, device_id) -> None:
    assert device_id_for_address(address) == device_id


SECRET = b"\x42" * 32
WIFI_KEY_HEX = "a2989d994b8e22ab29b2e73c2a963640011c540284e0592732531b4115b7d9d2"  # HMAC-SHA256(SECRET, label)


def test_wifi_key_is_derived_from_the_secret() -> None:
    assert wifi_device.derive_wifi_key(SECRET).hex() == WIFI_KEY_HEX


async def test_concurrent_signed_writes_take_turns(strip, session) -> None:
    fake, device = strip
    fake.secret, fake.counter = SECRET, 7
    signed = WifiStripDevice(session, device.host, DEVICE_ID, "Strip", 6, SECRET)
    await asyncio.gather(*(signed.set_port(n, True) for n in range(6)))
    assert fake.counter == 13
    assert fake.on == [True] * 6


async def test_signed_writes_resync_a_stale_counter(strip, session) -> None:
    fake, device = strip
    fake.secret, fake.counter = SECRET, 7
    signed = WifiStripDevice(session, device.host, DEVICE_ID, "Strip", 6, SECRET)
    await signed.set_port(0, True)
    assert fake.counter == 8
    fake.counter = 50  # another client spent counters meanwhile
    await signed.set_system_policy(0)
    assert fake.counter == 51  # refused at 9, resynced, resent at 51
    assert fake.on[0] is True


async def test_unknown_key_asks_for_reauth(strip, session) -> None:
    fake, device = strip
    fake.secret = SECRET
    reauths: list[None] = []
    stranger = WifiStripDevice(session, device.host, DEVICE_ID, "Strip", 6, b"\x00" * 32)
    for refused in (device, stranger):  # no key at all, a key the strip doesn't know
        refused.on_auth_failed = lambda: reauths.append(None)
        with pytest.raises(HomeAssistantError, match="refused our key"):
            await refused.set_port(0, True)
    assert len(reauths) == 2


@pytest.mark.parametrize("doc", [{"counter": 5}, {"counter": "x"}, {"counter": "\u00b2"}, []])
def test_decode_counter_rejects(doc) -> None:
    with pytest.raises(WifiError):
        wifi_device.decode_counter(doc)
