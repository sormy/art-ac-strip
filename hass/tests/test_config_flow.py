"""Config flow tests."""

from typing import cast
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
import voluptuous_serialize

from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv

from custom_components.art_ac_strip import config_flow
from custom_components.art_ac_strip.const import (
    CONF_DEVICE_ID,
    CONF_KEY,
    CONF_PORT_COUNT,
    DOMAIN,
)
from custom_components.art_ac_strip.protocol import WifiLink
from custom_components.art_ac_strip.strip import StripInfo
from custom_components.art_ac_strip.wifi_device import WifiInfo
from tests.helpers import ADDRESS, NAME, service_info
from tests.test_wifi_setup import discover

from pytest_homeassistant_custom_component.common import MockConfigEntry


@pytest.fixture(autouse=True)
def _mock_read_info():
    """Every add discovers the outlet count after bonding — mock the device read to a 6-outlet strip."""
    with patch.object(
        config_flow.StripDevice, "async_read_info", AsyncMock(return_value=StripInfo(port_count=6, name=None))
    ):
        yield


def _ble(present: bool = True):
    dev = type("BLE", (), {"address": ADDRESS})() if present else None
    return patch(
        "custom_components.art_ac_strip.config_flow.bluetooth.async_ble_device_from_address",
        return_value=dev,
    )


def _mode(value: str):
    return patch.object(config_flow.StripDevice, "async_detect_mode", AsyncMock(return_value=value))


def _last_info(*, bonding: bool = False, present: bool = True):
    # what bluetooth.async_last_service_info returns to the reconfigure dispatcher
    return patch(
        "custom_components.art_ac_strip.config_flow.bluetooth.async_last_service_info",
        return_value=service_info(bonding=bonding) if present else None,
    )


async def _discover(hass, *, mode: str, bonded: bool = False):
    """async_init the discovery flow and advance to the first actionable form/result.

    bonding-not-bonded lands on the bond dialog ("confirm") directly — returned un-submitted for the
    caller. Everything else submits the plain "bluetooth_confirm" and returns the routed result.
    bonding comes from the advert; open/hmac from the counter char (mocked via _mode).
    """
    bonding = mode == "bonding"
    with (
        _ble(),
        _mode(mode),
        patch("custom_components.art_ac_strip.config_flow.is_bonded", AsyncMock(return_value=bonded)),
    ):
        init = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(bonding=bonding)
        )
        if bonding and not bonded:
            assert init["type"] is FlowResultType.FORM and init["step_id"] == "confirm"
            return init
        assert init["type"] is FlowResultType.FORM and init["step_id"] == "bluetooth_confirm"
        return await hass.config_entries.flow.async_configure(init["flow_id"], {})


# ---- discovery: mode routing ------------------------------------------------


async def test_discovery_shows_confirm_not_silent_add(hass: HomeAssistant, enable_bluetooth) -> None:
    # No connection or entry at discovery time — just the confirm card.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"


async def test_discovery_open_adds_on_confirm(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _discover(hass, mode="open")  # confirm → no key, no bond → add
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == NAME
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: ""}


async def test_named_strip_is_titled_by_its_name(hass: HomeAssistant, enable_bluetooth) -> None:
    named = StripInfo(port_count=6, name="Grow lights")
    with patch.object(config_flow.StripDevice, "async_read_info", AsyncMock(return_value=named)):
        result = await _discover(hass, mode="open")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Grow lights"
    assert result["result"].unique_id == ADDRESS


async def test_add_aborts_when_outlet_count_unreadable(hass: HomeAssistant, enable_bluetooth) -> None:
    # The count is never guessed: an unreadable info char aborts the add rather than fabricate a default.
    with patch.object(config_flow.StripDevice, "async_read_info", AsyncMock(side_effect=Exception("no info"))):
        result = await _discover(hass, mode="open")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_read_info"


async def test_read_info_none_without_device(hass: HomeAssistant, enable_bluetooth) -> None:
    flow = config_flow.ArtAcStripConfigFlow()
    flow.hass = hass
    flow._info = service_info()
    with _ble(present=False):  # can't reach the strip → no count, caller aborts
        assert await flow._read_info() is None


