"""Host-side Bluetooth control the bonding tests can't do over GATT — real hardware only.

  forget(addr)          drop the *host's* stored bond so the next pair is genuinely fresh
  pair_in_window(strip) open the strip's window, then bond by touching an encrypted char, and confirm

There is no API to *trigger* pairing — the OS starts it when an encrypted characteristic is accessed.
So `pair_in_window` opens the strip's window (debug char) and then reads a bond-gated char; the OS
does the rest. What that costs differs by runner:
  macOS   `blueutil --unpair` to forget. The access pops a **system pair dialog a human must click**
          (Just Works still prompts) — so first-pair on a Mac is interactive; it can't be auto-acked.
  Linux   `bluetoothctl remove` to forget. With a registered NoInputNoOutput agent the bond completes
          with no prompt — this is the runner for unattended bonding (e.g. the HA host).
"""

from __future__ import annotations

import asyncio
import shutil
import sys


class HostBtError(RuntimeError):
    """Host BT tooling missing or a forget/pair step failed."""


def needs_human_pairing() -> bool:
    """macOS shows a pair dialog no API can accept → the tester must click it once."""
    return sys.platform == "darwin"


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


async def pair_in_window(strip, timeout: float = 30.0) -> None:
    """Open the strip's window, then bond by accessing a bond-gated char and confirm.

    No explicit trigger exists: the OS starts pairing when the encrypted `info` read below runs — and
    that read also only *succeeds* once bonded, so it doubles as the confirmation poll. On macOS a
    pair dialog appears during this loop; the tester clicks it (see `needs_human_pairing`). On Linux a
    NoInputNoOutput agent auto-accepts. `client.pair()` is attempted only where it means something.
    """
    st = await strip.debug.open_window()
    if not st.window_open:
        raise HostBtError("window did not open")

    if sys.platform.startswith("linux"):
        try:
            await strip.client.pair()   # completes via the registered default agent
        except Exception:               # noqa: BLE001 — the read below is the real check
            pass
    elif needs_human_pairing():
        print("\n>>> macOS: click 'Pair' in the Bluetooth dialog to bond <<<", flush=True)

    async def _await_bond() -> None:
        while True:
            try:
                await strip.read_info()   # bond-gated read → triggers the OS pairing, needs the bond
                return
            except Exception:            # noqa: BLE001 — retry while the OS pairs
                await asyncio.sleep(0.5)

    try:
        await asyncio.wait_for(_await_bond(), timeout)
    except asyncio.TimeoutError as e:
        hint = "click the macOS pair dialog?" if needs_human_pairing() else "agent registered? window open?"
        raise HostBtError(f"did not bond within {timeout:.0f}s — {hint}") from e
    if strip.debug.latest is None or strip.debug.latest.bonds < 1:
        raise HostBtError("bonded read succeeded but strip reports 0 bonds")
