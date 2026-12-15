"""Hardware-in-the-loop harness: drive a real strip over BLE, observe it via the debug char.

Runs against a live strip flashed with the debug profile (`CONFIG_APP_DEBUG_HOOKS=y`). The `debug`
characteristic (slot 0A) is the oracle — it notifies a state line on every change and takes
`button <ms>` / `reboot` writes, so the suite can open the pairing window and power-cycle with no
finger on the button. Wire format lives in `wire.py`; connection handling here stays minimal and
E2E-specific.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TypeVar

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakGATTProtocolError

import wire as proto

CHR_DEBUG = proto.CHR_DEBUG

PAIRING_HOLD_MS = 2200   # > CONFIG_APP_BTN_PAIRING_HOLD_MS (2000), < factory (10000)
RELEASE_MARGIN_S = 0.1   # the firmware samples the button every few ms
FACTORY_HOLD_MS = 10500   # > CONFIG_APP_BTN_FACTORY_HOLD_MS (10000)
REFUSED_READ_S = 5.0   # a read the strip must refuse: macOS turns the refusal into a re-pair hang, so bound it
REBOOT_SETTLE_S = 1.0   # pause between the link drop and the reconnect; connect() then waits out the boot
RESTART_TIMEOUT_S = 15.0   # reboot → link drop: the Wi-Fi stop alone can take seconds on a busy network
LINK_POLL_S = 0.05

# Connection tuning for a marginal bench link.
CONNECT_ATTEMPTS = 3          # retry connect+discover+subscribe as a unit; a weak link drops it mid-way
CONNECT_TIMEOUT_S = 10.0      # per attempt — CoreBluetooth connect()/service-discovery hangs forever otherwise
CONNECT_BACKOFF_S = 0.5       # linear backoff base between attempts (× attempt index)
CONNECT_BUDGET_S = CONNECT_ATTEMPTS * CONNECT_TIMEOUT_S + CONNECT_BACKOFF_S * sum(range(1, CONNECT_ATTEMPTS))
DEBUG_PRIME_TIMEOUT_S = 2.0   # best-effort wait for the on-subscribe push when the debug char isn't readable
DEBUG_POLL_S = 1.0            # debug.wait() re-reads this often — a state-change notify can be dropped under load
LIST_SCAN_S = 6.0             # passive-scan window for `make list`
POLL_S = 1.0                  # eventually()'s default re-probe interval

T = TypeVar("T")

SECRET = bytes(range(1, 33))          # the suite's known 32-byte hmac key
SECRET_B = bytes(range(100, 132))     # a second distinct key


@dataclass(frozen=True)
class State:
    """A parsed `debug` state line: `led=BREATHE window=open bonds=1 conns=1`."""

    led: str
    window: str
    bonds: int
    conns: int
    raw: str

    @classmethod
    def parse(cls, line: str) -> State:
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

    def _ingest(self, raw: bytes) -> None:
        state = State.parse(raw.decode("utf-8", errors="replace").strip())
        self.latest = state
        self.history.append(state)
        self._changed.set()

    async def start(self) -> None:
        await self._c.start_notify(CHR_DEBUG, lambda _s, d: self._ingest(bytes(d)))
        # Prime `latest` from a read — reliable, unlike the best-effort on-subscribe push. Firmware
        # without a readable debug char raises; fall back to the push, else the first change-notify fills
        # it (control/state tests never touch debug, so a missing prime doesn't block them).
        try:
            self._ingest(bytes(await self._c.read_gatt_char(CHR_DEBUG)))
        except Exception:  # noqa: BLE001
            try:
                await self.wait(lambda s: True, timeout=DEBUG_PRIME_TIMEOUT_S)
            except TimeoutError:
                pass

    async def refresh(self) -> State | None:
        """Re-read the debug char to update `latest` — a bond forming may not emit a change-notify."""
        with contextlib.suppress(Exception):
            self._ingest(bytes(await self._c.read_gatt_char(CHR_DEBUG)))
        return self.latest

    async def wait(self, pred, timeout: float = 10.0) -> State:
        """Return the first state (current or future) that satisfies pred, else raise TimeoutError.

        Falls back to polling a read: a debug state-change notify can be dropped under load, so waiting on
        the notify alone would hang until timeout even after the state already changed."""

        async def _spin() -> State:
            while True:
                if self.latest is not None and pred(self.latest):
                    return self.latest
                self._changed.clear()
                try:
                    await asyncio.wait_for(self._changed.wait(), DEBUG_POLL_S)
                except TimeoutError:
                    await self.refresh()   # missed notify → read the current state

        try:
            return await asyncio.wait_for(_spin(), timeout)
        except TimeoutError as e:
            raise TimeoutError(f"no matching debug state in {timeout}s; last: {self.latest}") from e

    def saw(self, pred) -> bool:
        """True if any state in history matched — for asserting a transient (e.g. an armed LED)."""
        return any(pred(s) for s in self.history)

    async def button(self, ms: int) -> None:
        await self._c.write_gatt_char(CHR_DEBUG, f"button {ms}".encode(), response=True)

    async def reboot(self) -> None:
        """Imitate a power cut; returns once the link has dropped, so a reconnect reaches the new boot."""
        await self._restart(b"reboot")

    async def factory(self) -> None:
        """Wipe bonds + config and reboot — same result as a factory button hold, no 10.5 s wait."""
        await self._restart(b"factory")

    async def _restart(self, command: bytes) -> None:
        with contextlib.suppress(Exception):  # the disconnect races the ACK; that IS the restart
            await self._c.write_gatt_char(CHR_DEBUG, command, response=True)
        deadline = time.monotonic() + RESTART_TIMEOUT_S
        while self._c.is_connected:
            if time.monotonic() > deadline:
                raise TimeoutError(f"strip still connected {RESTART_TIMEOUT_S}s after {command.decode()}")
            await asyncio.sleep(LINK_POLL_S)

    async def open_window(self) -> State:
        """Inject a pairing-length hold, confirm the enrollment window opened, and return once the hold is
        released: the window opens mid-hold, and a press injected before the release only extends the hold."""
        await self.button(PAIRING_HOLD_MS)   # acked once the strip has started the hold
        released = asyncio.get_running_loop().time() + PAIRING_HOLD_MS / 1000 + RELEASE_MARGIN_S
        state = await self.wait(lambda s: s.window_open, timeout=8.0)
        await asyncio.sleep(max(0.0, released - asyncio.get_running_loop().time()))
        return state


class LogSink:
    """Subscribe to the `logs` char and assert against the firmware's own console output.

    `start()` streams live logs; `replay()` requests the since-boot backlog. Match against text since a
    `mark()` so earlier lines don't pollute later assertions.
    """

    def __init__(self, client: BleakClient) -> None:
        self._c = client
        self.text = ""
        self._changed = asyncio.Event()

    async def start(self) -> None:
        def on_notify(_sender: object, data: bytearray) -> None:
            self.text += data.decode("utf-8", errors="replace")
            self._changed.set()

        await self._c.start_notify(proto.CHR_LOGS, on_notify)

    async def replay(self) -> None:
        """Request the since-boot backlog (a write; call after start())."""
        await self._c.write_gatt_char(proto.CHR_LOGS, b"\x00", response=True)

    def mark(self) -> int:
        return len(self.text)

    async def wait_since(self, mark: int, pattern: str, timeout: float = 12.0) -> None:
        rx = re.compile(pattern)

        async def _spin() -> None:
            while True:
                if rx.search(self.text[mark:]):
                    return
                self._changed.clear()
                await self._changed.wait()

        await asyncio.wait_for(_spin(), timeout)

    def assert_never_since(self, mark: int, pattern: str) -> None:
        m = re.search(pattern, self.text[mark:])
        assert m is None, f"log unexpectedly matched /{pattern}/: {m.group(0)!r}"


class Strip:
    """One connected strip. Thin bleak wrapper + protocol encoders + the debug oracle."""

    def __init__(self, client: BleakClient) -> None:
        self._c = client
        self.debug = DebugChannel(client)
        self.counter = 0   # next replay counter to sign with (open+hmac-cmd)
        self.secret: bytes | None = None   # set → ports/policy writes are HMAC-signed (open+hmac-cmd)

    async def start_logs(self) -> LogSink:
        sink = LogSink(self._c)
        await sink.start()
        return sink

    @property
    def client(self) -> BleakClient:
        return self._c

    async def read_info(self) -> tuple[int, int]:
        return proto.decode_info(bytes(await self._c.read_gatt_char(proto.CHR_INFO)))

    async def read_status(self) -> int:
        return proto.decode_status(bytes(await self._c.read_gatt_char(proto.CHR_PORTS)))

    async def read_policy(self) -> proto.PowerOnPolicy:
        return proto.decode_policy(bytes(await self._c.read_gatt_char(proto.CHR_POLICY)))

    async def _write_signed(self, char: str, command: bytes) -> None:
        """Write, signed when a secret is enrolled. A replay refusal while signing means another client (the
        LAN, the CLI) spent counters on the shared table: resync and send once more, as real clients do."""
        try:
            await self._c.write_gatt_char(char, self._wrap(command), response=True)
        except BleakGATTProtocolError as e:
            if self.secret is None or e.args[0] != proto.ATT_REJECTED:
                raise
            await self.sync_counter()
            await self._c.write_gatt_char(char, self._wrap(command), response=True)

    def _wrap(self, command: bytes) -> bytes:
        """Sign a control command when a secret is enrolled (hmac mode); pass it through otherwise. So the
        control/policy tests write the same way in every mode — the transport signs when the strip needs it."""
        if self.secret is None:
            return command
        payload = proto.sign_command(self.secret, self.counter, command)
        self.counter += 1
        return payload

    async def write_ports(self, command: bytes) -> None:
        await self._write_signed(proto.CHR_PORTS, command)

    async def set_port(self, port: int, on: bool) -> None:
        await self.write_ports(proto.encode_set_port(port, on))

    async def set_mask(self, mask: int) -> None:
        await self.write_ports(proto.encode_set_mask(mask))

    async def write_policy(self, policy: proto.PowerOnPolicy) -> None:
        await self._write_signed(proto.CHR_POLICY, proto.encode_policy(policy))

    async def read_name(self) -> str | None:
        raw = bytes(await self._c.read_gatt_char(proto.CHR_NAME))
        return raw.decode() if raw else None

    async def write_name(self, name: str | None) -> None:
        raw = name.encode() if name else b""
        await self._write_signed(proto.CHR_NAME, raw)

    @property
    def has_wifi_setup(self) -> bool:
        return self._c.services.get_characteristic(proto.CHR_WIFI) is not None

    async def join_wifi(self, ssid: str, psk: str) -> None:
        await self.write_wifi(bytes([len(ssid.encode())]) + ssid.encode() + psk.encode())

    async def write_wifi(self, raw: bytes) -> None:
        await self._write_signed(proto.CHR_WIFI, raw)

    async def read_wifi(self) -> tuple[int, int, int, str | None]:
        """(mode, state, error, ip) as the strip encodes them; ip None while it has none."""
        raw = bytes(await self._c.read_gatt_char(proto.CHR_WIFI))
        ip = raw[proto.WIFI_IP]
        return raw[0], raw[1], raw[2], ".".join(map(str, ip)) if any(ip) else None

    async def subscribe_status(self, cb) -> None:
        def on(_s: object, data: bytearray) -> None:
            cb(proto.decode_status(bytes(data)))

        await self._c.start_notify(proto.CHR_PORTS, on)

    async def read_counter(self) -> int:
        return proto.decode_counter(bytes(await self._c.read_gatt_char(proto.CHR_COUNTER)))

    async def sync_counter(self) -> None:
        """Resync to just past the strip's honoured counter — after enroll or a reboot."""
        self.counter = await self.read_counter() + 1

    async def enroll(self, secret: bytes) -> None:
        await self._c.write_gatt_char(proto.CHR_ENROLL, secret, response=True)

    async def signed_ports(self, secret: bytes, command: bytes, counter: int | None = None) -> None:
        """Signed control write. Uses (and advances) self.counter unless one is pinned (replay tests)."""
        c = self.counter if counter is None else counter
        await self._c.write_gatt_char(proto.CHR_PORTS, proto.sign_command(secret, c, command), response=True)
        if counter is None:
            self.counter = c + 1