async def test_discovery_bonding_shows_bond_dialog(hass: HomeAssistant, enable_bluetooth) -> None:
    # bonding strip → the discovery confirm IS the bond dialog (one screen, no prior generic confirm)
    init = await _discover(hass, mode="bonding")
    assert init["type"] is FlowResultType.FORM
    assert init["step_id"] == "confirm"
    assert init["description_placeholders"] == {"name": NAME}


async def test_discovery_bonding_already_bonded_skips_pairing(hass: HomeAssistant, enable_bluetooth) -> None:
    # Host already holds the bond → plain confirm → add, no bond dialog.
    result = await _discover(hass, mode="bonding", bonded=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: ""}


async def test_discovery_stale_host_bond_pairs_afresh(hass: HomeAssistant, enable_bluetooth) -> None:
    # The strip was reset since the host bonded: the bond opens nothing → drop it, show the bond dialog.
    with (
        patch.object(config_flow.StripDevice, "async_read_info", AsyncMock(side_effect=TimeoutError)),
        patch("custom_components.art_ac_strip.config_flow.remove_bond", AsyncMock()) as rm,
    ):
        result = await _discover(hass, mode="bonding", bonded=True)
    rm.assert_awaited_once_with(ADDRESS)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "confirm"


async def test_confirm_bonds_then_adds(hass: HomeAssistant, enable_bluetooth) -> None:
    init = await _discover(hass, mode="bonding")  # bond dialog
    with _ble(), patch.object(config_flow.StripDevice, "async_bond", AsyncMock()) as bond:
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: ""}
    bond.assert_awaited_once()


async def test_confirm_bond_failure_shows_error(hass: HomeAssistant, enable_bluetooth) -> None:
    init = await _discover(hass, mode="bonding")
    with _ble(), patch.object(config_flow.StripDevice, "async_bond", AsyncMock(side_effect=Exception("can't pair"))):
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["errors"] == {"base": "bond_failed"}


async def test_discovery_hmac_shows_key_dialog(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _discover(hass, mode="hmac")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "key"
    assert result["description_placeholders"]["name"] == NAME
    assert "blank" in result["description_placeholders"]["key_hint"]  # setup hint explains blank


async def test_detect_cannot_connect_shows_error(hass: HomeAssistant, enable_bluetooth) -> None:
    init = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info())
    with _ble(present=False):  # unreachable → re-show confirm with the error
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_detect_error_shows_cannot_connect(hass: HomeAssistant, enable_bluetooth) -> None:
    init = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info())
    with _ble(), patch.object(config_flow.StripDevice, "async_detect_mode", AsyncMock(side_effect=Exception("boom"))):
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["step_id"] == "bluetooth_confirm"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_discovery_aborts_if_configured(hass: HomeAssistant, enable_bluetooth) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


# ---- open+hmac-cmd key dialog (paste or enroll inline) --------------------------


async def test_hmac_paste_key_creates_entry(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _discover(hass, mode="hmac")
    key = "ab" * 32
    with _ble():  # creating the entry reads the outlet count over a connection
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: key})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: key}


async def test_hmac_invalid_key_shows_error(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _discover(hass, mode="hmac")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: "nothex"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"key": "invalid_key"}


async def test_hmac_blank_key_enrolls_inline(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _discover(hass, mode="hmac")
    with _ble(), patch.object(config_flow.StripDevice, "async_enroll", AsyncMock()) as enroll:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: ""})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    key = result["data"][CONF_KEY]
    assert len(key) == 64  # generated 32-byte key (hex)
    enroll.assert_awaited_once()
    assert enroll.await_args.args[0] == bytes.fromhex(key)


async def test_hmac_full_table_shows_error(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _discover(hass, mode="hmac")
    with (
        _ble(),
        patch.object(
            config_flow.StripDevice,
            "async_enroll",
            AsyncMock(side_effect=Exception("Insufficient Resources (0x11)")),
        ),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: ""})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "key"
    assert result["errors"] == {"base": "table_full"}


# ---- manual flow ------------------------------------------------------------


