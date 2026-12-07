"""LAN strips in Home Assistant: zeroconf discovery, one transport per strip, setup and unload."""

import json
import logging
from ipaddress import ip_address
from pathlib import Path
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest

from homeassistant.config_entries import (
    SOURCE_BLUETOOTH,
    SOURCE_IGNORE,
    SOURCE_REAUTH,
    SOURCE_ZEROCONF,
    ConfigEntryState,
)
from homeassistant.const import CONF_ADDRESS, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.art_ac_strip.const import CONF_DEVICE_ID, CONF_KEY, CONF_PORT_COUNT, DOMAIN
from custom_components.art_ac_strip.wifi_device import WifiError, WifiInfo
from tests.helpers import ADDRESS, NAME, service_info

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

HOST = "192.168.1.10:80"
FLOW = "custom_components.art_ac_strip.config_flow"
MANIFEST = Path(__file__).parents[1] / "custom_components" / DOMAIN / "manifest.json"
ZEROCONF_TYPE = json.loads(MANIFEST.read_text())["zeroconf"][0]


def zeroconf(ip: str = "192.168.1.10", name: str = NAME, txt: dict[str, str] | None = None) -> ZeroconfServiceInfo:
    return ZeroconfServiceInfo(
        ip_address=ip_address(ip),
        ip_addresses=[ip_address(ip)],
        port=80,
        hostname=f"{name}.local.",
        type=ZEROCONF_TYPE,
        name=f"{name}.{ZEROCONF_TYPE}",
        properties={"v": "1", "n": "6", "sec": "open", "fw": "1.4.0"} | (txt or {}),
    )


def wifi_entry(host: str = HOST) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=NAME,
        title=NAME,
        data={CONF_HOST: host, CONF_DEVICE_ID: NAME, CONF_PORT_COUNT: 4},
    )


def read_info(result: WifiInfo | Exception):
    mock = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock(return_value=result)
    return patch(f"{FLOW}.async_read_info", mock)


async def discover(hass: HomeAssistant, info: ZeroconfServiceInfo | None = None):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info or zeroconf()
    )


async def test_discovery_creates_an_entry(hass: HomeAssistant) -> None:
    result = await discover(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "zeroconf_confirm"
    with (
        read_info(WifiInfo(port_count=6, name=None, security="open")),
        patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == NAME
    assert result["data"] == {CONF_HOST: HOST, CONF_DEVICE_ID: NAME, CONF_PORT_COUNT: 6, CONF_KEY: ""}


@pytest.mark.parametrize(
    ("txt", "info_name", "label", "title"),
    [
        ({"name": "Grow lights"}, "Grow lights", f"Grow lights ({NAME})", "Grow lights"),
        ({"name": "Grow lights"}, None, f"Grow lights ({NAME})", NAME),  # cleared since the announcement
        ({}, "Grow lights", NAME, "Grow lights"),  # named after the announcement
        ({"name": ""}, None, NAME, NAME),
    ],
)
async def test_named_strip_is_titled_by_its_name(
    hass: HomeAssistant, txt: dict[str, str], info_name: str | None, label: str, title: str
) -> None:
    result = await discover(hass, zeroconf(txt=txt))
    assert result["description_placeholders"] == {"name": label}
    flow = next(f for f in hass.config_entries.flow.async_progress() if f["flow_id"] == result["flow_id"])
    assert flow["context"]["title_placeholders"] == {"name": label}
    with (
        read_info(WifiInfo(port_count=6, name=info_name, security="open")),
        patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["title"] == title
    assert result["result"].unique_id == NAME


@pytest.mark.parametrize("error", [aiohttp.ClientConnectionError(), TimeoutError(), WifiError("info")])
async def test_unreachable_strip_reshows_the_form(hass: HomeAssistant, error: Exception) -> None:
    result = await discover(hass)
    with read_info(error):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_reach"}


async def test_unknown_security_aborts(hass: HomeAssistant) -> None:
    result = await discover(hass)
    with read_info(WifiInfo(port_count=6, name=None, security="quantum")):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "unsupported_security"


@pytest.mark.parametrize(
    ("info", "reason"),
    [
        (zeroconf(name="kitchen-lamp"), "not_art_ac_strip"),
        (zeroconf(ip="fe80::1"), "not_ipv4_address"),
    ],
)
async def test_discovery_rejects(hass: HomeAssistant, info: ZeroconfServiceInfo, reason: str) -> None:
    result = await discover(hass, info)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == reason


async def test_rediscovery_follows_a_new_address(hass: HomeAssistant) -> None:
    entry = wifi_entry()
    entry.add_to_hass(hass)
    result = await discover(hass, zeroconf(ip="192.168.1.77"))
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.168.1.77:80"


async def test_strip_on_ble_is_not_offered_over_wifi(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6}).add_to_hass(
        hass
    )
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_strip_over_wifi_is_not_offered_on_ble(hass: HomeAssistant, mock_ble) -> None:
    wifi_entry().add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("info", "reason"),
    [
        (WifiInfo(port_count=4, name=None, security="open"), "nothing_to_reconfigure"),
        (WifiInfo(port_count=4, name=None, security="quantum"), "unsupported_security"),
        (aiohttp.ClientConnectionError(), "cannot_reach"),
    ],
)
async def test_wifi_reconfigure_aborts(hass: HomeAssistant, info: WifiInfo | Exception, reason: str) -> None:
    entry = wifi_entry()
    entry.add_to_hass(hass)
    with read_info(info):
        result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == reason


async def test_reconfigure_after_a_reflash_to_hmac_enrolls(hass: HomeAssistant) -> None:
    entry = wifi_entry()  # set up open: no key stored
    entry.add_to_hass(hass)
    with read_info(WifiInfo(port_count=4, name=None, security="hmac")):
        result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "wifi_key"
    with enroll() as enrolled, no_setup():
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: ""})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_KEY] == enrolled.await_args.args[2].hex()


