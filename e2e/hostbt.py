"""Host-side Bluetooth control the bonding tests can't do over GATT — real hardware only.

Two things BLE won't do for itself:
  forget(addr)          drop the *host's* stored bond so the next pair is genuinely fresh
  pair_in_window(strip) open the strip's enrollment window, then Just-Works bond to it, and confirm

Platform-specific and OS-version-sensitive — validate on the actual runner:
  macOS   `blueutil --unpair` (brew install blueutil); pairing is implicit on encrypted access
  Linux   `bluetoothctl remove`; pairing via the kernel's default agent (BleakClient.pair())
"""

from __future__ import annotations

import asyncio
import shutil
import sys


class HostBtError(RuntimeError):
    """Host BT tooling missing or a forget/pair step failed."""


async def _run(*argv: str, timeout: float = 20.0) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
    )
    out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    return proc.returncode or 0, out.decode("utf-8", "replace")


def _require(tool: str) -> str:
    if shutil.which(tool) is None:
        raise HostBtError(f"{tool!r} not on PATH — install it on the test runner")
    return tool


async def forget(address: str) -> None:
    """Remove the host's bond for `address`. A no-op (non-zero rc) if it wasn't bonded — fine."""
    if sys.platform == "darwin":
        await _run(_require("blueutil"), "--unpair", address.replace(":", "-").lower())
    elif sys.platform.startswith("linux"):
        await _run(_require("bluetoothctl"), "remove", address.upper())
    else:
        raise HostBtError(f"forget() unsupported on {sys.platform}")


async def pair_in_window(strip, timeout: float = 25.0) -> None:
    """Open the enrollment window (the state line proves it), then Just-Works bond and confirm.

    The confirm is a bond-gated read: `info` is READ_ENC + bond-required, so it succeeds only once the
    link is genuinely bonded — which is also what triggers CoreBluetooth to pair on macOS.
    """
    st = await strip.debug.open_window()
    if not st.window_open:
        raise HostBtError("window did not open")

    try:
        await strip.client.pair()   # Linux: default agent; macOS: often a no-op (pairs on access)
    except Exception:               # noqa: BLE001 — backend-specific; the read below is the real check
        pass

    async def _await_bond() -> None:
        while True:
            try:
                await strip.read_info()
                return
            except Exception:        # noqa: BLE001 — retry while the bond settles
                await asyncio.sleep(0.5)

    try:
        await asyncio.wait_for(_await_bond(), timeout)
    except asyncio.TimeoutError as e:
        raise HostBtError("did not bond within the window — agent registered? window open?") from e
    if strip.debug.latest is None or strip.debug.latest.bonds < 1:
        raise HostBtError("bonded read succeeded but strip reports 0 bonds")
