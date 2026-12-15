"""Fixtures, bond-state management, ordering, and reporting for the hardware E2E tests.

STRIP_ADDR (env or --strip-addr) = the strip's BLE address. Firmware mode (open|hmac|bonded) is
auto-detected, so mode-tagged tests skip themselves on the wrong build. A build without BLE runs with
--no-ble (E2E_NO_BLE) and STRIP_HOST, already on the bench Wi-Fi: only the tests that need no BLE run.

Every run starts from a clean slate — the strip is factory-reset and the host bond cleared at session
start (`_clean_slate`), so no test false-passes on leftover state. The target is a bare test strip;
nothing is gated. On a bonded build every read/write needs a live bond, so the workhorse `strip` fixture
mints one via `bondstate.ensure_paired` — once, then reused across the run. Bond-WIPING tests (factory
reset / forget) carry `destructive` only so they run last (don't tear the shared bond down mid-suite).

A live per-test report is appended to `.pytest-last.log` (readable while a run is in progress).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import sys
import time
from pathlib import Path

import pytest
import pytest_asyncio

import bondstate
import hostbt
import wire as proto
from bondstate import ensure_paired, ensure_unpaired
from harness import (
    CONNECT_BUDGET_S,
    PAIRING_HOLD_MS,
    SECRET,
    connect,
    detect_mode,
    eventually,
    factory_reset,
    find,
)
from wifi_client import WifiClient

MODES = ("open", "hmac", "bonded")
_MODE_CACHE: dict[str, str] = {}
_REPORT = ".pytest-last.log"
_report_file: Path | None = None
FAST_TIMEOUT_S = CONNECT_BUDGET_S + 30   # connect()'s retries, then a few reads; a hang still fails fast
SLOW_TIMEOUT_S = 120      # factory reset / pairing / reboot legitimately take tens of seconds
WIFI_SSID_ENV, WIFI_PSK_ENV, STRIP_HOST_ENV = "E2E_WIFI_SSID", "E2E_WIFI_PSK", "STRIP_HOST"
NO_BLE_ENV = "E2E_NO_BLE"
FIRMWARE_IMAGE_ENV = "E2E_FIRMWARE_IMAGE"   # the running build's image, for an update test
JOIN_TIMEOUT_S = 45       # scan, associate, DHCP, then mDNS catching up
JOIN_POLL_S = 2.0


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--strip-addr", default=os.environ.get("STRIP_ADDR"))
    parser.addoption("--strip-mode", default=os.environ.get("STRIP_MODE"), choices=MODES,
                     help="force the firmware mode instead of auto-detecting")
    parser.addoption("--no-ble", action="store_true", default=bool(os.environ.get(NO_BLE_ENV)),
                     help=f"a build without BLE: run only the tests that need none, over Wi-Fi at {STRIP_HOST_ENV}")


def pytest_configure(config: pytest.Config) -> None:
    for name, desc in {
        "smoke": "1-minute liveness — run these first",
        "main": "core contract: control, state, policy",
        "extended": "lifecycle: window, reboot persistence, notify",
        "regression": "one test per shipped bug — must never come back",
        "bonded": "requires a bonded-mode build",
        "hmac": "requires an open+hmac-cmd build",
        "open": "requires an open build",
        "destructive": "wipes bonds (factory reset / forget) — ordered LAST + given the slow timeout",
        "slow": "seconds-long (button holds, OTA)",
        "pairing_poison": "a refused bond-gated read that leaves macOS unable to re-pair — must run LAST",
        "window": "needs the enrollment window (bonded admits bonds, hmac admits the secret); skips on open",
        "wifi": f"Wi-Fi builds: the REST API over the LAN; needs {WIFI_SSID_ENV} + {WIFI_PSK_ENV}",
        "cli": "the shipped CLI (../cli) against the strip",
        "hass": "a live Home Assistant drives the strip; needs E2E_HASS_URL + a token",
    }.items():
        config.addinivalue_line("markers", f"{name}: {desc}")

    if not config.getoption("--strip-addr") and not config.getoption("collectonly"):
        raise pytest.UsageError(
            "e2e drives a real strip over BLE — set STRIP_ADDR=<addr> (or --strip-addr) to run. "
            "No target given, nothing to test. (--collect-only lists the suite without hardware.)"
        )
    if config.getoption("--no-ble") and not os.environ.get(STRIP_HOST_ENV):
        raise pytest.UsageError(f"--no-ble reaches the strip over Wi-Fi only — set {STRIP_HOST_ENV}")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Nothing is gated (bare test strip, clean slate each run) — these markers only order + size timeouts.
    # Smoke first (liveness); destructive last (they tear the shared bond down); pairing-poison dead last
    # (a refused read leaves macOS unable to re-pair, so nothing that pairs may follow).
    def order(it: pytest.Item) -> int:
        if "smoke" in it.keywords:
            return 0
        if "pairing_poison" in it.keywords:
            return 3
        return 2 if "destructive" in it.keywords else 1
    items.sort(key=order)
    if config.getoption("--no-ble"):
        no_ble = pytest.mark.skip(reason="needs BLE; this build has none")
        for item in items:
            if "strip_addr" in item.fixturenames or any(m in item.keywords for m in (*MODES, "window")):
                item.add_marker(no_ble)
    # Per-test timeout so nothing hangs forever — generous for the slow (reset/pair/reboot) tests.
    for item in items:
        if item.get_closest_marker("timeout") is None:
            slow = any(k in item.keywords for k in ("slow", "destructive", "wifi", "cli"))   # wifi: the first joins; cli: a connect per call
            item.add_marker(pytest.mark.timeout(SLOW_TIMEOUT_S if slow else FAST_TIMEOUT_S))


# Clean slate: every run starts factory-reset with no host bond.

async def _forgot_stale_bond(address: str, failure: BaseException) -> bool:
    """A host bond the strip no longer honours blocks the connect — refused outright, or, after a reflash out of
    bonded mode, timing out. Forget it so the caller can retry; False when there's none to blame."""
    if not hostbt.CAN_UNPAIR:
        return False
    if not (bondstate._stale_bond(failure) or await hostbt.has_bond(address)):
        return False
    await hostbt.forget(address)
    return True