@asynccontextmanager
async def connect(address: str, attempts: int = CONNECT_ATTEMPTS):
    """A connected Strip with the debug channel live. Used by fixtures and by reboot-reconnect steps.

    Connect straight to the address — no pre-scan. We already have it (STRIP_ADDR), and bleak resolves
    it directly (UUID on macOS, MAC on Linux), exactly as the CLI does. Retry the whole establishment: a
    marginal link drops connect/service-discovery/subscribe intermittently.
    """
    client = s = None
    for i in range(attempts):
        client = BleakClient(address)
        try:
            await asyncio.wait_for(client.connect(), timeout=CONNECT_TIMEOUT_S)
            s = Strip(client)
            await s.debug.start()
            break
        except Exception:  # flaky link; drop this client and retry
            with contextlib.suppress(Exception):
                await client.disconnect()
            if i == attempts - 1:
                raise
            await asyncio.sleep(CONNECT_BACKOFF_S * (i + 1))
    try:
        yield s
    finally:
        with contextlib.suppress(Exception):
            await client.disconnect()


async def reboot_and_read_status(strip: Strip, address: str, settle: float = REBOOT_SETTLE_S) -> int:
    """Power-cycle via the debug char, reconnect, and return the status mask the strip booted into."""
    await strip.debug.reboot()
    await asyncio.sleep(settle)
    async with connect(address) as s2:
        return await s2.read_status()


