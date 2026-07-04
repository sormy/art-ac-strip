"""Fixtures + suite gating for the hardware E2E tests.

Config via env (or --strip-addr): STRIP_ADDR = the strip's BLE address, STRIP_MODE =
open|hmac|bonded (default bonded). Bonded/hmac tests skip unless the flashed mode matches;
destructive tests (factory reset, reboot) skip unless --destructive is given.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from bleak import BleakClient

import hostbt
from harness import Strip, find

MODES = ("open", "hmac", "bonded")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--strip-addr", default=os.environ.get("STRIP_ADDR"))
    parser.addoption("--strip-mode", default=os.environ.get("STRIP_MODE", "bonded"), choices=MODES)
    parser.addoption("--destructive", action="store_true", help="allow factory-reset / reboot tests")


def pytest_configure(config: pytest.Config) -> None:
    for name, desc in {
        "smoke": "1-minute liveness — run these first",
        "main": "core contract: control, state, policy",
        "extended": "lifecycle: window, reboot persistence, notify",
        "regression": "one test per shipped bug — must never come back",
        "bonded": "requires a bonded-mode build",
        "hmac": "requires an open+hmac build",
        "open": "requires an open build",
        "destructive": "factory-resets or reboots the strip; needs --destructive",
        "slow": "seconds-long (button holds, OTA)",
    }.items():
        config.addinivalue_line("markers", f"{name}: {desc}")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    mode = config.getoption("--strip-mode")
    destructive = config.getoption("--destructive")
    for item in items:
        for m in MODES:
            if m in item.keywords and m != mode:
                item.add_marker(pytest.mark.skip(reason=f"needs {m} build (running {mode})"))
        if "destructive" in item.keywords and not destructive:
            item.add_marker(pytest.mark.skip(reason="destructive — pass --destructive to run"))


@pytest.fixture(scope="session")
def strip_addr(request: pytest.FixtureRequest) -> str:
    addr = request.config.getoption("--strip-addr")
    if not addr:
        pytest.skip("no strip address — set STRIP_ADDR or pass --strip-addr")
    return addr


@pytest.fixture(scope="session")
def strip_mode(request: pytest.FixtureRequest) -> str:
    return request.config.getoption("--strip-mode")


@asynccontextmanager
async def _connect(addr: str):
    device = await find(addr)
    async with BleakClient(device) as client:
        s = Strip(client)
        await s.debug.start()
        yield s


@pytest_asyncio.fixture
async def strip(strip_addr: str):
    """A freshly-connected strip with the debug channel live. Fresh per test for isolation.

    On a `bonded` build this assumes a bond already exists for this host (bond once, or run a
    `--destructive` bonding test first); `bonded_strip` establishes one from scratch.
    """
    async with _connect(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def unbonded_strip(request: pytest.FixtureRequest, strip_addr: str):
    """Host bond forgotten, window shut — a genuine stranger. Destructive (drops the host bond)."""
    if not request.config.getoption("--destructive"):
        pytest.skip("forgets the host bond — pass --destructive")
    await hostbt.forget(strip_addr)
    async with _connect(strip_addr) as s:
        yield s


@pytest_asyncio.fixture
async def bonded_strip(request: pytest.FixtureRequest, strip_addr: str):
    """A strip we hold a freshly-minted bond to: forget → open window → Just-Works pair → confirm.

    Destructive (mutates host + strip bond state); leaves the host clean for a re-run.
    """
    if not request.config.getoption("--destructive"):
        pytest.skip("creates a bond — pass --destructive")
    await hostbt.forget(strip_addr)
    async with _connect(strip_addr) as s:
        await hostbt.pair_in_window(s)
        yield s
    await hostbt.forget(strip_addr)
