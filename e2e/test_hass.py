"""Home Assistant end to end: a live HA adds the strip — from its LAN announcement, or over its own Bluetooth
adapter, handing a Wi-Fi build its network — switches it, follows it, and removes it. The integration is this
checkout's (deployed first when E2E_HASS_SSH is set)."""

import asyncio
import os
import time

import aiohttp
import pytest
import pytest_asyncio

import wire as proto
from conftest import WIFI_PSK_ENV, WIFI_SSID_ENV
from harness import PAIRING_HOLD_MS, eventually, find, scan_adv_settings
from hass_client import DOMAIN, SSH_ENV, URL_ENV, Hass, deploy, refresh_ble_table, token
from wifi_client import WifiClient

HASS_TEST_TIMEOUT_S = 600     # an HA restart, a reboot to rediscover, the flow, and the round trips

pytestmark = [pytest.mark.hass, pytest.mark.timeout(HASS_TEST_TIMEOUT_S)]

DISCOVERY_TIMEOUT_S = 90.0    # a changed mDNS record → HA's zeroconf flow, over several rounds
NUDGE_S = 5.0                 # per round: HA hears the update and starts its flow
FOLLOW_TIMEOUT_S = 15.0       # a change on one side showing on the other
POLL_S = 1.0
ZEROCONF = "zeroconf"
UNAVAILABLE = "unavailable"
ID_PREFIX = f"{proto.NAME_PREFIX}-"
WIFI_KEY_STEP = "wifi_key"
CREATED = "create_entry"
E2E_NAME = "e2e"


@pytest.fixture(scope="session")
def hass_target() -> tuple[str, str]:
    url, access_token = os.environ.get(URL_ENV), token()
    if not url or not access_token:
        pytest.skip(f"set {URL_ENV} and a token to run the Home Assistant tests")
    if ssh_host := os.environ.get(SSH_ENV):
        deploy(ssh_host)
    return url, access_token


@pytest_asyncio.fixture
async def hass(hass_target):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        client = Hass(session, *hass_target)
        await client.wait_up()
        yield client


async def _remove_entries(hass: Hass, device_id: str) -> None:
    for entry in await hass.entries():
        if _same_strip(entry.get("unique_id"), device_id) or device_id in entry["title"]:
            await hass.remove_entry(entry["entry_id"])


def _same_strip(unique_id: str | None, device_id: str) -> bool:
    """A flow's unique id names the strip by its id (LAN) or its BLE address, whose last 3 bytes the id ends with."""
    return bool(unique_id) and unique_id.replace(":", "").lower().endswith(device_id.removeprefix(ID_PREFIX))


async def _zeroconf_flow(hass: Hass, wifi: WifiClient, device_id: str) -> str:
    """HA's flow for the strip's LAN announcement. Each round renames the strip: HA's zeroconf acts only on a new
    or changed record, and the TXT `name` changes."""
    async def nudge() -> str | None:
        flows = await hass.flows()
        if flow_id := next((f.flow_id for f in flows if f.source == ZEROCONF and f.unique_id == device_id), None):
            return flow_id
        assert wifi.write("PUT", "/v1/name", {"name": f"{E2E_NAME} {time.monotonic_ns()}"}).status == 200
        await asyncio.sleep(NUDGE_S)
        return None

    return await eventually(nudge, f"HA to discover {device_id}", DISCOVERY_TIMEOUT_S)


async def _outlet(hass: Hass, title: str, port: int) -> str:
    """Its entity id once it's live; a registry leftover reads `unavailable` until the entry is set up."""
    async def entity():
        live = {s["attributes"].get("friendly_name"): s["entity_id"] for s in await hass.states()
                if s["state"] != UNAVAILABLE}
        return live.get(f"{title} Outlet {port + 1}")
    return await eventually(entity, f"{title}'s outlet {port + 1} entity", FOLLOW_TIMEOUT_S)


@pytest.mark.wifi
async def test_hass_adds_switches_follows_and_removes(hass: Hass, wifi: WifiClient):
    device_id = wifi.get("/v1/info").json()["id"]
    await _remove_entries(hass, device_id)
    flow_id = await _zeroconf_flow(hass, wifi, device_id)
    result = await hass.step(flow_id, {})
    if result.get("step_id") == WIFI_KEY_STEP:   # hmac: HA enrolls its own key in a button window
        wifi.write("POST", "/v1/debug", {"command": f"button {PAIRING_HOLD_MS}"})
        await asyncio.sleep(PAIRING_HOLD_MS / 1000 + POLL_S)
        result = await hass.step(flow_id, {"key": ""})
    assert result["type"] == CREATED, result
    entry_id = result["result"]["entry_id"]
    try:
        switch = await _outlet(hass, result["title"], 0)
        await hass.service("switch", "turn_on", entity_id=switch)
        await eventually(lambda: _wifi_port(wifi, 0, True), "HA's turn_on to reach the strip", FOLLOW_TIMEOUT_S)
        if wifi.secret is not None:
            wifi.sync_counter()   # HA's signed writes spent counters
        assert wifi.write("PUT", "/v1/ports", {"on": [False] * len(wifi.get("/v1/ports").json()["on"])}).status == 200
        await eventually(lambda: _state_is(hass, switch, "off"), "HA to follow a change made on the strip", FOLLOW_TIMEOUT_S)
    finally:
        await hass.remove_entry(entry_id)
        wifi.write("PUT", "/v1/name", {"name": None})
    assert all(e["entry_id"] != entry_id for e in await hass.entries())


async def _wifi_port(wifi: WifiClient, port: int, on: bool) -> bool:
    return wifi.get("/v1/ports").json()["on"][port] == on