async def factory_reset(strip: Strip, settle: float = REBOOT_SETTLE_S) -> None:
    """Wipe all bonds + config via the debug `factory` command (no button hold), then wait out
    the reboot. The old link dies on reboot — the caller reconnects. Guarantees a bonds=0 slate for count
    assertions (a stale strip-side bond turns a re-pair into delete+re-add, not an increment)."""
    await strip.debug.factory()
    await asyncio.sleep(settle)


async def find(address: str, timeout: float = 15.0) -> BLEDevice:
    dev = await BleakScanner.find_device_by_address(address, timeout=timeout)
    if dev is None:
        raise RuntimeError(f"strip {address} not found in {timeout}s — in range and advertising?")
    return dev


async def _advert(address: str, timeout: float = 10.0):
    """The next advertisement_data for `address`, or None on timeout."""
    async def _first():
        async with BleakScanner() as scanner:
            async for dev, adv in scanner.advertisement_data():
                if dev.address.upper() == address.upper():
                    return adv
    try:
        return await asyncio.wait_for(_first(), timeout)
    except TimeoutError:
        return None


async def scan_adv_status(address: str, timeout: float = 10.0) -> int | None:
    """Outlet mask from the advertisement without connecting (None if adverts carry no status)."""
    adv = await _advert(address, timeout)
    return proto.decode_adv_status(adv.manufacturer_data) if adv else None


