"""Config flow for art-ac-strip — Bluetooth discovery by name."""

from __future__ import annotations

import logging
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS

from .const import (
    AUTH_SECRET_LEN,
    CONF_KEY,
    CONF_PORT_COUNT,
    DOMAIN,
    NAME_PREFIX,
)
from .device import StripDevice, StripInfo, advert_requires_bonding
from .pairing_agent import is_bonded, remove_bond

_LOGGER = logging.getLogger(__name__)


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


def _is_table_full(err: Exception) -> bool:
    """The strip's enroll rejected for INSUFFICIENT_RESOURCES (0x11) → its 6-key table is full."""
    s = str(err).lower()
    return "insufficient resource" in s or "0x11" in s or "(17)" in s


class ArtAcStripConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle discovery and outlet count of an art-ac-strip."""

    def __init__(self) -> None:
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}
        self._info: BluetoothServiceInfoBleak | None = None

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Triggered when control fails for lack of a key (ConfigEntryAuthFailed)."""
        _LOGGER.info("%s: reauth started — control failed for a key", entry_data.get(CONF_ADDRESS, "?"))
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
            if info.address not in current and info.name.startswith(NAME_PREFIX):
                self._discovered[info.address] = info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")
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
                    return self._entry(info, "")
                _LOGGER.info("%s: the host's bond doesn't open the strip (reset since?) — pairing afresh", address)
                await remove_bond(address)
            return await self.async_step_confirm()  # bond now (HA registers a JW agent)

        if await is_bonded(address):  # a bond from a bonded build since reflashed: BlueZ can't connect over it
            _LOGGER.info("%s: advert says unbonded build — clearing the stale host bond", address)
            await remove_bond(address)
        device = self._device()
        if device is None:
            errors["base"] = "cannot_connect"
            return None
        try:
            mode = await device.async_detect_mode()  # connect + counter char: hmac vs open
        except Exception as err:  # noqa: BLE001 — out of range / busy adapter / can't connect
            _LOGGER.warning("%s: detect failed: %r", address, err)
            errors["base"] = "cannot_connect"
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
                errors["base"] = "cannot_connect"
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
        address: str = entry.data[CONF_ADDRESS]
        _LOGGER.info("%s: reconfigure started", address)
        info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
        if info is not None and advert_requires_bonding(info.manufacturer_data):
            return await self.async_step_reconfigure_bond()  # advert says bonding — no connect/read

        device = self._device_for(address, entry.title)
        if device is None:
            return self.async_abort(reason="cannot_connect")
        try:
            mode = await device.async_detect_mode()  # connect + counter char: hmac vs open
        except Exception as err:  # noqa: BLE001 — out of range / busy adapter / can't connect
            _LOGGER.warning("%s: reconfigure detect failed: %r", address, err)
            return self.async_abort(reason="cannot_connect")
        _LOGGER.info("%s: reconfigure detected mode %s", address, mode)
        if mode == "hmac":
            return await self.async_step_key()  # pre-fills the current key, or enrolls
        return self.async_abort(reason="nothing_to_reconfigure")  # open → nothing to re-establish

    async def async_step_reconfigure_bond(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """bonding: re-bond in place — clear the stale host bond, then re-pair (keeps the device)."""
        entry = self._get_reconfigure_entry()
        address: str = entry.data[CONF_ADDRESS]
        errors: dict[str, str] = {}
        if user_input is not None:
            device = self._device_for(address, entry.title)
            if device is None:
                errors["base"] = "cannot_connect"
            else:
                try:
                    await remove_bond(address)  # clear the stale host bond so a fresh pair isn't refused
                    await device.async_bond()  # dispatcher already confirmed bonding mode
                    _LOGGER.info("%s: reconfigure re-bonded", address)
                except Exception as err:  # noqa: BLE001 — window shut / agent denied / adapter can't pair
                    _LOGGER.warning("%s: reconfigure re-bond failed: %r", address, err)
                    errors["base"] = "bond_failed"
                else:
                    return self.async_update_reload_and_abort(entry, reason="reconfigure_successful")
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
                    errors["base"] = "cannot_connect"
                else:
                    try:
                        await device.async_enroll(secret)  # window must be open (hold the button)
                    except Exception as e:  # noqa: BLE001 — window closed / table full / range
                        _LOGGER.warning("%s: enroll failed: %r", address, e)
                        errors["base"] = "table_full" if _is_table_full(e) else "enroll_failed"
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
                entry, data={**entry.data, CONF_KEY: key}, reason="reconfigure_successful"
            )
        return await self._create_entry(key)

    async def _create_entry(self, key: str) -> ConfigFlowResult:
        assert self._info is not None
        info = await self._read_info()  # any bonding is done by now, so the info read is authorised
        if info is None:
            return self.async_abort(reason="cannot_read_info")  # never guess the outlet count
        return self._entry(info, key)

    def _entry(self, info: StripInfo, key: str) -> ConfigFlowResult:
        assert self._info is not None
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
        ble = bluetooth.async_ble_device_from_address(self.hass, address, connectable=True)
        return StripDevice(ble, name) if ble else None
