"""LAN client against a local stand-in for the strip's REST API, and mDNS decoding with zeroconf faked."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import AsyncIterator

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from zeroconf import ServiceStateChange

from art_ac_strip_cli import protocol as proto, strip as strip_mod, wifi_client

STATUS = {
    "mode": "none",
    "state": "joining",
    "setup": True,
    "window": True,
    "ssid": "home",
    "ip": None,
    "clients": 0,
    "rssi": None,
    "error": None,
}
INFO = {"version": 1, "ports": 6, "id": "art-ac-strip-a1b2c3", "firmware": "1.2.3", "security": "open", "new": 1}


P = proto.PortPowerOnPolicy
END = None  # pushed into the event queue: the strip closes the stream


class Strip:
    def __init__(self) -> None:
        self.joins: list[object] = []
        self.network_in_range = True
        self.on = [False] * 6
        self.policy: dict[str, object] = {"system": "last", "ports": ["inherit"] * 6}
        self.writes: list[tuple[str, str, object]] = []
        self.events: asyncio.Queue[str | bytes | None] = asyncio.Queue()
        self.events_status = 200
        self.stream_query: dict[str, str] = {}
        self.on_setup_network = False
        self.images: list[bytes] = []
        self.digests: list[str | None] = []
        self.reboots = 0
        self.ota_error: tuple[int, str] | None = None
        self.secret: bytes | None = None  # set: writes must be signed with it
        self.counter = 0
        self.enrolled: list[str] = []
        self.name: str | None = None
        self.refuse_name = False  # answer PUT /v1/name with a storage failure

    @web.middleware
    async def verify(self, request: web.Request, handler):
        if self.secret is None or request.method == "GET" or request.path == "/v1/auth/secrets":
            return await handler(request)
        body = await request.read()
        payload = hashlib.sha256(body).digest() if request.path == "/v1/ota" else body
        counter = request.headers.get(wifi_client.COUNTER_HEADER, "")
        if request.path == "/v1/ota" and request.headers.get(wifi_client.DIGEST_HEADER) != payload.hex():
            return web.json_response({"error": "bad_image", "detail": None}, status=400)
        key = wifi_client.derive_wifi_key(self.secret)
        expected = wifi_client.sign_request(key, request.method, request.path, int(counter or 0), payload)
        if not counter or request.headers.get(wifi_client.SIGNATURE_HEADER) != expected:
            return web.json_response({"error": "bad_signature", "detail": None}, status=401)
        if int(counter) <= self.counter:
            return web.json_response({"error": "stale_counter", "detail": None}, status=409)
        self.counter = int(counter)
        return await handler(request)

    async def get_counter(self, request: web.Request) -> web.Response:
        return web.json_response({"counter": str(self.counter)})

    async def post_secret(self, request: web.Request) -> web.Response:
        self.enrolled.append((await request.json())["secret"])
        return web.json_response({"enrolled": True})

    async def ota(self, request: web.Request) -> web.Response:
        if self.ota_error:
            status, code = self.ota_error
            return web.json_response({"error": code, "detail": None}, status=status)
        assert request.content_length is not None  # the strip can't take a chunked body
        self.images.append(await request.read())
        self.digests.append(request.headers.get(wifi_client.DIGEST_HEADER))
        return web.json_response({"staged": True})

    async def reboot(self, request: web.Request) -> web.Response:
        self.reboots += 1
        return web.json_response({"rebooting": True})

    async def get_ports(self, request: web.Request) -> web.Response:
        if self.on_setup_network:
            return web.json_response({"error": "setup_network", "detail": None}, status=403)
        return web.json_response({"on": self.on})

    async def put_ports(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.writes.append(("PUT", request.path, body))
        self.on = body["on"]
        return web.json_response({"on": self.on})

    async def put_port(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.writes.append(("PUT", request.path, body))
        self.on[int(request.match_info["n"])] = body["on"]
        return web.json_response({"on": self.on})

    async def toggle(self, request: web.Request) -> web.Response:
        self.writes.append(("POST", request.path, None))
        n = int(request.match_info["n"])
        self.on[n] = not self.on[n]
        return web.json_response({"on": self.on})

    async def get_policy(self, request: web.Request) -> web.Response:
        return web.json_response(self.policy)

    async def put_policy(self, request: web.Request) -> web.Response:
        self.policy = await request.json()
        self.writes.append(("PUT", request.path, self.policy))
        return web.json_response(self.policy)

    async def stream(self, request: web.Request) -> web.StreamResponse:
        if self.events_status != 200:
            return web.json_response({"error": "too_many_streams", "detail": None}, status=self.events_status)
        self.stream_query = dict(request.query)
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(f"event: ports\ndata: {json.dumps({'on': self.on})}\n\n".encode())
        await resp.write(f"event: policy\ndata: {json.dumps(self.policy)}\n\n".encode())
        while (chunk := await self.events.get()) is not None:  # END
            await resp.write(chunk if isinstance(chunk, bytes) else chunk.encode())
        return resp

    async def info(self, request: web.Request) -> web.Response:
        return web.json_response({**INFO, "name": self.name})

    async def put_name(self, request: web.Request) -> web.Response:
        body = await request.json()
        self.writes.append(("PUT", request.path, body))
        if self.refuse_name:
            return web.json_response({"error": "storage", "detail": None}, status=500)
        self.name = body["name"]
        return await self.info(request)

    async def get_wifi(self, request: web.Request) -> web.Response:
        return web.json_response(STATUS)

    async def put_wifi(self, request: web.Request) -> web.Response:
        self.joins.append(await request.json())
        if not self.network_in_range:
            return web.json_response({"error": "ssid_not_found", "detail": "no such network"}, status=404)
        return web.json_response(STATUS, status=202)

    async def delete_wifi(self, request: web.Request) -> web.Response:
        return web.Response(status=500, text="<html>oops</html>")


@pytest.fixture
async def strip() -> AsyncIterator[tuple[Strip, str]]:
    fake = Strip()
    app = web.Application(middlewares=[fake.verify])
    app.router.add_get("/v1/auth/counter", fake.get_counter)
    app.router.add_post("/v1/auth/secrets", fake.post_secret)
    app.router.add_get("/v1/info", fake.info)
    app.router.add_put("/v1/name", fake.put_name)
    app.router.add_get("/v1/wifi", fake.get_wifi)
    app.router.add_put("/v1/wifi", fake.put_wifi)
    app.router.add_delete("/v1/wifi", fake.delete_wifi)
    app.router.add_get("/v1/ports", fake.get_ports)
    app.router.add_put("/v1/ports", fake.put_ports)
    app.router.add_put("/v1/ports/{n}", fake.put_port)
    app.router.add_post("/v1/ports/{n}/toggle", fake.toggle)
    app.router.add_get("/v1/policy", fake.get_policy)
    app.router.add_put("/v1/policy", fake.put_policy)
    app.router.add_get("/v1/events", fake.stream)
    app.router.add_post("/v1/ota", fake.ota)
    app.router.add_post("/v1/reboot", fake.reboot)
    server = TestServer(app)
    await server.start_server()
    yield fake, f"{server.host}:{server.port}"
    await server.close()


async def test_get_info_ignores_unknown_fields(strip) -> None:
    _, host = strip
    info = await wifi_client.get_info(host)
    assert info == wifi_client.Info(1, 6, "art-ac-strip-a1b2c3", "1.2.3", "open", None)


async def test_wifi_status(strip) -> None:
    _, host = strip
    assert await wifi_client.wifi_status(host) == wifi_client.WifiStatus(
        "none", "joining", True, True, "home", None, 0, None, None
    )


async def test_wifi_station_and_ap_send_mode(strip) -> None:
    fake, host = strip
    st = await wifi_client.wifi_station(host, "home", "hunter22")
    assert st.state == "joining"
    await wifi_client.wifi_ap(host, "", "")
    assert fake.joins == [
        {"mode": "station", "ssid": "home", "psk": "hunter22"},
        {"mode": "ap", "ssid": "", "psk": ""},
    ]


async def test_wifi_station_raises_strip_error(strip) -> None:
    fake, host = strip
    fake.network_in_range = False
    with pytest.raises(wifi_client.WifiError) as e:
        await wifi_client.wifi_station(host, "home", "hunter22")
    assert e.value.code == "ssid_not_found"
    assert e.value.detail == "no such network"


async def test_non_json_error_names_the_status(strip) -> None:
    _, host = strip
    with pytest.raises(wifi_client.WifiError, match="http_500"):
        await wifi_client.wifi_forget(host)


@pytest.mark.parametrize(
    "body",
    [
        [],
        {**STATUS, "state": 1},
        {**STATUS, "setup": "yes"},
        {**STATUS, "window": None},
        {**STATUS, "rssi": True},  # bool isn't an int here
        {**STATUS, "clients": None},
        {k: v for k, v in STATUS.items() if k != "state"},
    ],
)
def test_decode_wifi_status_rejects_bad_types(body) -> None:
    with pytest.raises(wifi_client.WifiError, match="bad_response"):
        wifi_client.decode_wifi_status(json.loads(json.dumps(body)))


def test_decode_wifi_status_connected() -> None:
    body = {**STATUS, "state": "connected", "ip": "10.0.0.2", "rssi": -60}
    assert wifi_client.decode_wifi_status(body).rssi == -60


def test_decode_error_needs_error_string() -> None:
    assert wifi_client.decode_error({"error": 3}, 400).code == "http_400"
    assert wifi_client.decode_error(None, 404).code == "http_404"


class FakeInfo:
    def __init__(
        self,
        name: str,
        server: str | None,
        port: int | None,
        props: dict[bytes, bytes | None],
        addresses: tuple[str, ...] = (),
    ) -> None:
        self.name = name
        self.server = server
        self.addresses = addresses
        self.port = port
        self.properties = props
        self.requested = False

    def parsed_addresses(self) -> list[str]:
        return list(self.addresses)

    async def async_request(self, zc: object, timeout_ms: int) -> bool:
        self.requested = True
        return True


SERVICE = "art-ac-strip-a1b2c3." + wifi_client.MDNS_SERVICE
TXT = {b"v": b"1", b"n": b"6", b"sec": b"open", b"fw": b"1.2.3", b"flag": None}
NAME = "Grow lights"
HOSTNAME = "art-ac-strip-a1b2c3.local."


def test_decode_service() -> None:
    found = wifi_client.decode_service(FakeInfo(SERVICE, HOSTNAME, 80, TXT))
    assert found == wifi_client.WifiFound(
        "art-ac-strip-a1b2c3", "art-ac-strip-a1b2c3.local:80", 6, "open", "1.2.3", None
    )


def test_decode_service_keeps_the_ip_for_show() -> None:
    found = wifi_client.decode_service(FakeInfo(SERVICE, HOSTNAME, 80, TXT, ("192.168.1.10", "fe80::1")))
    assert found is not None
    assert (found.host, found.ip) == ("art-ac-strip-a1b2c3.local:80", "192.168.1.10")


def test_decode_service_reads_the_name() -> None:
    found = wifi_client.decode_service(FakeInfo(SERVICE, HOSTNAME, 80, {**TXT, b"name": NAME.encode()}))
    assert found is not None and found.name == NAME


def test_decode_service_survives_non_utf8_txt() -> None:
    found = wifi_client.decode_service(FakeInfo(SERVICE, HOSTNAME, 80, {**TXT, b"name": b"\xff"}))
    assert found is not None and found.name == "\ufffd"


def test_decode_service_tolerates_sparse_txt() -> None:
    found = wifi_client.decode_service(FakeInfo(SERVICE, HOSTNAME, 80, {b"n": b"six"}))
    assert found == wifi_client.WifiFound("art-ac-strip-a1b2c3", "art-ac-strip-a1b2c3.local:80", None, None, None, None)


@pytest.mark.parametrize(("server", "port"), [(None, 80), (HOSTNAME, None)])
def test_decode_service_unresolved(server, port) -> None:
    assert wifi_client.decode_service(FakeInfo(SERVICE, server, port, TXT)) is None


async def test_discover(monkeypatch) -> None:
    other = "art-ac-strip-000000." + wifi_client.MDNS_SERVICE
    gone = "art-ac-strip-ffffff." + wifi_client.MDNS_SERVICE
    infos = {
        SERVICE: FakeInfo(SERVICE, HOSTNAME, 80, TXT),
        other: FakeInfo(other, None, 80, TXT),  # never resolved: dropped
    }

    class FakeZeroconf:
        zeroconf = object()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

    class FakeBrowser:
        def __init__(self, zc, service, handlers) -> None:
            for name, change in (
                (SERVICE, ServiceStateChange.Added),
                (other, ServiceStateChange.Updated),
                (gone, ServiceStateChange.Removed),
            ):
                handlers[0](zeroconf=zc, service_type=service, name=name, state_change=change)

        async def async_cancel(self) -> None:
            return None

    monkeypatch.setattr(wifi_client, "AsyncZeroconf", FakeZeroconf)
    monkeypatch.setattr(wifi_client, "AsyncServiceBrowser", FakeBrowser)
    monkeypatch.setattr(wifi_client, "AsyncServiceInfo", lambda service, name: infos[name])
    found = await wifi_client.discover(0)
    assert [f.id for f in found] == ["art-ac-strip-a1b2c3"]
    assert all(i.requested for i in infos.values())


async def test_wifi_strip_reads(strip) -> None:
    fake, host = strip
    fake.on[1] = fake.on[5] = True
    async with wifi_client.connect(host) as wifi:
        assert wifi.port_count == 6
        assert await wifi.read_serial() == "art-ac-strip-a1b2c3"
        assert await wifi.read_status() == 0b100010
        policy = await wifi.read_policy()
        assert policy == proto.PowerOnPolicy([P.INHERIT] * 6, P.LAST)
        await wifi.ensure_controllable()


async def test_wifi_strip_writes(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        await wifi.set_port(2, True)
        await wifi.toggle(2)
        await wifi.set_mask(0b101)
        await wifi.all_on()
        await wifi.all_off()
    assert fake.writes == [
        ("PUT", "/v1/ports/2", {"on": True}),
        ("POST", "/v1/ports/2/toggle", None),
        ("PUT", "/v1/ports", {"on": [True, False, True, False, False, False]}),
        ("PUT", "/v1/ports", {"on": [True] * 6}),
        ("PUT", "/v1/ports", {"on": [False] * 6}),
    ]


async def test_wifi_strip_policy_edits_keep_the_rest(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        await strip_mod.set_port_policy(wifi, 3, P.ON)
        await strip_mod.set_system_policy(wifi, P.OFF)
    assert fake.policy == {"system": "off", "ports": ["inherit", "inherit", "inherit", "on", "inherit", "inherit"]}


async def test_wifi_strip_policy_rejects_bad_port_before_io(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(ValueError):
            await strip_mod.set_port_policy(wifi, 6, P.ON)
    assert fake.writes == []


async def test_wifi_strip_control_refused(strip) -> None:
    fake, host = strip
    fake.on_setup_network = True
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(wifi_client.WifiError) as e:
            await wifi.ensure_controllable()
    assert e.value.code == "setup_network"


async def test_wifi_strip_events(strip) -> None:
    fake, host = strip
    masks: list[int] = []
    policies: list[proto.PowerOnPolicy] = []
    async with wifi_client.connect(host) as wifi:
        await wifi.subscribe_status(masks.append)
        await wifi.subscribe_policy(policies.append)  # one stream serves both
        await fake.events.put(': keepalive\n\nevent: ports\ndata: {"on":[true,true,false,false,false,false]}\n\n')
        await fake.events.put('event: policy\ndata: {"system":"on","ports":["on","on","on","on","on","on"]}\n\n')
        await fake.events.put(END)
        await asyncio.wait_for(wifi.disconnected.wait(), 5)
    assert masks == [0, 0b11]
    assert policies[-1] == proto.PowerOnPolicy([P.ON] * 6, P.ON)


async def test_wifi_strip_logs(strip) -> None:
    fake, host = strip
    lines: list[str] = []
    async with wifi_client.connect(host) as wifi:
        await wifi.subscribe_logs(lines.append)
        await wifi.subscribe_status(lambda _mask: None)  # rides the same stream
        await fake.events.put("event: log\ndata: I (12) boot\ndata: W (13) wifi: retry\n\n")
        await fake.events.put(END)
        await asyncio.wait_for(wifi.disconnected.wait(), 5)
    assert fake.stream_query == {"include": "log"}
    assert lines == ["I (12) boot\n", "W (13) wifi: retry\n"]


async def test_wifi_strip_garbled_event_ends_the_stream(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        await wifi.subscribe_status(lambda _mask: None)
        await fake.events.put('event: ports\ndata: {"on":[1]}\n\n')
        await asyncio.wait_for(wifi.disconnected.wait(), 5)
    assert wifi.link_error is not None  # told apart from a plain close


async def test_wifi_strip_closed_stream_has_no_error(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        await wifi.subscribe_status(lambda _mask: None)
        await fake.events.put(END)
        await asyncio.wait_for(wifi.disconnected.wait(), 5)
    assert wifi.link_error is None


async def test_wifi_strip_stream_refused(strip) -> None:
    fake, host = strip
    fake.events_status = 503
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(wifi_client.WifiError) as e:
            await wifi.subscribe_status(lambda _mask: None)
    assert e.value.code == "too_many_streams"


async def test_wifi_strip_close_stops_an_open_stream(strip) -> None:
    _, host = strip

    async def session() -> None:
        async with wifi_client.connect(host) as wifi:
            await wifi.subscribe_policy(lambda _p: None)  # the strip never ends this stream

    await asyncio.wait_for(session(), 5)


@pytest.mark.parametrize(
    "body",
    [
        {"on": [True] * 5},
        {"on": [1, 0, 0, 0, 0, 0]},
        {"on": "yes"},
        {"system": "last_state", "ports": ["on"] * 6},
        {"system": "on", "ports": ["On"] * 6},
        {"system": "on", "ports": ["on"] * 7},
    ],
)
def test_decoders_reject_bad_bodies(body) -> None:
    with pytest.raises(wifi_client.WifiError):
        if "on" in body:
            wifi_client.decode_ports(body, 6)
        else:
            wifi_client.decode_policy(body, 6)


async def test_wifi_strip_update_firmware(strip, tmp_path) -> None:
    fake, host = strip
    image = tmp_path / "fw.bin"
    image.write_bytes(bytes(range(256)) * 40)
    async with wifi_client.connect(host) as wifi:
        await wifi.update_firmware(str(image))
    assert fake.images == [image.read_bytes()]
    assert fake.reboots == 1


async def test_wifi_strip_update_firmware_refused_does_not_reboot(strip, tmp_path) -> None:
    fake, host = strip
    fake.ota_error = (409, "ota_busy")
    image = tmp_path / "fw.bin"
    image.write_bytes(b"x")
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(wifi_client.WifiError) as e:
            await wifi.update_firmware(str(image))
    assert e.value.code == "ota_busy"
    assert fake.reboots == 0


SECRET = b"\x42" * 32
WIFI_KEY_HEX = "a2989d994b8e22ab29b2e73c2a963640011c540284e0592732531b4115b7d9d2"  # HMAC-SHA256(SECRET, label)


def test_wifi_key_is_derived_from_the_secret() -> None:
    assert wifi_client.derive_wifi_key(SECRET).hex() == WIFI_KEY_HEX


def test_sign_request_matches_the_documented_layout() -> None:
    key = wifi_client.derive_wifi_key(SECRET)
    expected = hmac.new(key, b'PUT\n/v1/ports/0\n7\n{"on":true}', hashlib.sha256).digest()[:16].hex()
    assert wifi_client.sign_request(key, "PUT", "/v1/ports/0", 7, b'{"on":true}') == expected


async def test_signed_writes_count_up_from_the_strip(strip, tmp_path) -> None:
    fake, host = strip
    fake.secret, fake.counter = SECRET, 41
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(wifi_client.WifiError, match="bad_signature"):
            await wifi.set_port(0, True)  # no secret yet
        wifi.use_secret(SECRET)
        await wifi.set_port(0, True)
        await wifi.toggle(1)
        image = tmp_path / "fw.bin"
        image.write_bytes(b"\xe9" * 4096)
        await wifi.update_firmware(str(image))  # signs the image digest, then the reboot
    assert fake.counter == 45
    assert fake.on[:2] == [True, True]
    assert fake.reboots == 1


async def test_stale_counter_resyncs_once(strip) -> None:
    fake, host = strip
    fake.secret = SECRET
    async with wifi_client.connect(host) as wifi:
        wifi.use_secret(SECRET)
        await wifi.set_port(0, True)
        fake.counter = 100  # another client spent counters meanwhile
        await wifi.set_port(1, True)
        assert fake.counter == 101
        fake.secret = b"\x00" * 32  # a refusal that isn't about the counter isn't retried
        with pytest.raises(wifi_client.WifiError, match="bad_signature"):
            await wifi.set_port(2, True)


async def test_wifi_signs_and_enrolls(strip) -> None:
    fake, host = strip
    fake.secret = SECRET
    await wifi_client.wifi_ap(host, "", "", signer=wifi_client.Signer(SECRET))
    with pytest.raises(wifi_client.WifiError, match="http_500"):  # signed through to this fake's broken DELETE
        await wifi_client.wifi_forget(host, signer=wifi_client.Signer(SECRET))
    assert fake.counter == 2
    fake.secret = None
    await wifi_client.wifi_station(host, "home", "hunter22", enroll=SECRET)
    assert fake.joins[-1] == {"mode": "station", "ssid": "home", "psk": "hunter22", "secret": SECRET.hex()}


async def test_enroll(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        await wifi.enroll(SECRET)
    assert fake.enrolled == [SECRET.hex()]


@pytest.mark.parametrize("body", [{"counter": 5}, {"counter": "-5"}, {"counter": "1e3"}, {"counter": "\u00b2"}, {}])
def test_decode_counter_rejects(body) -> None:
    with pytest.raises(wifi_client.WifiError):
        wifi_client.decode_counter(body)


async def test_concurrent_signed_writes_take_turns(strip) -> None:
    fake, host = strip
    fake.secret, fake.counter = SECRET, 7
    async with wifi_client.connect(host) as wifi:
        wifi.use_secret(SECRET)
        await asyncio.gather(*(wifi.set_port(n, True) for n in range(6)))
    assert fake.counter == 13
    assert fake.on == [True] * 6


async def test_signed_upload_names_its_digest(strip, tmp_path) -> None:
    fake, host = strip
    fake.secret = SECRET
    image = tmp_path / "fw.bin"
    image.write_bytes(b"\xe9" * 64)
    async with wifi_client.connect(host) as wifi:
        wifi.use_secret(SECRET)
        await wifi.update_firmware(str(image))
    assert fake.digests == [hashlib.sha256(image.read_bytes()).hexdigest()]


async def test_unsigned_upload_sends_no_digest(strip, tmp_path) -> None:
    fake, host = strip
    image = tmp_path / "fw.bin"
    image.write_bytes(b"\xe9" * 64)
    async with wifi_client.connect(host) as wifi:
        await wifi.update_firmware(str(image))
    assert fake.digests == [None]


@pytest.mark.parametrize("version", [0, 2])
def test_decode_info_rejects_other_api_versions(version) -> None:
    with pytest.raises(wifi_client.WifiError, match="unsupported_version"):
        wifi_client.decode_info({**INFO, "version": version})


async def test_log_stream_survives_a_split_character(strip) -> None:
    fake, host = strip
    lines: list[str] = []
    async with wifi_client.connect(host) as wifi:
        await wifi.subscribe_logs(lines.append)
        await fake.events.put(b"event: log\ndata: caf\xc3\n\n")
        await fake.events.put(END)
        await asyncio.wait_for(wifi.disconnected.wait(), 5)
    assert lines == ["caf\N{REPLACEMENT CHARACTER}\n"]


async def test_wifi_strip_name_set_read_clear(strip) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        assert await wifi.read_name() is None
        await wifi.set_name(NAME)
        assert wifi.info.name == NAME
        fake.name = "Desk"  # renamed by another client
        assert await wifi.read_name() == "Desk"
        await wifi.set_name(None)
        assert await wifi.read_name() is None
    assert [w[2] for w in fake.writes] == [{"name": NAME}, {"name": None}]


@pytest.mark.parametrize("name", ["", "x" * 33, "tab\there", "del\x7f", "c1\x85"])
async def test_wifi_strip_rejects_bad_names_before_sending(strip, name) -> None:
    fake, host = strip
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(ValueError, match="name"):
            await wifi.set_name(name)
    assert fake.writes == []


async def test_wifi_strip_name_refused(strip) -> None:
    fake, host = strip
    fake.refuse_name = True
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(wifi_client.WifiError, match="storage"):
            await wifi.set_name(NAME)
        assert wifi.info.name is None


async def test_wifi_strip_signs_the_name(strip) -> None:
    fake, host = strip
    fake.secret, fake.counter = SECRET, 7
    async with wifi_client.connect(host) as wifi:
        with pytest.raises(wifi_client.WifiError, match="bad_signature"):
            await wifi.set_name(NAME)
        wifi.use_secret(SECRET)
        await wifi.set_name(NAME)
        await wifi.set_name(None)
    assert fake.counter == 9
    assert fake.name is None


async def test_wifi_strip_reads_and_joins_signed(strip) -> None:
    fake, host = strip
    fake.secret, fake.counter = SECRET, 3
    async with wifi_client.connect(host) as wifi:
        assert await wifi.read_wifi() == proto.WifiLink("none", "joining", None, None)
        with pytest.raises(wifi_client.WifiError, match="bad_signature"):
            await wifi.join_wifi("home", "hunter22")
        wifi.use_secret(SECRET)
        await wifi.join_wifi("home", "hunter22")
    assert fake.joins == [{"mode": "station", "ssid": "home", "psk": "hunter22"}]
    assert fake.counter == 4
