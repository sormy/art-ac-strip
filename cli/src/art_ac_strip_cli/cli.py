"""Simple argparse CLI: scan, show status, switch outlets, set power-on defaults."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from . import ble_client, protocol as proto, tui
from .protocol import PortDefault

# System policy is what a SYSTEM port resolves to, so it can't itself be SYSTEM.
SYSTEM_POLICY = {"off": PortDefault.OFF, "on": PortDefault.ON, "last": PortDefault.LAST}
# A port may also inherit the system policy via "default".
PORT_POLICY = {**SYSTEM_POLICY, "default": PortDefault.SYSTEM}


def describe_error(e: BaseException) -> str:
    """Readable one-liner even for exceptions with an empty message (bleak/CoreBluetooth, timeouts)."""
    msg = str(e).strip()
    cause = e.__cause__ or e.__context__
    if not msg:                                     # blank message → name it, and surface any cause
        if cause is not None:
            return f"{type(e).__name__}: {describe_error(cause)}"
        return type(e).__name__
    return msg


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        return asyncio.run(_dispatch(args))
    except KeyboardInterrupt:
        return 130


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="art-ac-strip",
                                description="Control an art-ac-strip BLE smart power strip.")
    p.add_argument("-a", "--address", help="BLE address (skip scan)")
    p.add_argument("-t", "--scan-timeout", type=float, default=5.0,
                   help="scan window in seconds (default: 5)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("scan",   help="list strips + advertised status (no connect)")
    sub.add_parser("status", help="show outlet states + power-on defaults (default command)")
    sub.add_parser("ui",     help="interactive arrow-key control (live)")
    for name, helptext in (("on", "turn an outlet on"),
                           ("off", "turn an outlet off"),
                           ("toggle", "flip an outlet")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("port", type=int, help=f"outlet index 0..{proto.PORTS_COUNT - 1}")
    sub.add_parser("all-on",  help="turn every outlet on")
    sub.add_parser("all-off", help="turn every outlet off")
    sp = sub.add_parser("mask", help="set all outlets from a bitmask (e.g. 0x05)")
    sp.add_argument("mask", help="6-bit mask, decimal or 0x-hex")
    sp = sub.add_parser("default", help="set an outlet's power-on policy")
    sp.add_argument("port", type=int, help=f"outlet index 0..{proto.PORTS_COUNT - 1}")
    sp.add_argument("policy", choices=list(PORT_POLICY),
                    help="power-on behaviour ('default' inherits the system policy)")
    sp = sub.add_parser("default-policy", help="set the system policy that 'default' outlets inherit")
    sp.add_argument("policy", choices=list(SYSTEM_POLICY), help="system power-on behaviour")
    sub.add_parser("version", help="print the running firmware version")
    sub.add_parser("hold", help="connect and keep the link open (Ctrl-C to release); no reads/writes")
    sp = sub.add_parser("ota", help="push a firmware .bin over BLE, then reboot")
    sp.add_argument("file", help="path to firmware/.build/release/art-ac-strip.bin")
    return p.parse_args(argv)


def render_status(serial: str, mask: int, defaults: proto.Defaults) -> str:
    states = proto.port_states(mask)
    header = f"{serial or 'art-ac-strip'}   {sum(states)}/{proto.PORTS_COUNT} outlets on"
    rows = ["port  state  default", "----  -----  -------"]
    for i in range(proto.PORTS_COUNT):
        rows.append(f"  {i}   {'ON ' if states[i] else 'off'}    {defaults.per_port[i].name}")
    rows.append(f"system default: {defaults.system.name}")
    return "\n".join([header, *rows])


def render_scan(found: list[ble_client.Found]) -> str:
    if not found:
        return "no art-ac-strip devices found"
    rows = []
    for f in found:
        if f.status_mask is None:
            badge = "status: n/a"
        else:
            badge = "outlets " + "".join("●" if s else "○" for s in proto.port_states(f.status_mask))
        rows.append(f"{f.name}  @{f.address}   {badge}")
    return "\n".join(rows)


def _parse_mask(text: str) -> int:
    return int(text, 0)


async def _dispatch(args: argparse.Namespace) -> int:
    cmd = args.cmd or "status"
    if cmd == "scan":
        print(render_scan(await ble_client.scan(args.scan_timeout)))
        return 0
    if cmd == "ota" and not os.path.isfile(args.file):
        print(f"error: no such file: {args.file}", file=sys.stderr)
        return 1

    address = args.address or await _pick_address(args.scan_timeout)
    if address is None:
        return 2
    if cmd == "ota":
        return await _ota(address, args.file)                # owns its own connect + retry loop
    try:
        async with ble_client.connect(address) as strip:
            if cmd == "version":
                print(await strip.read_version())
            elif cmd == "hold":
                await _hold(strip)
            elif cmd == "ui":
                await tui.run(strip)
            else:
                await _apply(cmd, args, strip)
                await _show_status(strip)
    except Exception as e:                                   # noqa: BLE001 — bleak/value errors
        print(f"error: {describe_error(e)}", file=sys.stderr)
        return 1
    return 0


_HOLD_PING_SEC = 1.0


async def _hold(strip: ble_client.StripClient) -> None:
    """Keep the link alive with a periodic DIS read (unencrypted, protocol-agnostic) until drop/Ctrl-C."""
    print(f"holding link to {strip.address} — Ctrl-C to release", file=sys.stderr)
    while not strip.disconnected.is_set():
        try:
            await strip.read_version()          # keep-alive; prevents an idle link from being dropped
        except Exception:                       # noqa: BLE001 — link gone
            break
        await asyncio.sleep(_HOLD_PING_SEC)
    print("link dropped", file=sys.stderr)


_OTA_ATTEMPTS = 10
_OTA_RETRY_SLEEP_SEC = 2.0


async def _ota(address: str, path: str) -> int:
    """Push a firmware image, retrying the whole transfer on a dropped link.

    A failed attempt never stages or boots a partial image (the device validates inside END before
    touching its boot partition), and each retry re-BEGINs, which re-erases the slot — so retrying is
    always safe.
    """
    size = os.path.getsize(path)
    print(f"updating from {path} ({size} bytes)…", file=sys.stderr)
    width = 30

    def progress(sent: int, total: int) -> None:
        filled = sent * width // total
        bar = "#" * filled + "." * (width - filled)
        print(f"\r  [{bar}] {sent * 100 // total:3d}%", end="", file=sys.stderr, flush=True)

    for attempt in range(1, _OTA_ATTEMPTS + 1):
        try:
            async with ble_client.connect(address) as strip:
                rebooted = await strip.update_firmware(path, progress)
            if rebooted:
                print("\n  staged & validated — device rebooting into the new image", file=sys.stderr)
            else:
                print("\n  staged & validated — power-cycle the strip to boot the new image",
                      file=sys.stderr)
            return 0
        except Exception as e:                               # noqa: BLE001 — bleak/link errors
            if attempt == _OTA_ATTEMPTS:
                print(f"\nerror: OTA failed after {attempt} attempts: {describe_error(e)}",
                      file=sys.stderr)
                return 1
            print(f"\n  attempt {attempt}/{_OTA_ATTEMPTS} failed ({describe_error(e)}); reconnecting…",
                  file=sys.stderr)
            await asyncio.sleep(_OTA_RETRY_SLEEP_SEC)
    return 1  # pragma: no cover — unreachable; the loop always returns or raises


async def _apply(cmd: str, args: argparse.Namespace, strip: ble_client.StripClient) -> None:
    if cmd == "status":
        return
    if cmd == "on":
        await strip.set_port(args.port, True)
    elif cmd == "off":
        await strip.set_port(args.port, False)
    elif cmd == "toggle":
        await strip.toggle(args.port)
    elif cmd == "all-on":
        await strip.all_on()
    elif cmd == "all-off":
        await strip.all_off()
    elif cmd == "mask":
        await strip.set_mask(_parse_mask(args.mask))
    elif cmd == "default":
        await strip.set_default(args.port, PORT_POLICY[args.policy])
    elif cmd == "default-policy":
        await strip.set_system_default(SYSTEM_POLICY[args.policy])


async def _show_status(strip: ble_client.StripClient) -> None:
    try:
        serial = await strip.read_serial()
    except Exception:                                        # noqa: BLE001 — DIS optional
        serial = ""
    print(render_status(serial, await strip.read_status(), await strip.read_defaults()))


async def _pick_address(scan_timeout: float) -> str | None:
    print(f"scanning {scan_timeout:.0f}s for {proto.ADV_NAME_PREFIX}* …", file=sys.stderr)
    found = await ble_client.scan(scan_timeout)
    if not found:
        print("no art-ac-strip devices found", file=sys.stderr)
        return None
    if len(found) == 1:
        print(f"found {found[0].name}  @{found[0].address}", file=sys.stderr)
        return found[0].address
    for i, f in enumerate(found):
        print(f"  [{i}] {f.name}  @{f.address}", file=sys.stderr)
    try:
        return found[int(input("pick: "))].address
    except (ValueError, IndexError, EOFError):
        print("invalid selection", file=sys.stderr)
        return None
