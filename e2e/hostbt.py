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

from bleak import BleakScanner

import wire as proto

PAIR_TIMEOUT_S = 30.0     # auto-accept bonds in ~5s; 30 covers a slow dialog/handshake, then fails fast
PAIR_IN_WINDOW_ATTEMPTS = 2   # a REPEAT_PAIRING / marginal-link pair drops now and then — re-open + retry
PAIR_REOPEN_S = 2.0       # settle between attempts so macOS shows a fresh dialog
CLICK_TIMEOUT_S = 2.5     # the Return keystroke returns at once; this only caps a wedged osascript
ACCEPT_POLL_S = 0.4       # gap between polls while waiting for the dialog to appear
ACCEPT_RETRY_S = 1.0      # back off after pressing Return so the bond confirms before a redundant re-press
RUN_TIMEOUT_S = 20.0      # default subprocess cap
TIMED_OUT_RC = 124        # what timeout(1) exits with
SETTINGS_TIMEOUT_S = 30.0   # osascript drives System Settings — reveal + navigate + confirm (~5s typical)
SETTINGS_ATTEMPTS = 4       # System Settings' SwiftUI tree races us mid-navigation → transient guard errors
FORGET_RETRY_S = 1.5      # let System Settings settle before re-driving it
CAN_UNPAIR = sys.platform.startswith("linux") or sys.platform == "darwin"
_FORGET_SCRIPT = Path(__file__).with_name("forget-strip.applescript")
NAME_LOOKUP_TIMEOUT_S = 10.0   # one advert from a strip in range
_names: dict[str, str] = {}   # address → advertised name, looked up once per run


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

# ESC = Cancel. A bond-gated read to an unbonded strip makes macOS pop a pairing dialog; dismiss it so it
# doesn't linger and get wrongly Return-accepted by a later pair.
_MAC_ESC = r"""
tell application "System Events"
  if not UI elements enabled then return "no-accessibility"
  key code 53
  return "ok"
end tell
"""


async def cancel_pairing_dialog() -> None:
    """Dismiss any macOS pairing dialog left up by a bond-gated read. No-op elsewhere or if none is showing."""
    if sys.platform != "darwin":
        return
    rc, _ = await _run("pgrep", "-x", "BluetoothUIServer", timeout=RUN_TIMEOUT_S)
    if rc != 0:
        return
    with contextlib.suppress(asyncio.TimeoutError):
        await _run("osascript", "-e", _MAC_ESC, timeout=CLICK_TIMEOUT_S)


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
        except TimeoutError:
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
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=timeout, check=False)
        return p.returncode, p.stdout
    try:
        return await asyncio.to_thread(_blocking)
    except subprocess.TimeoutExpired:   # a failed attempt, so callers' retries (a hung System Settings) apply
        return TIMED_OUT_RC, f"{argv[0]} timed out after {timeout:.0f}s"


def _require(tool: str) -> str:
    if shutil.which(tool) is None:
        raise HostBtError(f"{tool!r} not on PATH — install it on the test runner")
    return tool


async def forget(address: str) -> None:
    """Drop the host's bond so the next pair is fresh.

    Linux: bluetoothctl remove. macOS: drive System Settings > Bluetooth to forget this strip
    only — the CoreBluetooth UUID never appears in that UI, so it's matched by its advertised
    name. macOS needs the running terminal's Accessibility + Automation grants (e2e/README.md).
    """
    if sys.platform.startswith("linux"):
        await _run(_require("bluetoothctl"), "remove", address.upper())
        return
    if sys.platform == "darwin":
        await _settings_script("forget", "forget", await _strip_name(address))
        return
    raise HostBtError(f"no scriptable BLE unpair on {sys.platform}")