async def test_user_flow_no_devices(hass: HomeAssistant, enable_bluetooth) -> None:
    with patch("custom_components.art_ac_strip.config_flow.bluetooth.async_discovered_service_info", return_value=[]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_user_flow_pick_open_adds(hass: HomeAssistant, enable_bluetooth) -> None:
    with patch(
        "custom_components.art_ac_strip.config_flow.bluetooth.async_discovered_service_info",
        return_value=[service_info()],
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
        with _ble(), _mode("open"):
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_KEY] == ""


async def test_hmac_advert_skips_the_gatt_probe(hass: HomeAssistant, enable_bluetooth) -> None:
    # A discovery cut short would hide the counter; the advert's hmac bit is read without connecting.
    probe = AsyncMock(side_effect=AssertionError("probed over GATT"))
    with _ble(), patch.object(config_flow.StripDevice, "async_detect_mode", probe):
        init = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(hmac=True)
        )
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "key"
    probe.assert_not_awaited()


LAN_HOST = "192.168.1.208:80"
DEVICE_ID = "art-ac-strip-f4e5a2"
JOINED = WifiLink("station", "connected", None, "192.168.1.208")
UNJOINED = WifiLink("none", "idle", None, None)
NETWORK = {"ssid": "home", "password": "hunter22"}


@pytest.fixture
def _no_lan_setup():
    """A LAN entry's setup would open a socket: the flow is under test here, not the entry."""
    with patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)):
        yield


def _returns(value: WifiLink | Exception) -> AsyncMock:
    return AsyncMock(side_effect=value) if isinstance(value, Exception) else AsyncMock(return_value=value)


def _lan_info(security: str = "open"):
    return patch.object(
        config_flow, "async_read_info", AsyncMock(return_value=WifiInfo(port_count=6, name=None, security=security))
    )


async def _wifi_network_form(hass, *, mode: str = "open", read: WifiLink | Exception = UNJOINED, key: str = ""):
    """Discover a Wi-Fi build over Bluetooth and get through pairing to the "Wi-Fi network" form."""
    with (
        _ble(),
        _mode(mode),
        patch("custom_components.art_ac_strip.config_flow.is_bonded", AsyncMock(return_value=mode == "bonding")),
        patch.object(config_flow.StripDevice, "async_read_wifi", _returns(read)),
        patch.object(config_flow.StripDevice, "async_enroll", AsyncMock()),
    ):
        init = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(wifi=True, bonding=mode == "bonding")
        )
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
        if mode == "hmac":
            assert result["step_id"] == "key"
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {CONF_KEY: key})
    return result


async def _join(hass, flow_id: str, link: WifiLink | Exception, *, security: str = "open"):
    with (
        _ble(),
        _lan_info(security),
        patch.object(config_flow.StripDevice, "async_join_wifi", _returns(link)),
        patch.object(config_flow.StripDevice, "async_shutdown", AsyncMock()),
    ):
        return await hass.config_entries.flow.async_configure(flow_id, NETWORK)


async def test_wifi_build_asks_for_a_network_after_pairing(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _wifi_network_form(hass, mode="bonding")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "wifi_network"
    assert result["description_placeholders"] == {"name": NAME}


async def test_wifi_build_joins_then_is_added_over_the_lan(
    hass: HomeAssistant, enable_bluetooth, _no_lan_setup
) -> None:
    form = await _wifi_network_form(hass)
    result = await _join(hass, form["flow_id"], JOINED)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == DEVICE_ID
    assert result["data"] == {CONF_HOST: LAN_HOST, CONF_DEVICE_ID: DEVICE_ID, CONF_PORT_COUNT: 6, CONF_KEY: ""}


async def test_wifi_build_already_on_a_network_skips_the_form(
    hass: HomeAssistant, enable_bluetooth, _no_lan_setup
) -> None:
    with _lan_info(), patch.object(config_flow.StripDevice, "async_shutdown", AsyncMock()):
        result = await _wifi_network_form(hass, read=JOINED)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == LAN_HOST


async def test_wifi_build_unreadable_state_still_asks(hass: HomeAssistant, enable_bluetooth) -> None:
    result = await _wifi_network_form(hass, read=TimeoutError())
    assert result["step_id"] == "wifi_network"


@pytest.mark.parametrize(
    ("link", "error"),
    [
        (WifiLink("none", "idle", "auth_failed", None), "auth_failed"),
        (WifiLink("none", "idle", "ssid_not_found", None), "ssid_not_found"),
        (WifiLink("station", "joining", None, None), "join_timeout"),
        (WifiLink("station", "retrying", None, None), "join_failed"),
        (ValueError("password must be 8..63 bytes"), "invalid_network"),
        (TimeoutError(), "cannot_connect"),
    ],
)
async def test_wifi_join_failure_asks_again(
    hass: HomeAssistant, enable_bluetooth, link: WifiLink | Exception, error: str
) -> None:
    form = await _wifi_network_form(hass)
    result = await _join(hass, form["flow_id"], link)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "wifi_network"
    assert result["errors"] == {"base": error}


async def test_hmac_wifi_build_signs_the_join_and_reuses_its_key_on_the_lan(
    hass: HomeAssistant, enable_bluetooth, _no_lan_setup
) -> None:
    key = "ab" * 32
    with patch.object(config_flow.StripDevice, "async_set_secret", AsyncMock()) as set_secret:
        form = await _wifi_network_form(hass, mode="hmac", key=key)
    set_secret.assert_awaited_once_with(bytes.fromhex(key))
    result = await _join(hass, form["flow_id"], JOINED, security="hmac")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_KEY] == key  # one secret table serves both radios: no second enroll


