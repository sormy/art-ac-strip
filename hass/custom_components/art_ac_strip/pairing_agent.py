"""BlueZ bond helpers over the system D-Bus: a Just-Works pairing agent, and bond removal.

HA's Bluetooth stack never registers a BlueZ pairing agent, so `Device1.Pair()` has nothing to
authorise a Just-Works bond — which is why a `bonded` strip otherwise needs an out-of-band
`bluetoothctl` agent. `just_works_agent()` registers a minimal NoInputNoOutput agent for the duration
of one bond, then unregisters it. `remove_bond()` forgets a device on removal; `is_bonded()` reports
whether a bond already exists (so setup can skip the pairing screen). All three are BlueZ/Linux only —
macOS/Windows pair natively through bleak, so they no-op there.
"""

from __future__ import annotations

import contextlib
import logging
import sys
from collections.abc import AsyncIterator

from dbus_fast import BusType
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, method

_LOGGER = logging.getLogger(__name__)

_AGENT_PATH = "/io/art_ac_strip/agent"
_BLUEZ = "org.bluez"
_AGENT_MGR_IFACE = "org.bluez.AgentManager1"
_OBJECT_MGR_IFACE = "org.freedesktop.DBus.ObjectManager"
_ADAPTER_IFACE = "org.bluez.Adapter1"
_DEVICE_IFACE = "org.bluez.Device1"


class _JustWorksAgent(ServiceInterface):
    """NoInputNoOutput agent: auto-accept everything, never prompt. Just Works only."""

    def __init__(self) -> None:
        super().__init__("org.bluez.Agent1")

    @method()
    def Release(self):  # noqa: N802 — D-Bus method names are PascalCase
        pass

    @method()
    def RequestAuthorization(self, device: "o"):  # noqa: N802,F821 — dbus signature annotations
        _LOGGER.debug("pairing agent: authorising %s", device)  # return = accept

    @method()
    def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: N802,F821
        pass

    @method()
    def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: N802,F821
        pass

    @method()
    def RequestPinCode(self, device: "o") -> "s":  # noqa: N802,F821
        return "0000"

    @method()
    def RequestPasskey(self, device: "o") -> "u":  # noqa: N802,F821
        return 0

    @method()
    def DisplayPinCode(self, device: "o", pincode: "s"):  # noqa: N802,F821
        pass

    @method()
    def DisplayPasskey(self, device: "o", passkey: "u", entered: "q"):  # noqa: N802,F821
        pass

    @method()
    def Cancel(self):  # noqa: N802
        pass


@contextlib.asynccontextmanager
async def just_works_agent() -> AsyncIterator[None]:
    """Register a NoInputNoOutput pairing agent on the system bus for the duration of the block."""
    bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    try:
        bus.export(_AGENT_PATH, _JustWorksAgent())
        intro = await bus.introspect(_BLUEZ, "/org/bluez")
        mgr = bus.get_proxy_object(_BLUEZ, "/org/bluez", intro).get_interface(_AGENT_MGR_IFACE)
        await mgr.call_register_agent(_AGENT_PATH, "NoInputNoOutput")
        with contextlib.suppress(Exception):
            # Best-effort: makes BlueZ route Just-Works confirmations to us. A pre-existing default
            # agent can refuse this; pairing still works as long as we're registered.
            await mgr.call_request_default_agent(_AGENT_PATH)
        _LOGGER.debug("Just-Works pairing agent registered at %s", _AGENT_PATH)
        try:
            yield
        finally:
            with contextlib.suppress(Exception):
                await mgr.call_unregister_agent(_AGENT_PATH)
    finally:
        bus.disconnect()
        _LOGGER.debug("Just-Works pairing agent gone")


async def is_bonded(address: str) -> bool:
    """True if a local BlueZ adapter already holds a bond for `address` — lets setup skip pairing.

    BlueZ (Linux) only — native stacks (macOS/Windows) manage pairing themselves, so return False
    there and let setup fall through to the pairing step (native pairing is transparent). Reads only
    BlueZ's stored `Bonded`/`Paired` state over D-Bus; no GATT, no connection.
    """
    if sys.platform != "linux":
        return False
    target = address.upper()
    try:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    except Exception:  # noqa: BLE001 — no system bus / no BlueZ
        return False
    try:
        intro = await bus.introspect(_BLUEZ, "/")
        om = bus.get_proxy_object(_BLUEZ, "/", intro).get_interface(_OBJECT_MGR_IFACE)
        for _path, ifaces in (await om.call_get_managed_objects()).items():
            dev = ifaces.get(_DEVICE_IFACE)
            addr = dev and dev.get("Address")
            if addr is None or addr.value.upper() != target:
                continue
            bonded = dev.get("Bonded") or dev.get("Paired")
            return bool(bonded and bonded.value)
        return False
    except Exception as e:  # noqa: BLE001 — unknown ⇒ not bonded (show the pairing step)
        _LOGGER.warning("%s: bond state unreadable, assuming unbonded: %r", target, e)
        return False
    finally:
        bus.disconnect()


async def remove_bond(address: str) -> None:
    """Forget `address` on every local BlueZ adapter — bond, trust, and cached GATT.

    BlueZ (Linux) only — native stacks (macOS/Windows) manage pairing themselves, so it's a no-op
    there. Best-effort: also a no-op when BlueZ holds nothing for the address. Clears only the host
    side; the strip keeps its own bond until a reset.
    """
    if sys.platform != "linux":
        return
    target = address.upper()
    try:
        bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
    except Exception:  # noqa: BLE001 — no system bus / no BlueZ: nothing to clean
        return
    try:
        intro = await bus.introspect(_BLUEZ, "/")
        om = bus.get_proxy_object(_BLUEZ, "/", intro).get_interface(_OBJECT_MGR_IFACE)
        for path, ifaces in (await om.call_get_managed_objects()).items():
            dev = ifaces.get(_DEVICE_IFACE)
            if dev is None or "Address" not in dev or dev["Address"].value.upper() != target:
                continue
            adapter = path.rsplit("/", 1)[0]  # /org/bluez/hciN/dev_… → /org/bluez/hciN
            with contextlib.suppress(Exception):
                # Drop the live link first, while still bonded: aborts any pending GATT op so a stale
                # read/write can't fire on the now-unbonded link and wedge a characteristic (bluez#21).
                d_intro = await bus.introspect(_BLUEZ, path)
                d = bus.get_proxy_object(_BLUEZ, path, d_intro).get_interface(_DEVICE_IFACE)
                await d.call_disconnect()
            with contextlib.suppress(Exception):
                a_intro = await bus.introspect(_BLUEZ, adapter)
                a = bus.get_proxy_object(_BLUEZ, adapter, a_intro).get_interface(_ADAPTER_IFACE)
                await a.call_remove_device(path)
                _LOGGER.info("removed BlueZ bond for %s on %s", target, adapter)
    except Exception as e:  # noqa: BLE001 — best-effort; never block device removal
        _LOGGER.warning("%s: bond removal failed: %r", target, e)
    finally:
        bus.disconnect()
