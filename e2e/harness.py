"""Hardware-in-the-loop harness: drive a real strip over BLE, observe it via the debug char.

Runs against a live strip flashed with the debug profile (`CONFIG_APP_BLE_DEBUG=y`). The `debug`
characteristic (slot 0A) is the oracle — it notifies a state line on every change and takes
`button <ms>` / `reboot` writes, so the suite can open the pairing window and power-cycle with no
finger on the button. Wire format lives in `wire.py`; connection handling here stays minimal and
E2E-specific.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

import wire as proto

CHR_DEBUG = proto.CHR_DEBUG

PAIRING_HOLD_MS = 2200   # > CONFIG_APP_BTN_PAIRING_HOLD_MS (2000), < factory (10000)
FACTORY_HOLD_MS = 10500   # > CONFIG_APP_BTN_FACTORY_HOLD_MS (10000)


@dataclass(frozen=True)
class State:
    """A parsed `debug` state line: `led=BREATHE window=open bonds=1 conns=1`."""

    led: str
    window: str
    bonds: int
    conns: int
    raw: str

    @classmethod
    def parse(cls, line: str) -> "State":
        f = dict(tok.split("=", 1) for tok in line.split())
        return cls(f["led"], f["window"], int(f["bonds"]), int(f["conns"]), line)

    @property
    def window_open(self) -> bool:
        return self.window == "open"


class DebugChannel:
    """Subscribe to the debug char; collect state lines and drive button/reboot injections."""

    def __init__(self, client: BleakClient) -> None:
        self._c = client
        self.latest: State | None = None
        self.history: list[State] = []
        self._changed = asyncio.Event()

    async def start(self) -> None:
        def on_notify(_sender: object, data: bytearray) -> None:
            state = State.parse(data.decode("utf-8", errors="replace").strip())
            self.latest = state
            self.history.append(state)
            self._changed.set()

        await self._c.start_notify(CHR_DEBUG, on_notify)
        # The subscribe push carries the current snapshot; wait for it so `latest` is populated.
        await self.wait(lambda s: True, timeout=5.0)

    async def wait(self, pred, timeout: float = 10.0) -> State:
        """Return the first state (current or future) that satisfies pred, else raise TimeoutError."""

        async def _spin() -> State:
            while True:
                if self.latest is not None and pred(self.latest):
                    return self.latest
                self._changed.clear()
                await self._changed.wait()

        return await asyncio.wait_for(_spin(), timeout)

    def saw(self, pred) -> bool:
        """True if any state in history matched — for asserting a transient (e.g. an armed LED)."""
        return any(pred(s) for s in self.history)

    async def button(self, ms: int) -> None:
        await self._c.write_gatt_char(CHR_DEBUG, f"button {ms}".encode(), response=True)

    async def reboot(self) -> None:
        """Imitate a power cut. The link drops as the strip restarts — a write error is expected."""
        try:
            await self._c.write_gatt_char(CHR_DEBUG, b"reboot", response=True)
        except Exception:  # noqa: BLE001 — the disconnect races the ACK; that IS the reboot
            pass

    async def open_window(self) -> State:
        """Inject a pairing-length hold and confirm the enrollment window opened."""
        await self.button(PAIRING_HOLD_MS)
        return await self.wait(lambda s: s.window_open, timeout=8.0)


class Strip:
    """One connected strip. Thin bleak wrapper + protocol encoders + the debug oracle."""

    def __init__(self, client: BleakClient) -> None:
        self._c = client
        self.debug = DebugChannel(client)

    @property
    def client(self) -> BleakClient:
        return self._c

    # ---- reads / control (wire format from protocol.py) ----------------------

    async def read_info(self) -> tuple[int, int]:
        return proto.decode_info(bytes(await self._c.read_gatt_char(proto.CHR_INFO)))

    async def read_status(self) -> int:
        return proto.decode_status(bytes(await self._c.read_gatt_char(proto.CHR_PORTS)))

    async def read_policy(self) -> proto.PowerOnPolicy:
        return proto.decode_policy(bytes(await self._c.read_gatt_char(proto.CHR_POLICY)))

    async def write_ports(self, command: bytes) -> None:
        await self._c.write_gatt_char(proto.CHR_PORTS, command, response=True)

    async def set_port(self, port: int, on: bool) -> None:
        await self.write_ports(proto.encode_set_port(port, on))

    async def set_mask(self, mask: int) -> None:
        await self.write_ports(proto.encode_set_mask(mask))

    async def write_policy(self, policy: proto.PowerOnPolicy) -> None:
        await self._c.write_gatt_char(proto.CHR_POLICY, proto.encode_policy(policy), response=True)

    async def subscribe_status(self, cb) -> None:
        def on(_s: object, data: bytearray) -> None:
            cb(proto.decode_status(bytes(data)))

        await self._c.start_notify(proto.CHR_PORTS, on)


@asynccontextmanager
async def connect(address: str):
    """A connected Strip with the debug channel live. Used by fixtures and by reboot-reconnect steps."""
    device = await find(address)
    async with BleakClient(device) as client:
        s = Strip(client)
        await s.debug.start()
        yield s


async def reboot_and_read_status(strip: "Strip", address: str, settle: float = 6.0) -> int:
    """Power-cycle via the debug char, reconnect, and return the status mask the strip booted into."""
    await strip.debug.reboot()
    await asyncio.sleep(settle)   # let it restart, apply power-on policy, and re-advertise
    async with connect(address) as s2:
        return await s2.read_status()


async def find(address: str, timeout: float = 15.0) -> BLEDevice:
    dev = await BleakScanner.find_device_by_address(address, timeout=timeout)
    if dev is None:
        raise RuntimeError(f"strip {address} not found in {timeout}s — in range and advertising?")
    return dev


async def scan_adv_status(address: str, timeout: float = 8.0) -> int | None:
    """Read the outlet mask from the advertisement without connecting (None if adverts carry no status)."""
    async with BleakScanner() as scanner:
        async for dev, adv in scanner.advertisement_data():
            if dev.address.upper() == address.upper():
                return proto.decode_adv_status(adv.manufacturer_data)
    return None
