"""Host-side Bluetooth control the bonding tests can't do over GATT — real hardware only.

  forget(addr)          drop the *host's* stored bond so the next pair is genuinely fresh
  pair_in_window(strip) open the strip's window, then bond by touching an encrypted char, and confirm

There is no API to *trigger* pairing — the OS starts it when an encrypted characteristic is accessed.
So `pair_in_window` opens the strip's window (debug char) and then reads a bond-gated char; the OS
does the rest. Kept unattended per platform:
  macOS   `blueutil --unpair` to forget. The access pops a system pair dialog with no accept API, so a
          background System Events script clicks it — needs Accessibility for the runner (see below).
  Linux   `bluetoothctl remove` to forget; a NoInputNoOutput agent auto-accepts, no prompt.

macOS one-time grant: System Settings → Privacy & Security → Accessibility → enable the process that
runs the tests (Terminal / iTerm / the CI agent). Without it the auto-clicker raises a clear error.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import sys


class HostBtError(RuntimeError):
    """Host BT tooling missing or a forget/pair step failed."""


# Click the pair dialog's accept button, wherever it lives. Returns "ok" once clicked, "" if not yet
# shown, or an error string if Accessibility is denied.
_MAC_CLICK = r"""
tell application "System Events"
  if not UI elements enabled then return "no-accessibility"
  repeat with p in (application processes)
    try
      repeat with w in windows of p
        repeat with b in buttons of w
          if name of b is in {"Pair", "Connect", "Allow", "Accept"} then
            click b
            return "ok"
          end if
        end repeat
      end repeat
    end try
  end repeat
end tell
return ""
"""


async def _mac_accept_pairing() -> None:
    """Poll for the macOS pair dialog and click it, until cancelled (once the bond lands)."""
    while True:
        _, out = await _run("osascript", "-e", _MAC_CLICK, timeout=6.0)
        if "no-accessibility" in out or "not allowed" in out.lower() or "-1719" in out:
            raise HostBtError(
                "macOS auto-pair needs Accessibility: System Settings → Privacy & Security → "
                "Accessibility → enable the terminal/CI process running the tests"
            )
        await asyncio.sleep(0.4)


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
    that read also only *succeeds* once bonded, so it doubles as the confirmation poll. A pair dialog
    appears during this loop; a background System Events clicker accepts it on macOS, a NoInputNoOutput
    agent on Linux — either way unattended.
    """
    st = await strip.debug.open_window()
    if not st.window_open:
        raise HostBtError("window did not open")

    accepter: asyncio.Task | None = None
    if sys.platform.startswith("linux"):
        try:
            await strip.client.pair()   # completes via the registered NoInputNoOutput agent
        except Exception:               # noqa: BLE001 — the read below is the real check
            pass
    elif sys.platform == "darwin":
        accepter = asyncio.create_task(_mac_accept_pairing())   # click the dialog when it pops

    async def _await_bond() -> None:
        while True:
            if accepter is not None and accepter.done() and accepter.exception() is not None:
                raise accepter.exception()   # e.g. Accessibility denied — fail now, not at timeout
            try:
                await strip.read_info()   # bond-gated read → triggers the OS pairing, needs the bond
                return
            except Exception:            # noqa: BLE001 — retry while the OS pairs
                await asyncio.sleep(0.5)

    try:
        await asyncio.wait_for(_await_bond(), timeout)
    except asyncio.TimeoutError as e:
        raise HostBtError(f"did not bond within {timeout:.0f}s — window open? agent/Accessibility set up?") from e
    finally:
        if accepter is not None:
            accepter.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await accepter
    if strip.debug.latest is None or strip.debug.latest.bonds < 1:
        raise HostBtError("bonded read succeeded but strip reports 0 bonds")