async def _state_is(hass: Hass, entity_id: str, state: str) -> bool:
    return (await hass.state(entity_id))["state"] == state


BLE_KEY_STEP, BOND_STEP = "key", "confirm"   # the hmac and bonded branches of HA's Bluetooth setup
WIFI_NETWORK_STEP = "wifi_network"


async def _add_over_bluetooth(hass: Hass, device_id: str) -> tuple[str, dict]:
    """Add Integration, as a user would: HA lists the strips its adapter hears; pick this one. A pending flow for
    the strip hides it from the list, and HA's Bluetooth discovery keeps starting one, so each round clears
    them first. (flow id, the step HA answers with)."""
    async def listed() -> tuple[str, str] | None:
        for flow in await hass.flows():
            if _same_strip(flow.unique_id, device_id):
                await hass.abort_flow(flow.flow_id)
        form = await hass.call("POST", "/api/config/config_entries/flow", {"handler": DOMAIN})
        heard = {label: address for field in form.get("data_schema", []) for address, label in field.get("options", [])}
        if device_id in heard:
            return form["flow_id"], heard[device_id]
        if form.get("flow_id"):
            await hass.abort_flow(form["flow_id"])
        await asyncio.sleep(NUDGE_S)
        return None

    flow_id, address = await eventually(listed, f"HA's adapter to hear {device_id}", DISCOVERY_TIMEOUT_S)
    return flow_id, await hass.step(flow_id, {"address": address})


async def test_hass_over_bluetooth(hass: Hass, strip, strip_addr):
    """HA's own adapter adds the strip — bonding with its agent, or enrolling a key, as the build asks — then
    switches it, and follows a change made from here."""
    settings = await scan_adv_settings(strip_addr)
    if settings is None or settings & proto.ADV_SETTINGS_WIFI:
        pytest.skip("a Wi-Fi build: test_hass_sets_up_wifi_over_bluetooth adds it" if settings else "advert not observed")
    device_id = (await find(strip_addr)).name
    await _remove_entries(hass, device_id)
    if ssh_host := os.environ.get(SSH_ENV):   # the build under test is fresh: so must be what HA's BlueZ holds
        vendor = [c for s in strip.client.services for c in s.characteristics if c.uuid.startswith(proto.UUID_VENDOR_PREFIX)]
        refresh_ble_table(ssh_host, device_id, len(vendor))
    flow_id, result = await _add_over_bluetooth(hass, device_id)
    result = await _pair(hass, strip, flow_id, result)
    assert result["type"] == CREATED, result
    entry_id = result["result"]["entry_id"]
    try:
        switch = await _outlet(hass, result["title"], 0)
        await hass.service("switch", "turn_on", entity_id=switch)
        await eventually(lambda: _ble_port(strip, 0), "HA's turn_on to reach the strip", FOLLOW_TIMEOUT_S)
        await strip.set_mask(0)
        await eventually(lambda: _state_is(hass, switch, "off"), "HA to follow a change made over BLE", FOLLOW_TIMEOUT_S)
    finally:
        await hass.remove_entry(entry_id)


async def _pair(hass: Hass, strip, flow_id: str, result: dict) -> dict:
    """hmac enrolls, bonded pairs: both need the window."""
    if result.get("step_id") not in (BLE_KEY_STEP, BOND_STEP):
        return result
    await strip.debug.open_window()
    return await hass.step(flow_id, {"key": ""} if result["step_id"] == BLE_KEY_STEP else {})


@pytest.mark.wifi
async def test_hass_sets_up_wifi_over_bluetooth(hass: Hass, strip, strip_addr, wifi: WifiClient):
    """A Wi-Fi build off any network: HA's adapter pairs it as the build asks, hands it the bench network over
    BLE, and adds it over the LAN — no CLI. Then it switches it."""
    device_id = wifi.get("/v1/info").json()["id"]
    await _remove_entries(hass, device_id)
    assert wifi.write("DELETE", "/v1/wifi").status == 200
    await eventually(lambda: _off_network(strip), "the strip to leave the network", FOLLOW_TIMEOUT_S)
    if ssh_host := os.environ.get(SSH_ENV):
        vendor = [c for s in strip.client.services for c in s.characteristics if c.uuid.startswith(proto.UUID_VENDOR_PREFIX)]
        refresh_ble_table(ssh_host, device_id, len(vendor))
    flow_id, result = await _add_over_bluetooth(hass, device_id)
    result = await _pair(hass, strip, flow_id, result)
    assert result.get("step_id") == WIFI_NETWORK_STEP, result
    network = {"ssid": os.environ[WIFI_SSID_ENV], "password": os.environ[WIFI_PSK_ENV]}
    result = await hass.step(flow_id, network)
    if result.get("step_id") == WIFI_KEY_STEP:     # a bonded BLE with an hmac LAN: the LAN needs its own key
        await strip.debug.open_window()
        result = await hass.step(flow_id, {"key": ""})
    assert result["type"] == CREATED, result
    entry_id = result["result"]["entry_id"]
    try:
        switch = await _outlet(hass, result["title"], 0)
        await hass.service("switch", "turn_on", entity_id=switch)
        await eventually(lambda: _ble_port(strip, 0), "HA's turn_on over the LAN to reach the strip", FOLLOW_TIMEOUT_S)
        await strip.set_mask(0)
    finally:
        await hass.remove_entry(entry_id)


async def _off_network(strip) -> bool:
    _, state, _, _ = await strip.read_wifi()
    return state != proto.WIFI_CONNECTED


async def _ble_port(strip, port: int) -> bool:
    return proto.port_states(await strip.read_status())[port]