async def scan_adv_settings(address: str, timeout: float = 10.0) -> int | None:
    """The advert's settings byte without connecting (None if no advert was heard)."""
    adv = await _advert(address, timeout)
    return proto.decode_adv_settings(adv.manufacturer_data) if adv else None


async def detect_mode(address: str) -> str:
    """'bonded' | 'hmac' | 'open', so the suite gates on the *actual* firmware, not a flag.

    The advert's settings byte says bonded or hmac (no connection needed). Firmware from before the hmac
    bit is probed instead: connect (open link) and look for the `counter` char only open+hmac-cmd
    exposes. Run before any test connection is held, so the adapter is free to hear the advert.
    """
    settings = await scan_adv_settings(address)
    if settings is not None and settings & proto.ADV_SETTINGS_BONDED:
        return "bonded"
    if settings is not None and settings & proto.ADV_SETTINGS_HMAC:
        return "hmac"
    async with connect(address) as s:
        return "hmac" if s.client.services.get_characteristic(proto.CHR_COUNTER) else "open"


@dataclass
class Found:
    address: str
    name: str
    rssi: int
    bonded: bool | None   # advert settings-byte bit0 — a bonded-mode strip that holds a bond
    status: int | None    # advert outlet mask, or None when adverts carry no status


async def list_strips(timeout: float = LIST_SCAN_S) -> list[Found]:
    """Passive scan for art-ac-strip advertisers, strongest RSSI first. No connection, no auth."""
    found: dict[str, Found] = {}

    async def _collect() -> None:
        async with BleakScanner() as scanner:
            async for dev, adv in scanner.advertisement_data():
                name = adv.local_name or dev.name or ""
                if not name.startswith(proto.NAME_PREFIX):
                    continue
                data = adv.manufacturer_data.get(proto.ADV_COMPANY_ID)
                found[dev.address] = Found(
                    dev.address, name, adv.rssi,
                    bool(data[0] & 1) if data else None,
                    proto.decode_adv_status(adv.manufacturer_data),
                )

    try:
        await asyncio.wait_for(_collect(), timeout)
    except TimeoutError:
        pass
    return sorted(found.values(), key=lambda f: f.rssi, reverse=True)


def _format(f: Found) -> str:
    dots = ("·" * proto.PORTS_COUNT if f.status is None
            else "".join("●" if on else "○" for on in proto.port_states(f.status)))
    return f"{f.name:<22} {f.address:<18} {f.rssi:>4} dBm  {dots}{'  bonded' if f.bonded else ''}"


async def _print_strips() -> None:
    strips = await list_strips()
    if not strips:
        print("no art-ac-strip devices in range (advertising? adapter on?)")
        return
    for f in strips:
        print(_format(f))
    print(f"\nexport STRIP_ADDR={strips[0].address}")


if __name__ == "__main__":
    asyncio.run(_print_strips())


async def eventually(probe: Callable[[], Awaitable[T]], what: str, timeout_s: float, interval_s: float = POLL_S) -> T:
    """probe()'s first truthy result, re-probed every interval_s; TimeoutError once timeout_s passes."""
    deadline = time.monotonic() + timeout_s
    while not (value := await probe()):
        if time.monotonic() > deadline:
            raise TimeoutError(f"no {what} after {timeout_s}s (last probe: {value!r})")
        await asyncio.sleep(interval_s)
    return value
