"""Simple argparse CLI: scan, show status, switch outlets, set power-on policies."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys

from . import ble_client, keystore, protocol as proto, tui
from .protocol import PortPowerOnPolicy

# Commands that only read (status is the default) — they don't need the open+hmac-cmd handshake.
_READONLY = frozenset({"status", "version", "hold", "logs"})

# The system policy is what an INHERIT port resolves to, so it can't itself be INHERIT.
SYSTEM_POLICY = {"off": PortPowerOnPolicy.OFF, "on": PortPowerOnPolicy.ON, "last": PortPowerOnPolicy.LAST}
# A port may also follow the system policy via "system" (wire value INHERIT).
PORT_POLICY = {**SYSTEM_POLICY, "system": PortPowerOnPolicy.INHERIT}


def describe_error(e: BaseException) -> str:
    """Readable one-liner even for exceptions with an empty message (bleak/CoreBluetooth, timeouts)."""
    msg = str(e).strip()
    cause = e.__cause__ or e.__context__
    if not msg:  # blank message → name it, and surface any cause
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
    p = argparse.ArgumentParser(prog="art-ac-strip", description="Control an art-ac-strip BLE smart power strip.")
    p.add_argument("-a", "--address", help="BLE address (skip scan)")
    p.add_argument("-t", "--scan-timeout", type=float, default=5.0, help="scan window in seconds (default: 5)")
    p.add_argument("-k", "--key", help="open+hmac-cmd secret as hex (else $ART_AC_STRIP_KEY, else the saved one)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("scan", help="list strips + advertised status (no connect)")
    sub.add_parser("status", help="show outlet states + power-on policies (default command)")
    sub.add_parser("ui", help="interactive arrow-key control (live)")
    for name, helptext in (("on", "turn an outlet on"), ("off", "turn an outlet off"), ("toggle", "flip an outlet")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("port", type=int, help="outlet index (0-based)")
    sub.add_parser("all-on", help="turn every outlet on")
    sub.add_parser("all-off", help="turn every outlet off")
    sp = sub.add_parser("mask", help="set all outlets from a bitmask (e.g. 0x05)")
    sp.add_argument("mask", help="outlet bitmask, decimal or 0x-hex (bulk mask caps at 16 outlets)")
    sp = sub.add_parser("port-policy", help="set an outlet's power-on policy")
    sp.add_argument("port", type=int, help="outlet index (0-based)")
    sp.add_argument("policy", choices=list(PORT_POLICY), help="power-on behaviour ('system' follows the system policy)")
    sp = sub.add_parser("system-policy", help="set the system policy that 'system' outlets follow")
    sp.add_argument("policy", choices=list(SYSTEM_POLICY), help="system power-on behaviour")
    sp = sub.add_parser("name", help="show the strip's name, or set or clear it")
    group = sp.add_mutually_exclusive_group()
    group.add_argument("name", nargs="?", help=f"new name: 1-{proto.NAME_MAX_LEN} bytes of UTF-8")
    group.add_argument("--clear", action="store_true", help="drop the name")
    sub.add_parser("enroll", help="enroll an open+hmac-cmd secret (hold the button first); saves it locally")
    sub.add_parser("version", help="print the running firmware version")
    sub.add_parser("hold", help="connect and keep the link open (Ctrl-C to release); no reads/writes")
    sub.add_parser("logs", help="stream the firmware log over BLE (debug builds; Ctrl-C to stop)")
    sp = sub.add_parser("ota", help="push a firmware .bin over BLE, then reboot")
    sp.add_argument("file", help="path to firmware/.build/release/art-ac-strip.bin")
    return p.parse_args(argv)


def label(device_id: str, name: str | None) -> str:
    """How a strip is shown: its name beside the fixed id, or the id alone."""
    return f"{name} ({device_id})" if name else device_id


def render_status(serial: str, name: str | None, mask: int, policy: proto.PowerOnPolicy, port_count: int) -> str:
    states = proto.port_states(mask, port_count)
    header = f"{label(serial or 'art-ac-strip', name)}   {sum(states)}/{port_count} outlets on"
    rows = ["port  state  policy", "----  -----  ------"]
    for i in range(port_count):
        rows.append(f"{i:>4}  {'ON ' if states[i] else 'off'}    {policy.per_port[i].name}")
    rows.append(f"system policy: {policy.system.name}")
    return "\n".join([header, *rows])


def render_scan(found: list[ble_client.Found]) -> str:
    if not found:
        return "no art-ac-strip devices found"
    rows = []
    for f in found:
        # The advert carries no outlet count, so a no-connect scan reports the mask, not per-outlet bullets.
        if f.status_mask is None:
            badge = "status not advertised"  # >16 outlets or ADV_STATUS_BYTE=n — connect to read it
        else:
            badge = f"{bin(f.status_mask).count('1')} on (0x{f.status_mask:02x})"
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
    if cmd == "enroll":
        return await _enroll(address, args)  # writes a secret while the window's open
    try:
        secret = _resolve_secret(args, address)  # None on bonding/open strips
        if cmd == "ota":
            return await _ota(address, args.file, secret)  # owns its own connect + retry loop
        # control commands require auth on an open+hmac-cmd strip; reads don't.
        async with ble_client.connect(address, secret, require_auth=not _reads_only(cmd, args)) as strip:
            if cmd == "version":
                print(await strip.read_version())
                with contextlib.suppress(Exception):
                    version, port_count = await strip.read_info()
                    print(f"contract v{version}, {port_count} ports", file=sys.stderr)
            elif _reads_name(cmd, args):
                await _print_name(strip)
            elif cmd == "hold":
                await _hold(strip)
            elif cmd == "logs":
                await _logs(strip)
            elif cmd == "ui":
                await strip.ensure_controllable()  # refuse to enter the TUI if we can't control
                await tui.run(strip)
            else:
                await _apply(cmd, args, strip)
                await _show_status(strip)
    except Exception as e:  # noqa: BLE001 — bleak/value errors
        print(f"error: {describe_error(e)}", file=sys.stderr)
        return 1
    return 0


def _reads_name(cmd: str, args: argparse.Namespace) -> bool:
    return cmd == "name" and args.name is None and not args.clear


def _reads_only(cmd: str, args: argparse.Namespace) -> bool:
    return cmd in _READONLY or _reads_name(cmd, args)


async def _print_name(strip: ble_client.StripClient) -> None:
    name = await strip.read_name()
    if name is None:
        print("no name set", file=sys.stderr)
    else:
        print(name)


def _key_bytes(hexed: str) -> bytes:
    """Parse a hex key with a readable error instead of a bare ValueError traceback."""
    try:
        return bytes.fromhex(hexed)
    except ValueError as e:
        raise ValueError(f"key must be hex, got {hexed!r}") from e


def _is_table_full(e: BaseException) -> bool:
    """enroll rejected with INSUFFICIENT_RESOURCES (0x11) → the strip's key table is full."""
    s = describe_error(e).lower()
    return "insufficient resource" in s or "0x11" in s or "(17)" in s


