"""LAN: the REST API of a Wi-Fi build, cross-checked against BLE where both radios see the same state."""

import json
import os
import time
from pathlib import Path

import pytest
from bleak.exc import BleakGATTProtocolError, BleakGATTProtocolErrorCode

import wire as proto
from conftest import FIRMWARE_IMAGE_ENV, WIFI_SSID_ENV
from harness import PAIRING_HOLD_MS, eventually
from wifi_client import WifiClient

pytestmark = pytest.mark.wifi

ALL_OFF = [False] * proto.PORTS_COUNT
DEFAULT_POLICY = {"system": "off", "ports": ["inherit"] * proto.PORTS_COUNT}
SHORT_PRESS_MS = 100
STREAM_CAP = 3            # CONFIG_APP_REST_MAX_STREAMS default
SETTLE_S = 1.0            # a debug command runs ACTION_DELAY_MS (500 ms) after its reply
REBOOT_S = 15.0
BODY_LIMIT = 256 + 16 * proto.PORTS_COUNT
OTA_TEST_TIMEOUT_S = 240     # a 1+ MB upload, then a reboot
REJOIN_S = 60.0           # a failed trial, then the saved network back: scan, associate, DHCP


def ports(wifi: WifiClient, on: list[bool]) -> dict:
    r = wifi.write("PUT", "/v1/ports", {"on": on})
    assert r.status == 200, r
    return r.json()


def debug(wifi: WifiClient, command: str) -> int:
    return wifi.write("POST", "/v1/debug", {"command": command}).status


def wifi_status(wifi: WifiClient) -> dict:
    return wifi.get("/v1/wifi").json()


def first(stream, kind: str) -> dict:
    return json.loads(next(data for event, data in stream if event == kind))


def test_info_matches_ble(wifi: WifiClient):
    info = wifi.get("/v1/info").json()
    assert info["version"] == proto.CONTRACT_VERSION
    assert info["ports"] == proto.PORTS_COUNT
    assert info["id"].startswith(proto.NAME_PREFIX)
    assert info["security"] in {"open", "hmac"}


async def test_control_reaches_both_radios(wifi: WifiClient, strip):
    ports(wifi, ALL_OFF)
    assert wifi.write("PUT", "/v1/ports/1", {"on": True}).json()["on"][1] is True
    assert wifi.write("POST", "/v1/ports/4/toggle").json()["on"][4] is True
    assert await strip.read_status() == 0b010010
    await strip.set_port(0, True)
    assert wifi.get("/v1/ports").json()["on"][:2] == [True, True]
    ports(wifi, ALL_OFF)


async def test_name_shared_across_radios(wifi: WifiClient, strip):
    try:
        info = wifi.write("PUT", "/v1/name", {"name": "Grow lights"}).json()
        assert (info["name"], info["id"]) == ("Grow lights", wifi.get("/v1/info").json()["id"])
        assert await strip.read_name() == "Grow lights"
        await strip.write_name("Desk")
        assert wifi.get("/v1/info").json()["name"] == "Desk"
    finally:
        wifi.write("PUT", "/v1/name", {"name": None})
    assert wifi.get("/v1/info").json()["name"] is None
    assert await strip.read_name() is None


@pytest.mark.parametrize("doc", [{"name": ""}, {"name": "a\u0007b"}, {"name": "a\u0000b"}, {"name": "a\u200bb"}, {"name": "x" * 33}, {}])
def test_bad_name_rejected(wifi: WifiClient, doc):
    r = wifi.write("PUT", "/v1/name", doc)
    assert (r.status, r.error) == (400, "bad_request")


def test_policy_round_trip(wifi: WifiClient):
    policy = {"system": "last", "ports": ["on", "inherit", "off", "last", "inherit", "inherit"]}
    try:
        assert wifi.write("PUT", "/v1/policy", policy).json() == policy
        assert wifi.get("/v1/policy").json() == policy
    finally:
        wifi.write("PUT", "/v1/policy", DEFAULT_POLICY)