async def _clean_slate(address: str) -> None:
    """Wipe the strip to factory + drop any host bond, so a run can't false-pass on leftover state. Any
    build checks for a host bond — a bonded build before this one leaves it — and forgets it."""
    try:
        mode = await detect_mode(address)  # advert mode-byte, else a probe connect — never pairs
    except Exception as e:
        if not await _forgot_stale_bond(address, e):
            raise
        mode = await detect_mode(address)
    for attempt in (1, 2):
        try:
            async with connect(address) as s:
                _, ports = await s.read_info() if mode != "bonded" else (None, proto.PORTS_COUNT)   # bond-gated there
                if ports != proto.PORTS_COUNT:   # the suite's wire mirror is sized for the default build
                    pytest.exit(f"the strip has {ports} outlets; e2e is built for {proto.PORTS_COUNT} (wire.py)", 2)
                await factory_reset(s)     # strip → bonds=0, keys/config wiped, reboots
            break
        except Exception as e:
            if attempt == 1 and await _forgot_stale_bond(address, e):
                continue
            raise
    if hostbt.CAN_UNPAIR and (mode == "bonded" or await hostbt.has_bond(address)):
        await hostbt.forget(address)       # the reset made any host bond stale — this build's, or a bonded one's before
    bondstate.note_clean()                 # strip is unbonded now; skip the next has_bond (System Settings) check


# Reporting: quiet dots on stdout, a live per-test log on disk.