async def test_bonded_wifi_build_with_hmac_lan_enrolls_a_lan_key(hass: HomeAssistant, enable_bluetooth) -> None:
    form = await _wifi_network_form(hass, mode="bonding")
    result = await _join(hass, form["flow_id"], JOINED, security="hmac")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "wifi_key"


async def test_lan_unreachable_after_join_offers_a_retry(hass: HomeAssistant, enable_bluetooth, _no_lan_setup) -> None:
    form = await _wifi_network_form(hass)
    with (
        _ble(),
        patch.object(config_flow, "async_read_info", AsyncMock(side_effect=TimeoutError)),
        patch.object(config_flow.StripDevice, "async_join_wifi", AsyncMock(return_value=JOINED)),
        patch.object(config_flow.StripDevice, "async_shutdown", AsyncMock()),
    ):
        result = await hass.config_entries.flow.async_configure(form["flow_id"], NETWORK)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "zeroconf_confirm"
    assert result["errors"] == {"base": "cannot_reach"}
    with _lan_info():
        result = await hass.config_entries.flow.async_configure(form["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY and result["data"][CONF_HOST] == LAN_HOST


async def test_wifi_build_without_a_mac_address_aborts(hass: HomeAssistant, enable_bluetooth) -> None:
    flow = config_flow.ArtAcStripConfigFlow()
    flow.hass = hass
    flow._info = service_info(address="5A1E6E2A-0000-4000-8000-00000000F4E5", wifi=True)
    result = await flow._add_joined("192.168.1.208")
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "no_device_id"


async def test_wifi_network_step_without_the_device_aborts(hass: HomeAssistant, enable_bluetooth) -> None:
    flow = config_flow.ArtAcStripConfigFlow()
    flow.hass = hass
    flow._info = service_info(wifi=True)
    with _ble(present=False):
        result = await flow.async_step_wifi_network()
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "cannot_connect"


async def test_lan_announcement_takes_over_an_untouched_bluetooth_card(hass: HomeAssistant, enable_bluetooth) -> None:
    card = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(wifi=True)
    )
    result = await discover(hass)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "zeroconf_confirm"
    assert card["flow_id"] not in {f["flow_id"] for f in hass.config_entries.flow.async_progress()}


async def test_lan_announcement_leaves_a_bluetooth_setup_handing_over_wifi(
    hass: HomeAssistant, enable_bluetooth
) -> None:
    form = await _wifi_network_form(hass)
    result = await discover(hass)  # the strip joined mid-step and announced itself
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_in_progress"
    assert form["flow_id"] in {f["flow_id"] for f in hass.config_entries.flow.async_progress()}


async def test_user_flow_lists_a_wifi_build(hass: HomeAssistant, enable_bluetooth) -> None:
    with patch(
        "custom_components.art_ac_strip.config_flow.bluetooth.async_discovered_service_info",
        return_value=[service_info(wifi=True)],
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"


async def test_unbonded_build_clears_a_stale_host_bond(hass: HomeAssistant, enable_bluetooth) -> None:
    with (
        _ble(),
        _mode("open"),
        patch("custom_components.art_ac_strip.config_flow.is_bonded", AsyncMock(return_value=True)),
        patch("custom_components.art_ac_strip.config_flow.remove_bond", AsyncMock()) as rm,
    ):
        init = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info()
        )
        result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    rm.assert_awaited_once_with(ADDRESS)
    assert result["type"] is FlowResultType.CREATE_ENTRY


# ---- reauth -----------------------------------------------------------------


async def test_reauth_updates_key(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: ""},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"

    new_key = "cd" * 32
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: new_key})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_KEY] == new_key