@pytest.mark.parametrize(("method", "path", "doc", "status", "error"), [
    ("PUT", f"/v1/ports/{proto.PORTS_COUNT}", {"on": True}, 404, "no_such_port"),
    ("POST", "/v1/ports/x/toggle", None, 404, "no_such_port"),
    ("PUT", "/v1/ports", {"on": [True]}, 400, "bad_request"),
    ("PUT", "/v1/ports/0", {"on": 1}, 400, "bad_request"),
    ("PUT", "/v1/policy", {"system": "inherit", "ports": ["off"] * proto.PORTS_COUNT}, 400, "bad_request"),
    ("PUT", "/v1/wifi", {"mode": "station", "ssid": "x", "psk": "short"}, 400, "bad_request"),
    ("POST", "/v1/debug", {"command": "button 0"}, 400, "bad_request"),
    ("DELETE", "/v1/info", None, 405, None),
    ("GET", "/v1/nothing", None, 404, None),
])
def test_rejects(wifi: WifiClient, method, path, doc, status, error):
    r = wifi.write(method, path, doc)
    assert (r.status, r.error) == (status, error), r


def test_oversized_body_rejected(wifi: WifiClient):
    body = b" " * BODY_LIMIT
    r = wifi.request("PUT", "/v1/ports", body, wifi.sign("PUT", "/v1/ports", body) if wifi.secret else None)
    assert (r.status, r.error) == (413, "too_large")


async def test_events_snapshot_then_ble_change(wifi: WifiClient, strip):
    ports(wifi, ALL_OFF)
    with wifi.events() as stream:
        assert first(stream, "ports") == {"on": ALL_OFF}
        assert "system" in first(stream, "policy")
        await strip.set_port(2, True)
        assert first(stream, "ports")["on"][2] is True
    ports(wifi, ALL_OFF)


def test_events_debug_and_log(wifi: WifiClient):
    with wifi.events("?include=debug,log") as stream:
        kinds = {event for event, _ in (next(stream) for _ in range(8))}
    assert {"ports", "policy", "debug", "log"} <= kinds


def test_stream_cap(wifi: WifiClient):
    with wifi.events() as a, wifi.events() as b, wifi.events() as c:
        for s in (a, b, c):
            next(s)
        r = wifi.get("/v1/events")
        assert (r.status, r.error) == (503, "too_many_streams")
    with wifi.events() as d:                      # a closed stream frees its slot
        assert next(d)[0] == "ports"


@pytest.mark.slow
def test_window_raises_setup_network_and_short_press_closes(wifi: WifiClient):
    assert wifi_status(wifi)["window"] is False
    assert debug(wifi, f"button {PAIRING_HOLD_MS}") == 200
    time.sleep(PAIRING_HOLD_MS / 1000 + SETTLE_S)
    status = wifi_status(wifi)
    assert (status["state"], status["setup"], status["window"]) == ("connected", True, True)
    assert wifi.get("/v1/debug").json() == {"led": "BREATHE", "window": "open"}
    assert debug(wifi, f"button {SHORT_PRESS_MS}") == 200
    time.sleep(SETTLE_S)
    status = wifi_status(wifi)
    assert (status["setup"], status["window"]) == (False, False)


@pytest.mark.slow
async def test_ble_reports_its_wifi_link(wifi: WifiClient, strip):
    mode, state, error, ip = await strip.read_wifi()
    assert (mode, state, error, ip) == (proto.WIFI_STATION, proto.WIFI_CONNECTED, 0, wifi.host)


async def test_ble_join_of_an_absent_network_keeps_the_link(wifi: WifiClient, strip):
    await strip.join_wifi("e2e-no-such-net", "password123")
    async def rejoined() -> bool:
        return (await strip.read_wifi())[1:] == (proto.WIFI_CONNECTED, proto.WIFI_ERR_NO_AP, wifi.host)

    await eventually(rejoined, "rejoin after the failed trial", REJOIN_S)
    assert wifi_status(wifi)["error"] == "ssid_not_found"


@pytest.mark.parametrize("raw", [b"", b"\x09home", b"\x04homeshort", b"\x04ho\x00ehunter22"])
async def test_ble_bad_wifi_setup_refused(wifi: WifiClient, strip, raw):
    with pytest.raises(BleakGATTProtocolError) as refused:
        await strip.write_wifi(raw)
    assert refused.value.args[0] == BleakGATTProtocolErrorCode.WRITE_REQUEST_REJECTED
    assert wifi_status(wifi)["state"] == "connected"


def test_unknown_network_keeps_the_link(wifi: WifiClient):
    before = wifi_status(wifi)
    r = wifi.write("PUT", "/v1/wifi", {"mode": "station", "ssid": "e2e-no-such-net", "psk": "password123"})
    assert (r.status, r.error) == (404, "ssid_not_found")
    after = wifi_status(wifi)
    assert (after["state"], after["ssid"], after["ip"]) == ("connected", before["ssid"], before["ip"])