def pytest_sessionstart(session: pytest.Session) -> None:
    global _report_file
    _report_file = session.config.rootpath / _REPORT
    _report_file.write_text("")   # fresh file each run
    addr = session.config.getoption("--strip-addr")
    if addr and not session.config.getoption("collectonly") and not session.config.getoption("--no-ble"):
        asyncio.run(_clean_slate(addr))   # a build without BLE starts from the runner's clean, Wi-Fi-joined slate


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    # One line per test outcome, appended live. Setup failures/skips are reported at the setup phase.
    if _report_file is None:
        return
    if report.when == "call":
        mark = {"passed": "PASS", "failed": "FAIL"}.get(report.outcome, report.outcome.upper())
    elif report.when == "setup" and report.outcome != "passed":
        mark = "SKIP" if report.skipped else "ERROR"
    else:
        return
    line = f"{mark:5} {report.nodeid}"
    tail = (report.longreprtext or "").strip().splitlines()
    if tail:
        line += f"  :: {tail[-1]}"
    with _report_file.open("a") as f:
        f.write(line + "\n")


def pytest_terminal_summary(terminalreporter, exitstatus: int) -> None:
    if _report_file is None:
        return
    counts = {k: len(terminalreporter.stats.get(k, [])) for k in ("passed", "failed", "error", "skipped")}
    header = "  ".join(f"{k}={v}" for k, v in counts.items()) + f"  exit={exitstatus}"
    with _report_file.open("a") as f:
        f.write("\n" + header + "\n")


async def _mode(config: pytest.Config, strip_addr: str) -> str:
    override = config.getoption("--strip-mode")
    if override:
        return override
    if strip_addr not in _MODE_CACHE:
        _MODE_CACHE[strip_addr] = await detect_mode(strip_addr)
    return _MODE_CACHE[strip_addr]


@pytest_asyncio.fixture
async def detected_mode(request: pytest.FixtureRequest, strip_addr: str) -> str:
    return await _mode(request.config, strip_addr)


@pytest_asyncio.fixture(autouse=True)
async def _enforce_mode(request: pytest.FixtureRequest) -> None:
    """Skip a mode-tagged test when the flashed firmware is a different mode — no crash, just a skip. Untagged
    tests never look the mode up, so a test that needs no BLE makes no BLE contact."""
    if not any(m in request.keywords for m in (*MODES, "window")):
        return
    detected_mode = await _mode(request.config, request.config.getoption("--strip-addr"))
    for m in MODES:
        if m in request.keywords and detected_mode != m:
            pytest.skip(f"firmware is {detected_mode}; test needs {m}")
    if "window" in request.keywords and detected_mode == "open":
        pytest.skip("open mode has no enrollment window (pairing/enroll live only in bonded + hmac)")


@pytest_asyncio.fixture(autouse=True)
async def _bond_cache(request: pytest.FixtureRequest):
    """A destructive test may factory-reset or pair directly, so drop the cached bond state afterwards —
    the next `ensure_paired` re-checks live. Non-destructive tests leave the cache (and the bond) intact."""
    yield
    if "destructive" in request.keywords:
        bondstate.invalidate()


@pytest.fixture(scope="session")
def strip_addr(request: pytest.FixtureRequest) -> str:
    addr = request.config.getoption("--strip-addr")
    assert addr, "strip_addr required — enforced in pytest_configure"   # unreachable on a real run
    return addr


async def _enroll_signing(s) -> None:
    """Enroll the suite's key and switch the strip to transparent signing, so the mode-agnostic control
    tests write the same way they do on open/bonded (the transport signs). Re-enrolling is a fw no-op."""
    await s.debug.open_window()
    await s.enroll(SECRET)
    await s.sync_counter()
    s.secret = SECRET


@contextlib.asynccontextmanager
async def _controllable(strip_addr: str, mode: str):
    """A link allowed to control: bonded → authenticated (bond minted once, then reused); hmac → an enrolled
    link that signs writes transparently; open → a plain connect."""
    if mode == "bonded":
        async with ensure_paired(strip_addr) as s:
            yield s
    elif mode == "hmac":
        async with connect(strip_addr) as s:
            await _enroll_signing(s)
            yield s
    else:
        async with connect(strip_addr) as s:
            yield s


