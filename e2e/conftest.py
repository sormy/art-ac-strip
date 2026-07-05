"""Fixtures + suite gating for the hardware E2E tests.

Config via env (or --strip-addr): STRIP_ADDR = the strip's BLE address. The firmware mode
(open|hmac|bonded) is **auto-detected** from the advert + the counter char, so bonded/hmac tests
skip themselves on the wrong build instead of failing — no flag to get wrong (--strip-mode forces it
if detection is flaky). Destructive tests (factory reset, reboot) skip unless --destructive is given.
"""

from __future__ import annotations

import os

import pytest
import pytest_asyncio

import hostbt
from harness import SECRET, connect, detect_mode, factory_reset

MODES = ("open", "hmac", "bonded")
_MODE_CACHE: dict[str, str] = {}


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--strip-addr", default=os.environ.get("STRIP_ADDR"))
    parser.addoption("--strip-mode", default=os.environ.get("STRIP_MODE"), choices=MODES,
                     help="force the firmware mode instead of auto-detecting")
    parser.addoption("--destructive", action="store_true", help="allow factory-reset / reboot tests")


def pytest_configure(config: pytest.Config) -> None:
    for name, desc in {
        "smoke": "1-minute liveness — run these first",
        "main": "core contract: control, state, policy",
        "extended": "lifecycle: window, reboot persistence, notify",
        "regression": "one test per shipped bug — must never come back",
        "bonded": "requires a bonded-mode build",
        "hmac": "requires an open+hmac-cmd build",
        "open": "requires an open build",
        "destructive": "wipes/creates bonds or factory-resets (NOT mere reboot); needs --destructive",
        "slow": "seconds-long (button holds, OTA)",
    }.items():
        config.addinivalue_line("markers", f"{name}: {desc}")

    # These tests drive a real strip over BLE. No target = nothing to test — die loudly with the fix,
    # don't skip 47 tests silently. --collect-only still lists them without hardware.
    if not config.getoption("--strip-addr") and not config.getoption("collectonly"):
        raise pytest.UsageError(
            "e2e drives a real strip over BLE — set STRIP_ADDR=<addr> (or --strip-addr) to run. "
            "No target given, nothing to test. (--collect-only lists the suite without hardware.)"
        )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    # Mode gating is runtime (needs a live scan) — see _enforce_mode. Only the destructive flag,
    # which is knowable at collection, is applied here.
    if config.getoption("--destructive"):
        return
    skip = pytest.mark.skip(reason="destructive — pass --destructive to run")
    for item in items:
        if "destructive" in item.keywords:
            item.add_marker(skip)


def pytest_terminal_summary(terminalreporter, exitstatus: int) -> None:
    """Write a concise pass/fail/skip summary to .pytest-last.log for out-of-band review."""
    tr = terminalreporter
    counts = {k: len(tr.stats.get(k, [])) for k in ("passed", "failed", "error", "skipped")}
    lines = ["  ".join(f"{k}={v}" for k, v in counts.items()) + f"  exit={exitstatus}"]
    for k in ("failed", "error"):
        for rep in tr.stats.get(k, []):
            tail = (rep.longreprtext or "").strip().splitlines()
            lines.append(f"{k.upper()}: {rep.nodeid} :: {tail[-1] if tail else '?'}")
    for rep in tr.stats.get("skipped", []):
        reason = rep.longrepr[2] if isinstance(rep.longrepr, tuple) else str(rep.longrepr)
        lines.append(f"SKIP: {rep.nodeid} :: {reason}")
    (tr.config.rootpath / ".pytest-last.log").write_text("\n".join(lines) + "\n")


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


@pytest.fixture(scope="session")
def strip_addr(request: pytest.FixtureRequest) -> str:
    addr = request.config.getoption("--strip-addr")
    assert addr, "strip_addr required — enforced in pytest_configure"   # unreachable on a real run
    return addr


@pytest_asyncio.fixture
async def strip(strip_addr: str):
    """A freshly-connected strip with the debug channel live. Fresh per test for isolation.

    On a `bonded` build this assumes a bond already exists for this host (bond once, or run a
    `--destructive` bonding test first); `bonded_strip` establishes one from scratch.
    """
    async with connect(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def unbonded_strip(request: pytest.FixtureRequest, strip_addr: str):
    """Host bond forgotten, window shut — a genuine stranger. Destructive (drops the host bond)."""
    if not request.config.getoption("--destructive"):
        pytest.skip("forgets the host bond — pass --destructive")
    if not hostbt.CAN_UNPAIR:
        pytest.skip("needs a scriptable local unpair — run on Linux")
    await hostbt.forget(strip_addr)
    async with connect(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def bonded_strip(request: pytest.FixtureRequest, strip_addr: str):
    """A strip we hold a freshly-minted bond to: forget → open window → Just-Works pair → confirm.

    Destructive (mutates host + strip bond state); leaves the host clean for a re-run.
    """
    if not request.config.getoption("--destructive"):
        pytest.skip("creates a bond — pass --destructive")
    if not hostbt.CAN_UNPAIR:
        pytest.skip("needs a scriptable local unpair — run on Linux")
    await hostbt.forget(strip_addr)
    async with connect(strip_addr) as s:
        await hostbt.pair_in_window(s)
        yield s
    await hostbt.forget(strip_addr)


@pytest_asyncio.fixture
async def enrolled_strip(request: pytest.FixtureRequest, strip_addr: str):
    """An open+hmac-cmd strip with SECRET enrolled and the counter synced. Destructive (persists a secret).

    Re-enrolling the same key is a firmware no-op, so re-runs don't grow the table.
    """
    if not request.config.getoption("--destructive"):
        pytest.skip("enrolls a key — pass --destructive")
    async with connect(strip_addr) as s:
        await s.debug.open_window()
        await s.enroll(SECRET)
        await s.sync_counter()
        yield s


@pytest_asyncio.fixture
async def clean_strip(request: pytest.FixtureRequest, strip_addr: str):
    """Guaranteed blank slate: factory-reset the strip (bonds wiped) + forget the host bond.

    Count-delta tests need this — with a stale strip-side bond, re-pairing is a delete+re-add, not an
    increment. Destructive + slow (a factory-length hold + reboot).
    """
    if not request.config.getoption("--destructive"):
        pytest.skip("factory-resets the strip — pass --destructive")
    if not hostbt.CAN_UNPAIR:
        pytest.skip("needs a scriptable local unpair — run on Linux")
    async with connect(strip_addr) as s:
        await factory_reset(s)   # reboots; the link dies (bleak suppresses the disconnect error)
    await hostbt.forget(strip_addr)
    async with connect(strip_addr) as s2:
        yield s2