@pytest.mark.slow
async def test_wrong_password_keeps_the_link(wifi: WifiClient):
    """The bench network is in range, so the join is tried, fails, and the saved network comes back."""
    before = wifi_status(wifi)
    r = wifi.write("PUT", "/v1/wifi", {"mode": "station", "ssid": os.environ[WIFI_SSID_ENV], "psk": "e2e-wrong-psk"})
    assert r.status == 202, r

    async def rejoined() -> dict | None:
        try:
            status = wifi_status(wifi)
        except OSError:
            return None   # off the network mid-trial
        return status if status["state"] == "connected" and status["error"] else None

    after = await eventually(rejoined, "rejoin after the failed trial", REJOIN_S)
    assert (after["error"], after["ssid"], after["ip"]) == ("auth_failed", before["ssid"], before["ip"])


@pytest.mark.slow
@pytest.mark.timeout(OTA_TEST_TIMEOUT_S)
def test_ota_installs_and_boots(wifi: WifiClient):
    path = os.environ.get(FIRMWARE_IMAGE_ENV)
    if not path:
        pytest.skip(f"set {FIRMWARE_IMAGE_ENV} to the running build's image")
    firmware = wifi.get("/v1/info").json()["firmware"]
    r = wifi.ota(Path(path).read_bytes())
    assert (r.status, r.json()) == (200, {"staged": True}), r
    assert wifi.write("POST", "/v1/reboot").json() == {"rebooting": True}
    time.sleep(REBOOT_S)
    assert wifi.get("/v1/info").json()["firmware"] == firmware
    assert wifi_status(wifi)["state"] == "connected"


def test_ota_refuses_junk_and_runs_on(wifi: WifiClient):
    firmware = wifi.get("/v1/info").json()["firmware"]
    assert wifi.ota(b"").status == 413
    r = wifi.ota(b"\x00" * 4096)
    assert (r.status, r.error) == (400, "bad_image")
    assert wifi.get("/v1/info").json()["firmware"] == firmware


def test_hmac_unsigned_and_replayed_writes_refused(wifi: WifiClient):
    if wifi.secret is None:
        pytest.skip("Wi-Fi auth is open")
    stranger = WifiClient(wifi.host)
    r = stranger.write("PUT", "/v1/ports", {"on": ALL_OFF})
    assert (r.status, r.error) == (401, "bad_signature")
    ports(wifi, ALL_OFF)
    body = json.dumps({"on": ALL_OFF}, separators=(",", ":")).encode()
    stale = wifi.sign("PUT", "/v1/ports", body, counter=wifi.counter - 1)
    r = wifi.request("PUT", "/v1/ports", body, stale)
    assert (r.status, r.error) == (409, "stale_counter")
    r = wifi.write("POST", "/v1/auth/secrets", {"secret": "ab" * 32})
    assert (r.status, r.error) == (403, "window_closed")


def test_open_build_has_no_auth_routes(wifi: WifiClient):
    if wifi.secret is not None:
        pytest.skip("Wi-Fi auth is hmac")
    assert wifi.get("/v1/auth/counter").status == 404


@pytest.mark.slow
def test_debug_actions_one_at_a_time(wifi: WifiClient):
    assert debug(wifi, "reboot") == 200
    r = wifi.write("POST", "/v1/debug", {"command": "reboot"})
    assert (r.status, r.error) == (409, "action_pending")
    time.sleep(REBOOT_S)
    assert wifi_status(wifi)["state"] == "connected"


@pytest.mark.slow
def test_settings_and_link_survive_reboot(wifi: WifiClient):
    policy = {"system": "on", "ports": ["last"] + ["inherit"] * (proto.PORTS_COUNT - 1)}
    try:
        wifi.write("PUT", "/v1/policy", policy)
        wifi.write("PUT", "/v1/name", {"name": "Survivor"})
        assert wifi.write("POST", "/v1/reboot").json() == {"rebooting": True}
        time.sleep(REBOOT_S)
        assert wifi.get("/v1/policy").json() == policy
        assert wifi.get("/v1/info").json()["name"] == "Survivor"
        assert wifi_status(wifi)["state"] == "connected"
    finally:
        if wifi.secret:
            wifi.sync_counter()
        wifi.write("PUT", "/v1/policy", DEFAULT_POLICY)
        wifi.write("PUT", "/v1/name", {"name": None})