def _resolve_secret(args: argparse.Namespace, address: str) -> bytes | None:
    """--key, else $ART_AC_STRIP_KEY, else whatever we enrolled earlier. None = don't try."""
    hexed = args.key or os.environ.get("ART_AC_STRIP_KEY")
    if hexed:
        return _key_bytes(hexed)
    return keystore.load(address)


async def _enroll(address: str, args: argparse.Namespace) -> int:
    try:
        secret = _key_bytes(args.key) if args.key else keystore.generate()
        async with ble_client.connect(address) as strip:
            await strip.enroll(secret)
    except Exception as e:  # noqa: BLE001 — bleak/value errors
        if _is_table_full(e):
            print(
                "error: the strip's key table is full — factory-reset it (hold the button 10 s) "
                "to clear the keys, or pass --key to reuse an existing one",
                file=sys.stderr,
            )
        else:
            print(f"error: {describe_error(e)} (is the pairing window open? hold the button)", file=sys.stderr)
        return 1
    keystore.save(address, secret)
    print(f"enrolled — secret saved for {address}", file=sys.stderr)
    return 0


_HOLD_PING_SEC = 1.0


async def _hold(strip: ble_client.StripClient) -> None:
    """Keep the link alive with a periodic DIS read (unencrypted, protocol-agnostic) until drop/Ctrl-C."""
    print(f"holding link to {strip.address} — Ctrl-C to release", file=sys.stderr)
    while not strip.disconnected.is_set():
        try:
            await strip.read_version()  # keep-alive; prevents an idle link from being dropped
        except Exception:  # noqa: BLE001 — link gone
            break
        await asyncio.sleep(_HOLD_PING_SEC)
    print("link dropped", file=sys.stderr)