async def test_reauth_rejects_invalid_key(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: ""},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_KEY: "short"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"key": "invalid_key"}


# ---- reconfigure (in-place re-bond) -----------------------------------------


def _entry(hass, *, key: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        title=NAME,
        data={CONF_ADDRESS: ADDRESS, CONF_PORT_COUNT: 6, CONF_KEY: key},
    )
    entry.add_to_hass(hass)
    return entry


async def test_reconfigure_rebonds_in_place(hass: HomeAssistant, enable_bluetooth) -> None:
    # detected bonding (truth, not the stored key) → Re-bond screen, then clear + re-pair.
    entry = _entry(hass, key="")
    with _ble(), _last_info(bonding=True):
        init = await entry.start_reconfigure_flow(hass)  # dispatcher detects here
        assert init["type"] is FlowResultType.FORM and init["step_id"] == "reconfigure_bond"
        with (
            patch("custom_components.art_ac_strip.config_flow.remove_bond", AsyncMock()) as rm,
            patch.object(config_flow.StripDevice, "async_bond", AsyncMock()) as bond,
            patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)),
        ):
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
            await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    rm.assert_awaited_once_with(ADDRESS)  # stale host bond cleared first…
    bond.assert_awaited_once()  # …then a fresh pair


async def test_reconfigure_rebond_failure_shows_error(hass: HomeAssistant, enable_bluetooth) -> None:
    entry = _entry(hass, key="")
    with _ble(), _last_info(bonding=True):
        init = await entry.start_reconfigure_flow(hass)
        with (
            patch("custom_components.art_ac_strip.config_flow.remove_bond", AsyncMock()),
            patch.object(config_flow.StripDevice, "async_bond", AsyncMock(side_effect=Exception("can't pair"))),
        ):
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_bond"
    assert result["errors"] == {"base": "bond_failed"}


def _key_default(init) -> str:
    """The pre-filled value of the key field on a shown 'key' form."""
    fields = cast(
        list[dict[str, object]],
        voluptuous_serialize.convert(init["data_schema"], custom_serializer=cv.custom_serializer),
    )
    return str(next(f for f in fields if f["name"] == CONF_KEY).get("default", ""))


async def test_reconfigure_hmac_prefills_and_keeps_key(hass: HomeAssistant, enable_bluetooth) -> None:
    # detected hmac + a stored key → key screen pre-filled; submit as-is re-enrolls the same key.
    key = "ab" * 32
    entry = _entry(hass, key=key)
    with _ble(), _last_info(), _mode("hmac"):
        init = await entry.start_reconfigure_flow(hass)
        assert init["step_id"] == "key"
        assert _key_default(init) == key  # current key filled in
        with (
            patch.object(config_flow.StripDevice, "async_enroll", AsyncMock()) as enroll,
            patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)),
        ):
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
            await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    enroll.assert_awaited_once_with(bytes.fromhex(key))  # re-enrolled the existing key
    assert entry.data[CONF_KEY] == key  # unchanged


async def test_reconfigure_hmac_change_key(hass: HomeAssistant, enable_bluetooth) -> None:
    old, new = "ab" * 32, "cd" * 32
    entry = _entry(hass, key=old)
    with _ble(), _last_info(), _mode("hmac"):
        init = await entry.start_reconfigure_flow(hass)
        with (
            patch.object(config_flow.StripDevice, "async_enroll", AsyncMock()) as enroll,
            patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)),
        ):
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {CONF_KEY: new})
            await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    enroll.assert_awaited_once_with(bytes.fromhex(new))  # enrolled the changed key
    assert entry.data[CONF_KEY] == new


