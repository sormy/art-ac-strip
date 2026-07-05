"""Host-side Bluetooth the bonding tests can't do over GATT — real hardware only.

  forget(addr)          drop the host's stored bond so the next pair is genuinely fresh
  pair_in_window(strip) open the strip's window, bond by touching an encrypted char, and confirm

Pairing has no trigger API — the OS starts it when an encrypted characteristic is accessed; unpairing
has none either. Linux: a NoInputNoOutput agent auto-accepts, `bluetoothctl remove` forgets. macOS:
the suite clicks the consent dialog and drives System Settings to forget, both via System Events
(Accessibility + Automation). Setup: e2e/README.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import subprocess
import sys
from pathlib import Path


PAIR_TIMEOUT_S = 30.0     # auto-accept bonds in ~5s; 30 covers a slow dialog/handshake, then fails fast
CLICK_TIMEOUT_S = 2.5     # the Return keystroke returns at once; this only caps a wedged osascript
ACCEPT_POLL_S = 0.4       # gap between polls while waiting for the dialog to appear
ACCEPT_RETRY_S = 1.0      # back off after pressing Return so the bond confirms before a redundant re-press
RUN_TIMEOUT_S = 20.0      # default subprocess cap
FORGET_TIMEOUT_S = 30.0   # osascript drives System Settings — reveal + navigate + confirm (~5s typical)
CAN_UNPAIR = sys.platform.startswith("linux") or sys.platform == "darwin"
_FORGET_SCRIPT = Path(__file__).with_name("forget-strip.applescript")


class HostBtError(RuntimeError):
    """Host BT tooling missing or a forget/pair step failed."""


# Accept the pair dialog. macOS shows the Bluetooth "Connection Request" alert from BluetoothUIServer;
# Connect is its default button. While that modal is up the app doesn't service accessibility messages,
# so ANY AX touching it — including `exists application process` — blocks ~14s (kAXErrorCannotComplete).
# HID events go through the window server instead, which is why a hand-click is instant. So we touch no
# BluetoothUIServer AX: the caller gates on `pgrep` (a plain process check, no AX), and this just fires a
# Return keystroke (HID) that the alert, being key on appearance, routes to its default Connect button.
_MAC_CLICK = r"""
tell application "System Events"
  if not UI elements enabled then return "no-accessibility"
  key code 36
  return "ok"
end tell
"""


def _tty_notice(msg: str) -> None:
    """Write to the controlling terminal — pytest captures stdout, so a live prompt must bypass it."""
    try:
        with open("/dev/tty", "w") as tty:
            tty.write(msg)
            tty.flush()
    except OSError:
        print(msg, flush=True)   # no controlling tty (headless CI) — captured stdout is the best we have


async def _mac_accept_pairing() -> None:
    """Best-effort: auto-accept the pair dialog if the terminal has Accessibility; otherwise prompt the
    user to click it. Never fails — the bond lands the same way, confirmed by the read poll in the caller.

    Gate on `pgrep` (a plain process check) rather than any AX call: while BluetoothUIServer's modal is up
    it doesn't answer accessibility messages, so `exists application process` etc. would block ~14s.
    """
    prompted = False
    while True:
        rc, _ = await _run("pgrep", "-x", "BluetoothUIServer", timeout=RUN_TIMEOUT_S)
        if rc != 0:   # no dialog yet — poll for it
            await asyncio.sleep(ACCEPT_POLL_S)
            continue
        try:
            _, out = await _run("osascript", "-e", _MAC_CLICK, timeout=CLICK_TIMEOUT_S)
        except asyncio.TimeoutError:
            out = ""
        if ("no-accessibility" in out or "not allowed" in out.lower() or "-1719" in out) and not prompted:
            _tty_notice(">>> click 'Connect' on the macOS dialog (auto-click setup: e2e/README.md)\n")
            prompted = True
        await asyncio.sleep(ACCEPT_RETRY_S)   # one press should accept; let the bond confirm before re-pressing


async def _run(*argv: str, timeout: float = RUN_TIMEOUT_S) -> tuple[int, str]:
    # Run the child in a worker thread (blocking subprocess.run), NOT asyncio's subprocess: the
    # pytest-asyncio event loop on this Python doesn't support asyncio subprocesses, so
    # create_subprocess_exec silently hangs there — that's why forget/pair no-op'd under pytest.
    def _blocking() -> tuple[int, str]:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout)
        return p.returncode, p.stdout
    try:
        return await asyncio.to_thread(_blocking)
    except subprocess.TimeoutExpired as e:
        raise asyncio.TimeoutError from e


def _require(tool: str) -> str:
    if shutil.which(tool) is None:
        raise HostBtError(f"{tool!r} not on PATH — install it on the test runner")
    return tool


async def forget(address: str) -> None:
    """Drop the host's bond so the next pair is fresh.

    Linux: bluetoothctl remove. macOS: drive System Settings > Bluetooth to forget every
    art-ac-strip-* device — the CoreBluetooth UUID never appears in that UI, so we match
    by advertised name (address is unused). macOS needs the running terminal's
    Accessibility + Automation grants (e2e/README.md).
    """
    if sys.platform.startswith("linux"):
        await _run(_require("bluetoothctl"), "remove", address.upper())
        return
    if sys.platform == "darwin":
        rc, out = await _run(_require("osascript"), str(_FORGET_SCRIPT), timeout=FORGET_TIMEOUT_S)
        if rc != 0:
            raise HostBtError(f"macOS forget failed: {out.strip()}")
        return
    raise HostBtError(f"no scriptable BLE unpair on {sys.platform}")


async def has_bond(address: str) -> bool:
    """Is there a host↔strip bond, checked WITHOUT touching BLE (a bond-gated read would raise the pair
    dialog). Linux: `bluetoothctl info`. macOS: whether an art-ac-strip-* device is listed in System
    Settings > Bluetooth — CoreBluetooth exposes no bond-state query, so the device list is the only
    dialog-free signal (see e2e/README.md)."""
    if sys.platform.startswith("linux"):
        _, out = await _run(_require("bluetoothctl"), "info", address.upper())
        low = out.lower()
        return "bonded: yes" in low or "paired: yes" in low
    if sys.platform == "darwin":
        rc, out = await _run(_require("osascript"), str(_FORGET_SCRIPT), "check", timeout=FORGET_TIMEOUT_S)
        if rc != 0:
            raise HostBtError(f"macOS bond check failed: {out.strip()}")
        return out.strip() == "bonded"
    raise HostBtError(f"no bond check on {sys.platform}")


async def pair_in_window(strip, timeout: float = PAIR_TIMEOUT_S) -> None:
    """Open the strip's window, then bond by accessing a bond-gated char and confirm.

    No explicit trigger exists: the OS starts pairing when the encrypted `info` read below runs — and
    that read also only *succeeds* once bonded, so it doubles as the confirmation poll. A pair dialog
    appears during this loop; a background accepter presses Return on macOS, a NoInputNoOutput agent on
    Linux — either way unattended.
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
        accepter = asyncio.create_task(_mac_accept_pairing())   # auto-accepts; prompts only if Accessibility is off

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
        raise HostBtError(f"did not bond within {timeout:.0f}s — was the Pair dialog clicked? window open?") from e
    finally:
        if accepter is not None:
            accepter.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await accepter
    st = await strip.debug.refresh()   # latest may predate the bond — read it fresh
    if st is None or st.bonds < 1:
        raise HostBtError("bonded read succeeded but strip reports 0 bonds")