async def _logs(strip: ble_client.StripClient) -> None:
    """Stream the firmware log over BLE notify (debug builds) until the link drops or Ctrl-C."""
    print(f"streaming logs from {strip.address} — Ctrl-C to stop", file=sys.stderr)
    await strip.subscribe_logs(lambda line: print(line, end="", flush=True))
    while not strip.disconnected.is_set():
        try:
            await strip.read_version()  # keep-alive; an idle link gets dropped otherwise
        except Exception:  # noqa: BLE001 — link gone
            break
        await asyncio.sleep(_HOLD_PING_SEC)
    print("link dropped", file=sys.stderr)


_OTA_ATTEMPTS = 10
_OTA_RETRY_SLEEP_SEC = 2.0


async def _ota(address: str, path: str, secret: bytes | None = None) -> int:
    """Push a firmware image, retrying the whole transfer on a dropped link.

    A failed attempt never stages or boots a partial image (the device validates inside END before
    touching its boot partition), and each retry re-BEGINs, which re-erases the slot — so retrying is
    always safe.
    """
    size = os.path.getsize(path)
    print(f"updating from {path} ({size} bytes)…", file=sys.stderr)
    width = 30
    attempt = 1

    def status(text: str) -> None:
        # One self-updating line: \r returns to its start, \033[K clears any leftover from a longer one.
        print(f"\r  {text}\033[K", end="", file=sys.stderr, flush=True)

    def progress(sent: int, total: int) -> None:
        filled = sent * width // total
        bar = "#" * filled + "." * (width - filled)
        tag = f"  ({attempt}/{_OTA_ATTEMPTS})" if attempt > 1 else ""
        status(f"[{bar}] {sent * 100 // total:3d}%{tag}")

    for attempt in range(1, _OTA_ATTEMPTS + 1):
        try:
            async with ble_client.connect(address, secret, require_auth=True) as strip:
                rebooted = await strip.update_firmware(path, progress)
            done = "device rebooting into the new image" if rebooted else "power-cycle the strip to boot the new image"
            print(f"\n  staged & validated — {done}", file=sys.stderr)
            return 0
        except (ble_client.AuthRequired, ble_client.NotAuthorized):
            raise  # deterministic — retrying won't help
        except Exception as e:  # noqa: BLE001 — bleak/link errors
            if attempt == _OTA_ATTEMPTS:
                print(f"\nerror: OTA failed after {attempt} attempts: {describe_error(e)}", file=sys.stderr)
                return 1
            status(f"reconnecting… ({attempt + 1}/{_OTA_ATTEMPTS})")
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
    elif cmd == "port-policy":
        await strip.set_policy(args.port, PORT_POLICY[args.policy])
    elif cmd == "system-policy":
        await strip.set_system_policy(SYSTEM_POLICY[args.policy])
    elif cmd == "name":
        await strip.set_name(args.name)  # None with --clear


async def _show_status(strip: ble_client.StripClient) -> None:
    try:
        serial = await strip.read_serial()
    except Exception:  # noqa: BLE001 — DIS optional
        serial = ""
    try:
        name = await strip.read_name()
    except proto.NameUnsupported:
        name = None  # nothing to show beside the id
    print(render_status(serial, name, await strip.read_status(), await strip.read_policy(), strip.port_count))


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
        print("error: invalid selection", file=sys.stderr)
        return None