async def test_reconfigure_reflash_to_hmac_enrolls(hass: HomeAssistant, enable_bluetooth) -> None:
    # was bonding (no stored key), reflashed to hmac → blank field, enroll a fresh key.
    entry = _entry(hass, key="")
    with _ble(), _last_info(), _mode("hmac"):
        init = await entry.start_reconfigure_flow(hass)
        assert init["step_id"] == "key"
        assert _key_default(init) == ""  # nothing to pre-fill
        with (
            patch.object(config_flow.StripDevice, "async_enroll", AsyncMock()) as enroll,
            patch("custom_components.art_ac_strip.async_setup_entry", AsyncMock(return_value=True)),
        ):
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
            await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    enroll.assert_awaited_once()  # a fresh key enrolled
    assert entry.data[CONF_KEY] != ""  # entry now has a key


async def test_reconfigure_hmac_enroll_failure_shows_error(hass: HomeAssistant, enable_bluetooth) -> None:
    entry = _entry(hass, key="ab" * 32)
    with _ble(), _last_info(), _mode("hmac"):
        init = await entry.start_reconfigure_flow(hass)
        with patch.object(config_flow.StripDevice, "async_enroll", AsyncMock(side_effect=Exception("window shut"))):
            result = await hass.config_entries.flow.async_configure(init["flow_id"], {})
    assert result["step_id"] == "key"
    assert result["errors"] == {"base": "enroll_failed"}


async def test_reconfigure_open_aborts(hass: HomeAssistant, enable_bluetooth) -> None:
    # an open strip has no credential to re-establish → abort, never a misleading Re-bond screen.
    entry = _entry(hass, key="")
    with _ble(), _last_info(), _mode("open"):
        init = await entry.start_reconfigure_flow(hass)
    assert init["type"] is FlowResultType.ABORT
    assert init["reason"] == "nothing_to_reconfigure"


async def test_reconfigure_reflashed_to_bonding_rebonds(hass: HomeAssistant, enable_bluetooth) -> None:
    # entry has a stale key (was hmac), strip reflashed to bonding → detection wins, re-bond.
    entry = _entry(hass, key="ab" * 32)
    with _ble(), _last_info(bonding=True):
        init = await entry.start_reconfigure_flow(hass)
    assert init["step_id"] == "reconfigure_bond"


async def test_reconfigure_unreachable_aborts(hass: HomeAssistant, enable_bluetooth) -> None:
    # can't reach the strip to detect what to do → abort (no screen to annotate without the mode).
    entry = _entry(hass, key="")
    with _ble(present=False), _last_info(present=False):
        init = await entry.start_reconfigure_flow(hass)
    assert init["type"] is FlowResultType.ABORT
    assert init["reason"] == "cannot_connect"


async def test_reconfigure_detect_failure_aborts(hass: HomeAssistant, enable_bluetooth) -> None:
    entry = _entry(hass, key="")
    with (
        _ble(),
        _last_info(),
        patch.object(config_flow.StripDevice, "async_detect_mode", AsyncMock(side_effect=Exception("boom"))),
    ):
        init = await entry.start_reconfigure_flow(hass)
    assert init["type"] is FlowResultType.ABORT
    assert init["reason"] == "cannot_connect"


# ---- key validator + schema serialization -----------------------------------


def test_valid_key_accepts_blank_and_32_byte_hex() -> None:
    assert config_flow._valid_key("") == ""
    assert config_flow._valid_key("  ") == ""
    good = "ab" * 32
    assert config_flow._valid_key(good) == good


def test_valid_key_rejects_bad_hex_and_wrong_length() -> None:
    for bad in ("ab" * 16, "xyz", "12345"):
        with pytest.raises(vol.Invalid):
            config_flow._valid_key(bad)


async def test_form_schemas_are_json_serializable(hass: HomeAssistant, enable_bluetooth) -> None:
    """HA serializes form schemas for the frontend — a custom validator there is a 500."""

    def ok(result):
        voluptuous_serialize.convert(result["data_schema"], custom_serializer=cv.custom_serializer)

    with patch(
        "custom_components.art_ac_strip.config_flow.bluetooth.async_discovered_service_info",
        return_value=[service_info()],
    ):
        ok(await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER}))

    ok(await _discover(hass, mode="hmac"))  # key form (the field with validation history)

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="AA:RE:AU:TH:00:00",
        data={CONF_ADDRESS: "AA:RE:AU:TH:00:00", CONF_PORT_COUNT: 6, CONF_KEY: ""},
    )
    entry.add_to_hass(hass)
    ok(await entry.start_reauth_flow(hass))
