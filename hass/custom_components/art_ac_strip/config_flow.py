"""Config flow for art-ac-strip: Bluetooth discovery by name, or LAN discovery over zeroconf.

A strip is set up over one transport: whichever is configured first claims it. A Wi-Fi build found over
Bluetooth is paired as its BLE mode asks, handed a network over BLE, then added over the LAN.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any, Final

import aiohttp
import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import (
    SOURCE_BLUETOOTH,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_ADDRESS, CONF_HOST, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .const import (
    AUTH_SECRET_LEN,
    CONF_DEVICE_ID,
    CONF_KEY,
    CONF_PORT_COUNT,
    CONF_SSID,
    DOMAIN,
    NAME_PREFIX,
    WIFI_CONNECTED,
    WIFI_HTTP_PORT,
    WIFI_JOINING,
    WIFI_SECURITY_HMAC,
    WIFI_SECURITY_OPEN,
    WIFI_TXT_NAME,
)
from .device import StripDevice, advert_requires_bonding, advert_says_hmac, advert_says_wifi
from .pairing_agent import is_bonded, remove_bond
from .protocol import WifiLink
from .strip import StripInfo, device_id_for_address
from .wifi_device import TABLE_FULL, WINDOW_CLOSED, WifiError, async_enroll, async_read_info

_LOGGER = logging.getLogger(__name__)

ALREADY_CONFIGURED: Final = "already_configured"
ALREADY_IN_PROGRESS: Final = "already_in_progress"
NO_DEVICE_ID: Final = "no_device_id"
WIFI_NETWORK_STEP: Final = "wifi_network"
INVALID_NETWORK: Final = "invalid_network"
JOIN_FAILED: Final = "join_failed"
JOIN_TIMEOUT: Final = "join_timeout"
WIFI_NETWORK_SCHEMA: Final = vol.Schema(
    {
        vol.Required(CONF_SSID): str,
        vol.Optional(CONF_PASSWORD, default=""): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    }
)
ENROLL_FAILED: Final = "enroll_failed"
CANNOT_CONNECT: Final = "cannot_connect"
CANNOT_REACH: Final = "cannot_reach"
UNSUPPORTED_SECURITY: Final = "unsupported_security"
NOTHING_TO_RECONFIGURE: Final = "nothing_to_reconfigure"
NOT_ART_AC_STRIP: Final = "not_art_ac_strip"
NOT_IPV4_ADDRESS: Final = "not_ipv4_address"
NO_DEVICES_FOUND: Final = "no_devices_found"
CANNOT_READ_INFO: Final = "cannot_read_info"
RECONFIGURE_SUCCESSFUL: Final = "reconfigure_successful"


def _valid_key(value: str) -> str:
    """Empty (bonding/open strip) or a 32-byte hex open+hmac-cmd secret — anything else is a typo."""
    value = (value or "").strip()
    if not value:
        return ""
    try:
        if len(bytes.fromhex(value)) != AUTH_SECRET_LEN:
            raise ValueError
    except ValueError as e:
        raise vol.Invalid(f"key must be {AUTH_SECRET_LEN * 2} hex chars, or blank") from e
    return value


def _label(device_id: str, name: str | None) -> str:
    return f"{name} ({device_id})" if name else device_id


def _is_table_full(err: Exception) -> bool:
    """The strip's enroll rejected for INSUFFICIENT_RESOURCES (0x11) → its 6-key table is full."""
    s = str(err).lower()
    return "insufficient resource" in s or "0x11" in s or "(17)" in s


async def _mode(device: StripDevice, manufacturer_data: dict[int, bytes]) -> str:
    """open vs hmac: the advert says so; firmware from before its hmac bit is probed over GATT."""
    return "hmac" if advert_says_hmac(manufacturer_data) else await device.async_detect_mode()


class ArtAcStripConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle discovery and outlet count of an art-ac-strip."""

    def __init__(self) -> None:
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}
        self._info: BluetoothServiceInfoBleak | None = None
        self._wifi_host: str | None = None
        self._wifi_port_count: int | None = None
        self._wifi_name: str | None = None
        self._lan_key = ""  # a Wi-Fi build's open+hmac-cmd key: it signs the BLE join and keys an hmac LAN
        self._strip: StripDevice | None = None

    def _take_over_bluetooth_flows(self, device_id: str) -> None:
        """A strip on the network is added over the LAN: drop its Bluetooth setups, except one already
        handing it a network, whose join is this very announcement."""
        for flow in self._async_in_progress(include_uninitialized=True):
            unique_id = flow.get("context", {}).get("unique_id")
            if (
                flow.get("context", {}).get("source") == SOURCE_BLUETOOTH
                and unique_id
                and device_id_for_address(unique_id) == device_id
                and flow.get("step_id") != WIFI_NETWORK_STEP
            ):
                _LOGGER.info("%s: on the LAN — Bluetooth setup %s gives way", device_id, flow["flow_id"])
                self.hass.config_entries.flow.async_abort(flow["flow_id"])

    def _claim(self, device_id: str | None) -> str | None:
        """Abort reason when another entry (ignored ones aside) or a flow under way holds this strip."""
        flows = self._async_in_progress(include_uninitialized=True)
        claims = (
            (self._async_current_ids(include_ignore=False), ALREADY_CONFIGURED),
            ({flow.get("context", {}).get("unique_id") for flow in flows}, ALREADY_IN_PROGRESS),
        )
        for unique_ids, reason in claims:
            if device_id in {device_id_for_address(unique_id) or unique_id for unique_id in unique_ids if unique_id}:
                return reason
        return None

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Triggered when a write fails for a key the strip won't take."""
        if CONF_HOST in entry_data:
            _LOGGER.info("%s: reauth started — the strip refused our key", entry_data[CONF_DEVICE_ID])
            return await self.async_step_wifi_key()  # can enroll a fresh key
        _LOGGER.info("%s: reauth started — the strip refused our key", entry_data[CONF_ADDRESS])
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Re-prompt for the open+hmac-cmd key and store it on the existing entry."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                key = _valid_key(user_input[CONF_KEY])
                if not key:  # reauth needs a real key, not a blank
                    raise vol.Invalid("a key is required")
            except vol.Invalid:
                errors["key"] = "invalid_key"
            else:
                return self.async_update_reload_and_abort(entry, data={**entry.data, CONF_KEY: key})
        schema = vol.Schema({vol.Required(CONF_KEY): str})
        return self.async_show_form(step_id="reauth_confirm", data_schema=schema, errors=errors)

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        """Handle a strip discovered over Bluetooth."""
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        if claim := self._claim(device_id_for_address(discovery_info.address)):
            _LOGGER.debug("%s: Bluetooth discovery dropped: %s", discovery_info.address, claim)
            return self.async_abort(reason=claim)
        self._info = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name}
        _LOGGER.info("%s: discovered '%s' — starting setup", discovery_info.address, discovery_info.name)
        # Mode is known from the advert: a strip that needs bonding goes straight to the bond dialog
        # (one screen), everything else to the plain confirm (open adds; hmac connects → key screen).
        if advert_requires_bonding(discovery_info.manufacturer_data) and not await is_bonded(discovery_info.address):
            return await self.async_step_confirm()
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Plain "set up?" confirm for the non-bonding cases (open, hmac, already-bonded). Submitting
        connects (the first I/O) and routes: open adds, hmac asks for a key. A strip that needs
        bonding skips this and lands on the bond dialog directly (routed in async_step_bluetooth)."""
        assert self._info is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            routed = await self._detect(errors)
            if routed is not None:
                return routed
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"name": self._info.name},
        )

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        """Handle a strip announcing itself on the LAN; its mDNS instance name is its device id."""
        device_id = discovery_info.name.removesuffix("." + discovery_info.type)
        if not device_id.startswith(NAME_PREFIX):
            return self.async_abort(reason=NOT_ART_AC_STRIP)
        if discovery_info.ip_address.version != 4:
            return self.async_abort(reason=NOT_IPV4_ADDRESS)
        host = f"{discovery_info.host}:{discovery_info.port or WIFI_HTTP_PORT}"
        await self.async_set_unique_id(device_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host})  # follow a new DHCP lease
        self._take_over_bluetooth_flows(device_id)
        if claim := self._claim(device_id):
            _LOGGER.debug("%s: LAN discovery dropped: %s", device_id, claim)
            return self.async_abort(reason=claim)
        self._wifi_host = host
        txt_name = discovery_info.properties.get(WIFI_TXT_NAME)
        self._wifi_name = txt_name if isinstance(txt_name, str) and txt_name else None
        self.context["title_placeholders"] = {"name": _label(device_id, self._wifi_name)}
        _LOGGER.info("%s: discovered on the LAN at %s", device_id, host)
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm, then read the strip's info: its outlet count and LAN security."""
        assert self._wifi_host is not None and self.unique_id is not None
        errors: dict[str, str] = {}
        if user_input is not None and (result := await self._add_lan(errors)) is not None:
            return result
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"name": _label(self.unique_id, self._wifi_name)},
        )

    async def _add_lan(self, errors: dict[str, str]) -> ConfigFlowResult | None:
        """Read the strip's info — its outlet count and LAN security — and add it. None (errors set) to retry."""
        assert self._wifi_host is not None
        try:
            info = await async_read_info(async_get_clientsession(self.hass), self._wifi_host)
        except (aiohttp.ClientError, TimeoutError, WifiError) as err:
            _LOGGER.warning("%s: info read failed: %r", self.unique_id, err)
            errors["base"] = CANNOT_REACH
            return None
        self._wifi_port_count = info.port_count
        self._wifi_name = info.name
        if info.security == WIFI_SECURITY_OPEN:
            return self._create_wifi_entry("")
        if info.security == WIFI_SECURITY_HMAC:
            if self._lan_key:  # the BLE key keys the LAN too: one secret table serves both radios
                return self._create_wifi_entry(self._lan_key)
            return await self.async_step_wifi_key()
        return self.async_abort(reason=UNSUPPORTED_SECURITY)

    async def async_step_wifi_network(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A Wi-Fi build found over Bluetooth, paired or enrolled: hand it a network over BLE, then add it
        over the LAN. One already on a network skips straight to the LAN."""
        assert self._info is not None
        device = self._device()
        if device is None:
            return self.async_abort(reason=CANNOT_CONNECT)
        errors: dict[str, str] = {}
        if user_input is None:
            link = await self._read_wifi(device)
            if link is not None and link.state == WIFI_CONNECTED and link.ip:
                _LOGGER.info("%s: already on Wi-Fi at %s", self._info.address, link.ip)
                return await self._add_joined(link.ip)
        else:
            try:
                link = await device.async_join_wifi(user_input[CONF_SSID], user_input.get(CONF_PASSWORD, ""))
            except ValueError as err:
                _LOGGER.warning("%s: Wi-Fi network refused: %s", self._info.address, err)
                errors["base"] = INVALID_NETWORK
            except Exception as err:  # noqa: BLE001 — out of range / busy adapter / refused write
                _LOGGER.warning("%s: Wi-Fi join failed: %r", self._info.address, err)
                errors["base"] = CANNOT_CONNECT
            else:
                if link.state == WIFI_CONNECTED and link.ip:
                    return await self._add_joined(link.ip)
                errors["base"] = link.error or (JOIN_TIMEOUT if link.state == WIFI_JOINING else JOIN_FAILED)
        return self.async_show_form(
            step_id=WIFI_NETWORK_STEP,
            data_schema=self.add_suggested_values_to_schema(
                WIFI_NETWORK_SCHEMA, {CONF_SSID: (user_input or {}).get(CONF_SSID)}
            ),
            errors=errors,
            description_placeholders={"name": self._info.name},
        )

    async def _read_wifi(self, device: StripDevice) -> WifiLink | None:
        """The strip's Wi-Fi state, or None when it can't be read (the form then asks for a network)."""
        try:
            return await device.async_read_wifi()
        except Exception as err:  # noqa: BLE001 — out of range / busy adapter
            _LOGGER.warning("%s: Wi-Fi read failed: %r", device.address, err)
            return None

    async def _add_joined(self, ip: str) -> ConfigFlowResult:
        """Joined: from here on it's a LAN strip, keyed by its device id at its new address."""
        assert self._info is not None
        device_id = device_id_for_address(self._info.address)
        if device_id is None:
            return self.async_abort(reason=NO_DEVICE_ID)
        if self._strip is not None:
            await self._strip.async_shutdown()  # Bluetooth's part is done
        self._wifi_host = f"{ip}:{WIFI_HTTP_PORT}"
        await self.async_set_unique_id(device_id, raise_on_progress=False)
        self._abort_if_unique_id_configured(updates={CONF_HOST: self._wifi_host})
        _LOGGER.info("%s: on Wi-Fi as %s at %s — adding it over the LAN", self._info.address, device_id, ip)
        errors: dict[str, str] = {}
        if (result := await self._add_lan(errors)) is not None:
            return result
        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"name": _label(device_id, self._wifi_name)},
        )

    async def async_step_wifi_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Key for a strip with LAN hmac, at setup, reconfigure, or reauth. Blank enrolls a fresh key during
        the button window; a pasted key is stored at setup (enrolled elsewhere) and re-enrolled on repair."""
        entry = self._repaired_entry()
        if entry is not None:
            host, device_id, stored = entry.data[CONF_HOST], entry.data[CONF_DEVICE_ID], entry.data.get(CONF_KEY, "")
        else:
            assert self._wifi_host is not None and self.unique_id is not None
            host, device_id, stored = self._wifi_host, self.unique_id, ""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                key = _valid_key(user_input.get(CONF_KEY, ""))
            except vol.Invalid:
                errors["key"] = "invalid_key"
            else:
                if key and entry is None:
                    return self._create_wifi_entry(key)
                secret = bytes.fromhex(key) if key else secrets.token_bytes(AUTH_SECRET_LEN)
                try:
                    await async_enroll(async_get_clientsession(self.hass), host, secret)
                except WifiError as err:
                    _LOGGER.warning("%s: enroll failed: %r", device_id, err)
                    errors["base"] = err.code if err.code in (TABLE_FULL, WINDOW_CLOSED) else ENROLL_FAILED
                except (aiohttp.ClientError, TimeoutError) as err:
                    _LOGGER.warning("%s: enroll failed: %r", device_id, err)
                    errors["base"] = CANNOT_REACH
                else:
                    _LOGGER.info("%s: key enrolled over the LAN", device_id)
                    if entry is not None:
                        return self.async_update_reload_and_abort(entry, data={**entry.data, CONF_KEY: secret.hex()})
                    return self._create_wifi_entry(secret.hex())
        return self.async_show_form(
            step_id="wifi_key",
            data_schema=vol.Schema({vol.Optional(CONF_KEY, default=stored): str}),
            errors=errors,
            description_placeholders={"name": device_id},
        )

    def _repaired_entry(self) -> ConfigEntry | None:
        """The entry a reconfigure or reauth repairs; None at setup."""
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry()
        return None

    def _create_wifi_entry(self, key: str) -> ConfigFlowResult:
        assert self.unique_id is not None
        return self.async_create_entry(
            title=self._wifi_name or self.unique_id,
            data={
                CONF_HOST: self._wifi_host,
                CONF_DEVICE_ID: self.unique_id,
                CONF_PORT_COUNT: self._wifi_port_count,
                CONF_KEY: key,
            },
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Manual setup: pick a discovered strip, then probe its firmware mode."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._info = self._discovered[user_input[CONF_ADDRESS]]
            _LOGGER.info("%s: manual setup — selected '%s'", self._info.address, self._info.name)
            await self.async_set_unique_id(self._info.address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            routed = await self._detect(errors)
            if routed is not None:
                return routed

        current = self._async_current_ids()
        for info in bluetooth.async_discovered_service_info(self.hass):
            if (
                info.address not in current
                and info.name.startswith(NAME_PREFIX)
                and not self._claim(device_id_for_address(info.address))
            ):
                self._discovered[info.address] = info
        if not self._discovered:
            return self.async_abort(reason=NO_DEVICES_FOUND)
        schema = vol.Schema({vol.Required(CONF_ADDRESS): vol.In({a: i.name for a, i in self._discovered.items()})})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def _detect(self, errors: dict[str, str]) -> ConfigFlowResult | None:
        """Branch on firmware mode. Returns a result, or None (errors set) to re-show.

        Bonding comes from the advert's mode byte — no connect, so we never read/write an unbonded
        encrypted link. Only open/open+hmac-cmd reach the connect (discovery, no read) to tell them apart.
        """
        assert self._info is not None
        address = self._info.address
        if advert_requires_bonding(self._info.manufacturer_data):
            _LOGGER.debug("%s: advert says bonded", address)
            if await is_bonded(address):
                if (info := await self._read_info()) is not None:
                    _LOGGER.info("%s: already bonded, skipping pairing", address)
                    return await self._entry(info, "")
                _LOGGER.info("%s: the host's bond doesn't open the strip (reset since?) — pairing afresh", address)
                await remove_bond(address)
            return await self.async_step_confirm()  # bond now (HA registers a JW agent)

        if await is_bonded(address):  # a bond from a bonded build since reflashed: BlueZ can't connect over it
            _LOGGER.info("%s: advert says unbonded build — clearing the stale host bond", address)
            await remove_bond(address)
        device = self._device()
        if device is None:
            errors["base"] = CANNOT_CONNECT
            return None
        try:
            mode = await _mode(device, self._info.manufacturer_data)
        except Exception as err:  # noqa: BLE001 — out of range / busy adapter / can't connect
            _LOGGER.warning("%s: detect failed: %r", address, err)
            errors["base"] = CANNOT_CONNECT
            return None
        _LOGGER.info("%s: detected mode %s", address, mode)
        if mode == "hmac":
            return await self.async_step_key()  # ask about / enroll a key
        return await self._create_entry("")  # open → just add

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """bonding (not yet bonded): hold the button, submit, and HA bonds via a Just-Works agent."""
        assert self._info is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            device = self._device()
            if device is None:
                errors["base"] = CANNOT_CONNECT
            else:
                try:
                    await device.async_bond()  # register agent + connect + pair
                except Exception as err:  # noqa: BLE001 — window closed / agent denied / can't pair
                    _LOGGER.warning("%s: bond failed: %r", self._info.address, err)
                    errors["base"] = "bond_failed"
                else:
                    _LOGGER.info("%s: bonded", self._info.address)
                    return await self._create_entry("")
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"name": self._info.name},
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Re-pair in place — detect the live mode (same as setup) and route to the right screen.

        Detection, not the stored mode: a strip reflashed to a different mode must still repair
        correctly. open has no credential to re-establish, so it aborts; bonding re-bonds; hmac goes
        to the shared key screen (pre-filled with the current key, or blank to enroll).
        """
        entry = self._get_reconfigure_entry()
        if CONF_ADDRESS not in entry.data:
            return await self._reconfigure_wifi(entry)
        address: str = entry.data[CONF_ADDRESS]
        _LOGGER.info("%s: reconfigure started", address)
        info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
        if info is not None and advert_requires_bonding(info.manufacturer_data):
            return await self.async_step_reconfigure_bond()  # advert says bonding — no connect/read

        device = self._device_for(address, entry.title)
        if device is None:
            return self.async_abort(reason=CANNOT_CONNECT)
        try:
            mode = await _mode(device, info.manufacturer_data if info else {})
        except Exception as err:  # noqa: BLE001 — out of range / busy adapter / can't connect
            _LOGGER.warning("%s: reconfigure detect failed: %r", address, err)
            return self.async_abort(reason=CANNOT_CONNECT)
        _LOGGER.info("%s: reconfigure detected mode %s", address, mode)
        if mode == "hmac":
            return await self.async_step_key()  # pre-fills the current key, or enrolls
        return self.async_abort(reason=NOTHING_TO_RECONFIGURE)  # open → nothing to re-establish

    async def _reconfigure_wifi(self, entry: ConfigEntry) -> ConfigFlowResult:
        """LAN: read the strip's live security; hmac goes to the key screen, open has nothing to repair."""
        device_id: str = entry.data[CONF_DEVICE_ID]
        try:
            info = await async_read_info(async_get_clientsession(self.hass), entry.data[CONF_HOST])
        except (aiohttp.ClientError, TimeoutError, WifiError) as err:
            _LOGGER.warning("%s: reconfigure info read failed: %r", device_id, err)
            return self.async_abort(reason=CANNOT_REACH)
        _LOGGER.info("%s: reconfigure detected LAN security %s", device_id, info.security)
        if info.security == WIFI_SECURITY_HMAC:
            return await self.async_step_wifi_key()  # re-enroll after a reset or a reflash to hmac
        if info.security == WIFI_SECURITY_OPEN:
            return self.async_abort(reason=NOTHING_TO_RECONFIGURE)
        return self.async_abort(reason=UNSUPPORTED_SECURITY)

    async def async_step_reconfigure_bond(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """bonding: re-bond in place — clear the stale host bond, then re-pair (keeps the device)."""
        entry = self._get_reconfigure_entry()
        address: str = entry.data[CONF_ADDRESS]
        errors: dict[str, str] = {}
        if user_input is not None:
            device = self._device_for(address, entry.title)
            if device is None:
                errors["base"] = CANNOT_CONNECT
            else:
                try:
                    await remove_bond(address)  # clear the stale host bond so a fresh pair isn't refused
                    await device.async_bond()  # dispatcher already confirmed bonding mode
                    _LOGGER.info("%s: reconfigure re-bonded", address)
                except Exception as err:  # noqa: BLE001 — window shut / agent denied / adapter can't pair
                    _LOGGER.warning("%s: reconfigure re-bond failed: %r", address, err)
                    errors["base"] = "bond_failed"
                else:
                    return self.async_update_reload_and_abort(entry, reason=RECONFIGURE_SUCCESSFUL)
        return self.async_show_form(
            step_id="reconfigure_bond",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the open+hmac-cmd key — shared by setup and reconfigure (incl. a bonding→hmac reflash).

        Repair pre-fills the current key (submit to keep it, edit to change); setup starts blank.
        Blank enrolls a fresh key. A pasted key at setup is stored as-is (assumed already enrolled,
        e.g. via the CLI); in repair the key is (re-)enrolled, since a reset/reflash wiped the table.
        The `{key_hint}` in the screen text spells out what blank does in the current case.
        """
        reconfiguring = self.source == SOURCE_RECONFIGURE
        address, name = self._key_target()
        stored = self._stored_key()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                key = _valid_key(user_input.get(CONF_KEY, ""))
            except vol.Invalid:
                errors["key"] = "invalid_key"
            else:
                if key and not reconfiguring:
                    return await self._finish_key(key)  # setup paste → store (enrolled elsewhere)
                secret = bytes.fromhex(key) if key else secrets.token_bytes(AUTH_SECRET_LEN)
                device = self._device_for(address, name)
                if device is None:
                    errors["base"] = CANNOT_CONNECT
                else:
                    try:
                        await device.async_enroll(secret)  # window must be open (hold the button)
                    except Exception as e:  # noqa: BLE001 — window closed / table full / range
                        _LOGGER.warning("%s: enroll failed: %r", address, e)
                        errors["base"] = TABLE_FULL if _is_table_full(e) else ENROLL_FAILED
                    else:
                        _LOGGER.info("%s: key enrolled", address)
                        return await self._finish_key(secret.hex())
        key_hint = (
            "The current key is filled in — submit to keep it, or blank to enroll a new one."
            if stored
            else "Submit blank to enroll a new key, or paste one you enrolled with the CLI."
        )
        schema = vol.Schema({vol.Optional(CONF_KEY, default=stored): str})
        return self.async_show_form(
            step_id="key",
            data_schema=schema,
            errors=errors,
            description_placeholders={"name": name, "key_hint": key_hint},
        )

    def _stored_key(self) -> str:
        """The entry's current key when reconfiguring (pre-fills the field); empty at setup."""
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry().data.get(CONF_KEY) or ""
        return ""

    def _key_target(self) -> tuple[str, str]:
        """(address, name) for the key screen, from the reconfigure entry or the discovery info."""
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            return entry.data[CONF_ADDRESS], entry.title
        assert self._info is not None
        return self._info.address, self._info.name

    async def _finish_key(self, key: str) -> ConfigFlowResult:
        """Store the key: update + reload when reconfiguring, else create the entry."""
        if self.source == SOURCE_RECONFIGURE:
            entry = self._get_reconfigure_entry()
            return self.async_update_reload_and_abort(
                entry, data={**entry.data, CONF_KEY: key}, reason=RECONFIGURE_SUCCESSFUL
            )
        return await self._create_entry(key)

    async def _create_entry(self, key: str) -> ConfigFlowResult:
        info = await self._read_info()  # any bonding is done by now, so the info read is authorised
        if info is None:
            return self.async_abort(reason=CANNOT_READ_INFO)  # never guess the outlet count
        return await self._entry(info, key)

    async def _entry(self, info: StripInfo, key: str) -> ConfigFlowResult:
        """Paired or enrolled: add a BLE strip, or move a Wi-Fi build on to its network."""
        assert self._info is not None
        if advert_says_wifi(self._info.manufacturer_data):
            self._lan_key = key
            if key and (device := self._device()) is not None:
                await device.async_set_secret(bytes.fromhex(key))  # its join write is signed
            return await self.async_step_wifi_network()
        return self.async_create_entry(
            title=info.name or self._info.name,
            data={
                CONF_ADDRESS: self._info.address,
                CONF_PORT_COUNT: info.port_count,
                CONF_KEY: key,
            },
        )

    async def _read_info(self) -> StripInfo | None:
        """Discover the outlet count and name once, after any bonding. None (caller aborts) if unreadable."""
        assert self._info is not None
        device = self._device()
        if device is None:
            return None
        try:
            return await device.async_read_info()
        except Exception as err:  # noqa: BLE001 — out of range / busy adapter / can't read
            _LOGGER.warning("%s: info read failed: %r", self._info.address, err)
            return None

    def _device(self) -> StripDevice | None:
        assert self._info is not None
        return self._device_for(self._info.address, self._info.name)

    def _device_for(self, address: str, name: str) -> StripDevice | None:
        """One device per flow, so its steps share one link."""
        if self._strip is not None and self._strip.address == address:
            return self._strip
        ble = bluetooth.async_ble_device_from_address(self.hass, address, connectable=True)
        self._strip = StripDevice(ble, name) if ble else None
        return self._strip
