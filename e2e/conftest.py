"""Fixtures, bond-state management, ordering, and reporting for the hardware E2E tests.

STRIP_ADDR (env or --strip-addr) = the strip's BLE address. Firmware mode (open|hmac|bonded) is
auto-detected, so mode-tagged tests skip themselves on the wrong build.

Every run starts from a clean slate — the strip is factory-reset and the host bond cleared at session
start (`_clean_slate`), so no test false-passes on leftover state. The target is a bare test strip;
nothing is gated. On a bonded build every read/write needs a live bond, so the workhorse `strip` fixture
mints one via `bondstate.ensure_paired` — once, then reused across the run. Bond-WIPING tests (factory
reset / forget) carry `destructive` only so they run last (don't tear the shared bond down mid-suite).

A live per-test report is appended to `.pytest-last.log` (readable while a run is in progress).
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio

import bondstate
import hostbt
from bondstate import ensure_paired, ensure_unpaired
from harness import SECRET, connect, detect_mode, factory_reset

MODES = ("open", "hmac", "bonded")
_MODE_CACHE: dict[str, str] = {}
_REPORT = ".pytest-last.log"
_report_file: Path | None = None
FAST_TIMEOUT_S = 30       # a normal test is connect + a few reads — seconds; cap it so a hang fails fast
SLOW_TIMEOUT_S = 120      # factory reset / pairing / reboot legitimately take tens of seconds


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--strip-addr", default=os.environ.get("STRIP_ADDR"))
    parser.addoption("--strip-mode", default=os.environ.get("STRIP_MODE"), choices=MODES,
                     help="force the firmware mode instead of auto-detecting")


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
    }.items():
        config.addinivalue_line("markers", f"{name}: {desc}")

    if not config.getoption("--strip-addr") and not config.getoption("collectonly"):
        raise pytest.UsageError(
            "e2e drives a real strip over BLE — set STRIP_ADDR=<addr> (or --strip-addr) to run. "
            "No target given, nothing to test. (--collect-only lists the suite without hardware.)"
        )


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
    # Per-test timeout so nothing hangs forever — generous for the slow (reset/pair/reboot) tests.
    for item in items:
        if item.get_closest_marker("timeout") is None:
            slow = "slow" in item.keywords or "destructive" in item.keywords
            item.add_marker(pytest.mark.timeout(SLOW_TIMEOUT_S if slow else FAST_TIMEOUT_S))


# ---- clean slate: every run starts factory-reset with no host bond ------------------------------

async def _clean_slate(address: str) -> None:
    """Wipe the strip to factory + drop any host bond, so a run can't false-pass on leftover state. The
    host forget (macOS System Settings) runs only when a bond can exist — bonded mode, or a stale bond
    that blocks the connect — so open/hmac runs touch no macOS UI."""
    mode = await detect_mode(address)      # advert mode-byte, else a probe connect — never pairs
    for attempt in (1, 2):
        try:
            async with connect(address) as s:
                await factory_reset(s)     # strip → bonds=0, keys/config wiped, reboots
            break
        except Exception as e:             # noqa: BLE001
            if attempt == 1 and hostbt.CAN_UNPAIR and bondstate._stale_bond(e):
                await hostbt.forget(address)   # a stale host bond blocks the connect → clear it, retry
                continue
            raise
    if hostbt.CAN_UNPAIR and mode == "bonded":
        await hostbt.forget(address)       # the factory-reset just made the host's bond stale → clear it
    bondstate.note_clean()                 # strip is unbonded now; skip the next has_bond (System Settings) check


# ---- reporting: quiet dots on stdout, a live per-test log on disk --------------------------------

def pytest_sessionstart(session: pytest.Session) -> None:
    global _report_file
    _report_file = session.config.rootpath / _REPORT
    _report_file.write_text("")   # fresh file each run
    addr = session.config.getoption("--strip-addr")
    if addr and not session.config.getoption("collectonly"):
        asyncio.run(_clean_slate(addr))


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


# ---- mode gating --------------------------------------------------------------------------------

@pytest_asyncio.fixture
async def detected_mode(request: pytest.FixtureRequest, strip_addr: str) -> str:
    override = request.config.getoption("--strip-mode")
    if override:
        return override
    if strip_addr not in _MODE_CACHE:
        _MODE_CACHE[strip_addr] = await detect_mode(strip_addr)
    return _MODE_CACHE[strip_addr]


@pytest_asyncio.fixture(autouse=True)
async def _enforce_mode(request: pytest.FixtureRequest, detected_mode: str) -> None:
    """Skip a mode-tagged test when the flashed firmware is a different mode — no crash, just a skip."""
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


# ---- fixtures -----------------------------------------------------------------------------------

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


@pytest_asyncio.fixture
async def strip(strip_addr: str, detected_mode: str):
    """The workhorse: a connected strip ready to control for the build's mode. bonded → an authenticated
    link (bond minted once, then reused); hmac → an enrolled link that signs writes transparently; open →
    a plain connect."""
    if detected_mode == "bonded":
        async with ensure_paired(strip_addr) as s:
            yield s
    elif detected_mode == "hmac":
        async with connect(strip_addr) as s:
            await _enroll_signing(s)
            yield s
    else:
        async with connect(strip_addr) as s:
            yield s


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