async def _strip_name(address: str) -> str:
    """The strip's advertised name, art-ac-strip-<id>: System Settings lists devices by name only."""
    if address not in _names:
        device = await BleakScanner.find_device_by_address(address, timeout=NAME_LOOKUP_TIMEOUT_S)
        name = (device.name or "") if device else ""
        if not name.startswith(f"{proto.NAME_PREFIX}-"):
            raise HostBtError(f"{address}: no strip advertising there, so no name to match in System Settings")
        _names[address] = name
    return _names[address]


async def _settings_script(what: str, *args: str) -> str:
    """Run the System Settings script; its output. Its SwiftUI tree races us mid-navigation (a row found
    before its ⓘ button renders, a stale sheet) or hangs → a transient failure. Re-running from scratch
    clears it, and every action is idempotent ("no strip listed" is success), so retries are safe."""
    last = ""
    for _ in range(SETTINGS_ATTEMPTS):
        rc, out = await _run(_require("osascript"), str(_FORGET_SCRIPT), *args, timeout=SETTINGS_TIMEOUT_S)
        if rc == 0:
            return out.strip()
        last = out.strip()
        await asyncio.sleep(FORGET_RETRY_S)
    raise HostBtError(f"macOS {what} failed after {SETTINGS_ATTEMPTS} tries: {last}")


async def has_bond(address: str) -> bool:
    """Is there a host↔strip bond, checked WITHOUT touching BLE (a bond-gated read would raise the pair
    dialog). Linux: `bluetoothctl info`. macOS: whether this strip's name is listed in System
    Settings > Bluetooth — CoreBluetooth exposes no bond-state query, so the device list is the only
    dialog-free signal (see e2e/README.md)."""
    if sys.platform.startswith("linux"):
        _, out = await _run(_require("bluetoothctl"), "info", address.upper())
        low = out.lower()
        return "bonded: yes" in low or "paired: yes" in low
    if sys.platform == "darwin":
        return await _settings_script("bond check", "check", await _strip_name(address)) == "bonded"
    raise HostBtError(f"no bond check on {sys.platform}")


async def pair_in_window(strip, timeout: float = PAIR_TIMEOUT_S) -> None:
    """Open the strip's window, then bond by accessing a bond-gated char and confirm.

    No explicit trigger exists: the OS starts pairing when the encrypted `info` read below runs — and
    that read also only *succeeds* once bonded, so it doubles as the confirmation poll. A pair dialog
    appears during this loop; a background accepter presses Return on macOS, a NoInputNoOutput agent on
    Linux — either way unattended.
    """
    async def _await_bond() -> None:
        while True:
            try:
                await strip.read_info()   # bond-gated read → triggers the OS pairing, needs the bond
                return
            except Exception:            # noqa: BLE001 — retry while the OS pairs
                await asyncio.sleep(0.5)

    last = "no attempt"
    for _ in range(PAIR_IN_WINDOW_ATTEMPTS):
        st = await strip.debug.open_window()
        if not st.window_open:
            raise HostBtError("window did not open")
        accepter: asyncio.Task | None = None
        if sys.platform.startswith("linux"):
            with contextlib.suppress(Exception):   # the read below is the real check
                await strip.client.pair()   # completes via the registered NoInputNoOutput agent
        elif sys.platform == "darwin":
            accepter = asyncio.create_task(_mac_accept_pairing())   # auto-accepts; prompts if Accessibility off
        try:
            await asyncio.wait_for(_await_bond(), timeout)
            st = await strip.debug.refresh()   # latest may predate the bond — read it fresh
            if st is None or st.bonds < 1:
                raise HostBtError("bonded read succeeded but strip reports 0 bonds")
            return
        except (TimeoutError, HostBtError) as e:
            last = str(e) or type(e).__name__
        finally:
            if accepter is not None:
                accepter.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await accepter
        await cancel_pairing_dialog()   # clear a stuck dialog, then let macOS reset before a fresh attempt
        await asyncio.sleep(PAIR_REOPEN_S)
    raise HostBtError(f"did not bond after {PAIR_IN_WINDOW_ATTEMPTS} tries — last: {last}")