async def test_setup_unload_remove(hass: HomeAssistant) -> None:
    entry = wifi_entry()
    entry.add_to_hass(hass)
    follow = AsyncMock()
    with patch("custom_components.art_ac_strip.WifiStripDevice.async_follow_events", follow):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    follow.assert_awaited_once()
    assert len(hass.states.async_entity_ids("switch")) == 4
    assert len(hass.states.async_entity_ids("select")) == 5
    assert hass.states.get(f"switch.{NAME.replace('-', '_')}_outlet_1").state == "unavailable"  # until events
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED
    with patch("custom_components.art_ac_strip.remove_bond") as remove_bond:
        await hass.config_entries.async_remove(entry.entry_id)
    remove_bond.assert_not_called()


KEY = "ab" * 32


def enroll(result: object = None):
    mock = AsyncMock(side_effect=result) if isinstance(result, Exception) else AsyncMock()
    return patch(f"{FLOW}.async_enroll", mock)


def no_setup():
    return patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True))


async def to_key_step(hass: HomeAssistant):
    result = await discover(hass)
    with read_info(WifiInfo(port_count=6, name=None, security="hmac")):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "wifi_key"
    return result


async def test_hmac_strip_enrolls_a_fresh_key(hass: HomeAssistant) -> None:
    result = await to_key_step(hass)
    with enroll() as enrolled, no_setup():
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: ""})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    secret = enrolled.await_args.args[2]
    assert len(secret) == 32 and result["data"][CONF_KEY] == secret.hex()


async def test_hmac_strip_takes_a_pasted_key_as_is(hass: HomeAssistant) -> None:
    result = await to_key_step(hass)
    with enroll() as enrolled, no_setup():
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: KEY})
    assert result["data"][CONF_KEY] == KEY
    enrolled.assert_not_awaited()  # enrolled elsewhere, e.g. with the CLI


@pytest.mark.parametrize(
    ("submitted", "failure", "error"),
    [
        ("zz", None, {"key": "invalid_key"}),
        ("", WifiError("POST /auth/secrets: window_closed", "window_closed"), {"base": "window_closed"}),
        ("", WifiError("POST /auth/secrets: http_404", "http_404"), {"base": "enroll_failed"}),
        ("", WifiError("POST /auth/secrets: table_full", "table_full"), {"base": "table_full"}),
        ("", aiohttp.ClientConnectionError(), {"base": "cannot_reach"}),
    ],
)
async def test_hmac_key_step_errors(hass: HomeAssistant, submitted: str, failure, error) -> None:
    result = await to_key_step(hass)
    with enroll(failure):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: submitted})
    assert result["type"] is FlowResultType.FORM and result["errors"] == error


async def test_reconfigure_reenrolls_wifi_key(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=NAME,
        title=NAME,
        data={CONF_HOST: HOST, CONF_DEVICE_ID: NAME, CONF_PORT_COUNT: 4, CONF_KEY: KEY},
    )
    entry.add_to_hass(hass)
    with read_info(WifiInfo(port_count=4, name=None, security="hmac")):
        result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "wifi_key"
    with enroll() as enrolled, no_setup():
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: KEY})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert enrolled.await_args.args[2] == bytes.fromhex(KEY)  # a reset wiped the table: send it again


def keyed_wifi_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=NAME,
        title=NAME,
        data={CONF_HOST: HOST, CONF_DEVICE_ID: NAME, CONF_PORT_COUNT: 4, CONF_KEY: KEY},
    )


async def test_wifi_reauth_enrolls_a_fresh_key(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    entry = keyed_wifi_entry()
    entry.add_to_hass(hass)
    with caplog.at_level(logging.INFO):
        result = await entry.start_reauth_flow(hass)
    assert f"{NAME}: reauth started" in caplog.text
    assert result["step_id"] == "wifi_key"
    with enroll() as enrolled, no_setup():
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: ""})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reauth_successful"
    secret = enrolled.await_args.args[2]
    assert secret != bytes.fromhex(KEY) and entry.data[CONF_KEY] == secret.hex()


async def test_refused_key_starts_reauth(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    entry = keyed_wifi_entry()
    entry.add_to_hass(hass)
    aioclient_mock.get(f"http://{HOST}/v1/auth/counter", json={"counter": "7"})
    aioclient_mock.put(f"http://{HOST}/v1/ports/0", status=401, json={"error": "bad_signature", "detail": None})
    with patch("custom_components.art_ac_strip.WifiStripDevice.async_follow_events", AsyncMock()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError, match="refused our key"):
        await entry.runtime_data.set_port(0, True)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [(f["context"].get("source"), f["step_id"]) for f in flows] == [(SOURCE_REAUTH, "wifi_key")]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_strip_mid_setup_over_wifi_is_not_offered_on_ble(hass: HomeAssistant, mock_ble) -> None:
    assert (await discover(hass))["step_id"] == "zeroconf_confirm"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_in_progress"


async def test_strip_mid_setup_on_ble_is_not_offered_over_wifi(hass: HomeAssistant, mock_ble) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM
    result = await discover(hass)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_in_progress"


async def test_ignored_ble_strip_can_be_set_up_over_wifi(hass: HomeAssistant) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, source=SOURCE_IGNORE, data={}).add_to_hass(hass)
    result = await discover(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "zeroconf_confirm"