@pytest_asyncio.fixture
async def strip(strip_addr: str, detected_mode: str):
    """The workhorse: a connected strip ready to control for the build's mode."""
    async with _controllable(strip_addr, detected_mode) as s:
        yield s


async def _join(config: pytest.Config, address: str, ssid: str, psk: str) -> str:
    """Station-join over the BLE `wifi` characteristic; the advertised name, for mDNS. Skips without one."""
    name = (await find(address)).name
    async with _controllable(address, await _mode(config, address)) as s:
        if not s.has_wifi_setup:
            pytest.skip("the strip takes no Wi-Fi over BLE (BLE-only build, or APP_BLE_WIFI_SETUP off)")
        await s.join_wifi(ssid, psk)
    return name


async def _connected_ip(host: str) -> str | None:
    """The strip's IP once its station is up — fixed for the session, so no per-request mDNS."""
    try:
        ip = socket.gethostbyname(host)
        return ip if WifiClient(ip).get("/v1/wifi").json()["state"] == "connected" else None
    except OSError:
        return None


@pytest.fixture(scope="session")
def wifi_host(request: pytest.FixtureRequest) -> str:
    """Joins the session's clean-slated strip to the bench Wi-Fi once (a build without BLE comes joined); its IP."""
    if request.config.getoption("--no-ble"):
        host = os.environ[STRIP_HOST_ENV]
    else:
        ssid, psk = os.environ.get(WIFI_SSID_ENV), os.environ.get(WIFI_PSK_ENV)
        if not ssid or psk is None:
            pytest.skip(f"set {WIFI_SSID_ENV} and {WIFI_PSK_ENV} to run the Wi-Fi tests")
        name = asyncio.run(_join(request.config, request.config.getoption("--strip-addr"), ssid, psk))
        host = os.environ.get(STRIP_HOST_ENV) or f"{name}.local"
    return asyncio.run(eventually(lambda: _connected_ip(host), f"{host} on the LAN", JOIN_TIMEOUT_S, JOIN_POLL_S))


@pytest.fixture
def wifi(wifi_host: str) -> WifiClient:
    """A LAN client for the strip's security: `hmac` → the suite's key enrolled, writes signed."""
    client = WifiClient(wifi_host)
    if client.get("/v1/info").json()["security"] == "hmac":
        client.write("POST", "/v1/debug", {"command": f"button {PAIRING_HOLD_MS}"})
        time.sleep(PAIRING_HOLD_MS / 1000 + JOIN_POLL_S)
        enrolled = client.write("POST", "/v1/auth/secrets", {"secret": SECRET.hex()})
        assert enrolled.status == 200, enrolled
        client.secret = SECRET
        client.sync_counter()
    return client


@pytest_asyncio.fixture
async def bonded_strip(strip_addr: str):
    """A strip with an established host bond — reused across the run, minted once if absent."""
    async with ensure_paired(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def clean_strip(strip_addr: str):
    """Guaranteed blank slate: factory-reset (all bonds/config wiped) + host forgotten, then a fresh
    unbonded connect. Count-delta tests pair from here to observe 0→1. Destructive + slow."""
    if not hostbt.CAN_UNPAIR:
        pytest.skip(f"no scriptable unpair on this platform ({sys.platform})")
    await ensure_unpaired(strip_addr)
    async with connect(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def unbonded_strip(strip_addr: str):
    """A genuine stranger: strip's bonds wiped + host forgotten, window shut. Destructive + slow."""
    if not hostbt.CAN_UNPAIR:
        pytest.skip(f"no scriptable unpair on this platform ({sys.platform})")
    await ensure_unpaired(strip_addr)
    async with connect(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def enrolled_strip(strip_addr: str):
    """An open+hmac-cmd strip with SECRET enrolled and the counter synced. Re-enrolling is a fw no-op."""
    async with connect(strip_addr) as s:
        await s.debug.open_window()
        await s.enroll(SECRET)
        await s.sync_counter()
        yield s
