"""Simple argparse CLI: scan, show status, switch outlets, set power-on policies, join Wi-Fi."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import os
import re
import sys
from collections.abc import AsyncGenerator

import aiohttp
from bleak.exc import BleakDeviceNotFoundError

from . import ble_client, finder, keystore, protocol as proto, tui, wifi_client
from .protocol import PortPowerOnPolicy
from .strip import WIFI_JOIN_TIMEOUT_S, Strip, join_and_wait, set_port_policy, set_system_policy

# Commands that only read (status is the default) — they don't need the open+hmac-cmd handshake.
_READONLY = frozenset({"status", "version", "hold", "logs"})
_BLE_ONLY = frozenset({"hold"})
_PREFERS_BLE = frozenset({"hold", "enroll"})  # enroll: the BLE secret, which signs the LAN too
_WIFI_FORGET = "forget"
_BLE_WIFI_CMDS = frozenset({"status", "station"})
_TABLE_FULL_HINT = "factory-reset the strip (hold the button 10 s) to clear the keys, or pass --key"
_WIFI_ERROR_HINTS = {
    wifi_client.WINDOW_CLOSED: "hold the button until the LED breathes, then retry",
    wifi_client.TABLE_FULL: _TABLE_FULL_HINT,
    wifi_client.BAD_SIGNATURE: "the strip refused the key — `enroll` (with -a its LAN host) or pass --key",
}

# The system policy is what an INHERIT port resolves to, so it can't itself be INHERIT.
SYSTEM_POLICY = {"off": PortPowerOnPolicy.OFF, "on": PortPowerOnPolicy.ON, "last": PortPowerOnPolicy.LAST}
PORT_POLICY = {**SYSTEM_POLICY, "inherit": PortPowerOnPolicy.INHERIT}  # inherit: follow the system policy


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
    p = argparse.ArgumentParser(
        prog="art-ac-strip", description="Control an art-ac-strip smart power strip over BLE or the LAN."
    )
    p.add_argument(
        "-a",
        "--at",
        metavar="STRIP",
        help="the strip: a BLE address (MAC, or a macOS UUID), a LAN host (name.local, IP[:port]), or its id or "
        "name (looked up on both radios); default: the last one picked",
    )
    p.add_argument(
        "-t",
        "--scan-timeout",
        type=float,
        default=proto.SCAN_TIMEOUT_S,
        help="scan window in seconds (default: %(default)s)",
    )
    p.add_argument("-p", "--pick", action="store_true", help="choose the strip again instead of the last one")
    p.add_argument("-k", "--key", help="hmac secret as hex (else $ART_AC_STRIP_KEY, else the saved one)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("scan", help="list strips over BLE and on the LAN (no connect)")
    sub.add_parser("status", help="show outlet states + power-on policies (default command)")
    sub.add_parser("ui", help="full-screen app: every strip in range, outlets live")
    for name, helptext in (("on", "turn an outlet on"), ("off", "turn an outlet off"), ("toggle", "flip an outlet")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("port", type=int, help="outlet index (0-based)")
    sub.add_parser("all-on", help="turn every outlet on")
    sub.add_parser("all-off", help="turn every outlet off")
    sp = sub.add_parser("mask", help="set all outlets from a bitmask (e.g. 0x05)")
    sp.add_argument("mask", help="outlet bitmask, decimal or 0x-hex (bulk mask caps at 16 outlets)")
    sp = sub.add_parser("port-policy", help="set an outlet's power-on policy")
    sp.add_argument("port", type=int, help="outlet index (0-based)")
    sp.add_argument(
        "policy", choices=list(PORT_POLICY), help="power-on behaviour ('inherit' follows the system policy)"
    )
    sp = sub.add_parser("system-policy", help="set the system policy that 'inherit' outlets follow")
    sp.add_argument("policy", choices=list(SYSTEM_POLICY), help="system power-on behaviour")
    sp = sub.add_parser("name", help="show the strip's name, or set or clear it")
    group = sp.add_mutually_exclusive_group()
    group.add_argument("name", nargs="?", help=f"new name: 1-{proto.NAME_MAX_LEN} bytes of UTF-8")
    group.add_argument("--clear", action="store_true", help="drop the name")
    sub.add_parser("enroll", help="enroll an hmac secret (hold the button first); saves it locally")
    sub.add_parser("version", help="print the running firmware version")
    sub.add_parser("hold", help="connect and keep the link open (Ctrl-C to release); no reads/writes")
    sub.add_parser("logs", help="stream the firmware log (debug builds; Ctrl-C to stop)")
    sp = sub.add_parser("ota", help="push a firmware .bin (over Wi-Fi where the strip has it, else BLE), then reboot")
    sp.add_argument("file", help="path to firmware/.build/release/art-ac-strip.bin")
    wifi = sub.add_parser("wifi", help="Wi-Fi: join a network or run the strip's own, show status, forget")
    wsub = wifi.add_subparsers(dest="wifi_cmd", required=True)
    wsub.add_parser("status", help="show the strip's Wi-Fi state")
    sp = wsub.add_parser("station", help="join a network; prompts for its password")
    sp.add_argument("ssid", help="network name")
    sp.add_argument("--open", action="store_true", help="the network has no password")
    sp = wsub.add_parser("ap", help="run the strip's own network (open unless --password)")
    sp.add_argument("--ssid", default="", help="network name (default: the strip's device id)")
    sp.add_argument("--password", action="store_true", help="prompt for a WPA2/WPA3 password")
    wsub.add_parser("forget", help="turn Wi-Fi off and drop the saved settings")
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


def render_wifi_link(link: proto.WifiLink) -> str:
    line = f"{link.mode}: {link.state}"
    if link.ip is not None:
        line += f"  ip {link.ip}"
    if link.error:
        line += f"  last error: {link.error}"
    return line


def render_wifi(st: wifi_client.WifiStatus) -> str:
    line = f"{st.mode}: {st.state}"
    if st.ssid:
        line += f" {'to' if st.state == 'connected' else '·'} {st.ssid}"
    if st.ip is not None:
        line += f"  ip {st.ip}"
    if st.rssi is not None:
        line += f"  {st.rssi} dBm"
    if st.clients:
        line += f"  {st.clients} joined"
    if st.error:
        line += f"  last error: {st.error}"
    if st.setup:
        line += "\nsetup network: up"
    if st.window:
        line += "\nbutton window: open"
    return line


_DEFAULT_HTTP_PORT = ":80"


def render_scan(found: list[ble_client.Found], wifi_found: list[wifi_client.WifiFound]) -> str:
    """A head line per strip, then a line per radio with what `-a` takes to reach it there."""
    if not found and not wifi_found:
        return "no art-ac-strip devices found"
    ble = {f.name: f for f in found}  # the advertised name is the strip's id
    lan = {f.id: f for f in wifi_found}
    rows: list[str] = []
    for strip_id in sorted(ble.keys() | lan.keys()):
        b, w = ble.get(strip_id), lan.get(strip_id)
        rows.append(_scan_head(strip_id, b, w))
        ways: list[tuple[str, ...]] = []
        if w is not None:
            ways.append(("wifi", w.host.removesuffix(_DEFAULT_HTTP_PORT), w.ip or "", w.security or ""))
        elif b is not None and b.wifi:
            ways.append(("wifi", "not on this network", "", ""))
        if b is not None:
            ways.append(("ble", b.address, "", b.security + ("  window open" if b.window_open else "")))
        widths = [max(len(way[col]) for way in ways) for col in range(len(ways[0]))]
        rows.extend(
            "  " + "  ".join(f"{cell:<{w}}" for cell, w in zip(way, widths, strict=True) if w).rstrip() for way in ways
        )
    return "\n".join(rows)


def _scan_head(strip_id: str, b: ble_client.Found | None, w: wifi_client.WifiFound | None) -> str:
    ports = w.ports if w is not None else None
    mask = b.status_mask if b is not None else None
    if mask is None:
        state = f"{ports} outlets" if ports else None  # the advert carries no state past 16 outlets
    else:
        state = f"{mask.bit_count()}/{ports} on" if ports else f"{mask.bit_count()} on (0x{mask:02x})"
    facts = [x for x in (state, w.firmware if w is not None else None) if x]
    return f"{label(strip_id, w.name if w is not None else None)}  {'  '.join(facts)}".rstrip()


def _parse_mask(text: str) -> int:
    return int(text, 0)


async def _dispatch(args: argparse.Namespace) -> int:
    cmd = args.cmd or "status"
    if cmd == "scan":
        found, wifi_found = await asyncio.gather(
            ble_client.scan(args.scan_timeout), finder.discover_lan(args.scan_timeout)
        )
        print(render_scan(found, wifi_found))
        return 0
    if cmd == "ota" and not os.path.isfile(args.file):
        print(f"error: no such file: {args.file}", file=sys.stderr)
        return 1
    if cmd == "ui":
        return await _ui(args)
    args.host = args.address = None
    if cmd == "wifi" and args.at is None:
        return await _wifi(args)  # the setup network's strip
    target = await _named(args) if args.at is not None else await _last_or_pick(args)
    if target is None:
        return 2 if args.at is None else 1
    lan = target.host is not None and not (cmd in _PREFERS_BLE and target.address is not None)
    args.host, args.address = (target.host, None) if lan else (None, target.address)
    return await (_wifi(args) if cmd == "wifi" else _run(cmd, args))


_BLE_ADDRESS = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}|[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")


async def _named(args: argparse.Namespace) -> finder.Target | None:
    """-a's strip. A BLE address or a LAN host is used as given. An id or a name is the last pick's, reached
    as that is, or else looked up on both radios and becomes the last pick."""
    at: str = args.at
    if _BLE_ADDRESS.fullmatch(at):
        return finder.Target(at, None, at, None)  # its id shows once connected
    if "." in at and not any(c.isspace() for c in at):
        try:
            info = await wifi_client.get_info(at)
        except (aiohttp.ClientError, TimeoutError, OSError, wifi_client.WifiError) as e:
            print(f"error: {at}: {describe_error(e)}", file=sys.stderr)
            return None
        return finder.Target(info.id, info.name, None, at)
    last = finder.load_last()
    if last is not None and at in (last.id, last.name):
        route = await _route(last)
        if route is not None:
            return route
    matches = [t for t in await finder.discover(args.scan_timeout) if at in (t.id, t.name)]
    if len(matches) != 1:
        problem = "no strip in range" if not matches else "several strips"
        print(f"error: {problem} called {at!r}; `art-ac-strip scan` lists them", file=sys.stderr)
        return None
    finder.save_last(matches[0])
    return matches[0]


async def _last_or_pick(args: argparse.Namespace) -> finder.Target | None:
    """The last strip picked if it's still around, else a scan of both radios (and a question if several)."""
    target = None if args.pick else await _reachable_last()
    if target is None:
        target = await _pick(args.scan_timeout)
        if target is not None:
            finder.save_last(target)
    return target


async def _reachable_last() -> finder.Target | None:
    last = finder.load_last()
    if last is None:
        return None
    route = await _route(last)
    if route is None:
        print(f"{label(last.id, last.name)} isn't at {last.host} any more; scanning", file=sys.stderr)
    return route


async def _route(target: finder.Target) -> finder.Target | None:
    """The target as it can be reached now: as is if it answers on the LAN, else over BLE alone; None
    when neither. Over BLE the connect does its own finding."""
    if target.host is None:
        return target
    try:
        if (await wifi_client.get_info(target.host)).id == target.id:
            return target
    except (aiohttp.ClientError, TimeoutError, OSError, wifi_client.WifiError):
        pass
    return None if target.address is None else finder.Target(target.id, target.name, target.address, None)


def _connector(args: argparse.Namespace) -> tui.Connector:
    @contextlib.asynccontextmanager
    async def connect(target: finder.Target) -> AsyncGenerator[Strip]:
        route = await _route(target)
        if route is None:
            raise ConnectionError(f"{target.id} isn't at {target.host} any more")
        if route.host is not None:
            async with wifi_client.connect(route.host) as lan:
                if lan.info.security == wifi_client.SECURITY_HMAC:
                    lan.use_secret(_resolve_secret(args, lan.info.id))
                yield lan
            return
        assert route.address is not None  # a target has at least one way in
        async with ble_client.connect(route.address, _resolve_secret(args, route.address), require_auth=True) as ble:
            yield ble

    return connect


async def _ui(args: argparse.Namespace) -> int:
    if not sys.stdin.isatty():
        print("error: ui needs a terminal", file=sys.stderr)
        return 2
    if args.at is not None:
        initial = await _named(args)
        if initial is None:
            return 1
    else:
        initial = None if args.pick else finder.load_last()
    app = tui.StripApp(initial, _connector(args), lambda: finder.discover(args.scan_timeout), finder.save_last)
    await app.run_async()
    return 0


async def _run(cmd: str, args: argparse.Namespace) -> int:
    if args.host:
        return await _over_wifi(cmd, args)
    address: str = args.address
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
                    print(f"contract v{version}  {port_count} ports", file=sys.stderr)
            elif _reads_name(cmd, args):
                await _print_name(strip)
            elif cmd == "hold":
                await _hold(strip)
            elif cmd == "logs":
                await _logs(strip)
            else:
                await _apply(cmd, args, strip)
                await _show_status(strip)
    except Exception as e:  # noqa: BLE001 — bleak/value errors
        print(f"error: {describe_error(e)}", file=sys.stderr)
        if isinstance(e, BleakDeviceNotFoundError) and args.at is None:
            print("the last strip picked is out of range; -p picks another", file=sys.stderr)
        return 1
    return 0


def _reads_name(cmd: str, args: argparse.Namespace) -> bool:
    return cmd == "name" and args.name is None and not args.clear


def _reads_only(cmd: str, args: argparse.Namespace) -> bool:
    return cmd in _READONLY or _reads_name(cmd, args)


async def _print_name(strip: Strip) -> None:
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
        raise ValueError("key must be hex") from e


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
            device_id = await strip.read_serial()
    except Exception as e:  # noqa: BLE001 — bleak/value errors
        if _is_table_full(e):
            print(f"error: the strip's key table is full — {_TABLE_FULL_HINT}", file=sys.stderr)
        else:
            print(f"error: {describe_error(e)} (is the pairing window open? hold the button)", file=sys.stderr)
        return 1
    for key in (address, device_id):  # the same secret signs LAN requests, looked up by the strip's id
        keystore.save(key, secret)
    print(f"enrolled — secret saved for {address} and {device_id}", file=sys.stderr)
    return 0


_HOLD_PING_SEC = 1.0


async def _keep_alive(strip: ble_client.StripClient) -> None:
    """A periodic DIS read (unencrypted, protocol-agnostic) until the link drops: an idle link gets dropped."""
    while not strip.disconnected.is_set():
        try:
            await strip.read_version()
        except Exception:  # noqa: BLE001 — link gone
            break
        await asyncio.sleep(_HOLD_PING_SEC)
    print("link dropped", file=sys.stderr)


async def _hold(strip: ble_client.StripClient) -> None:
    print(f"holding link to {strip.address} — Ctrl-C to release", file=sys.stderr)
    await _keep_alive(strip)


async def _logs(strip: ble_client.StripClient) -> None:
    """Stream the firmware log over BLE notify (debug builds) until the link drops or Ctrl-C."""
    print(f"streaming logs from {strip.address} — Ctrl-C to stop", file=sys.stderr)
    await strip.subscribe_logs(lambda line: print(line, end="", flush=True))
    await _keep_alive(strip)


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


async def _apply(cmd: str, args: argparse.Namespace, strip: Strip) -> None:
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
        await set_port_policy(strip, args.port, PORT_POLICY[args.policy])
    elif cmd == "system-policy":
        await set_system_policy(strip, SYSTEM_POLICY[args.policy])
    elif cmd == "name":
        await strip.set_name(args.name)  # None with --clear


async def _show_status(strip: Strip) -> None:
    try:
        serial = await strip.read_serial()
    except Exception:  # noqa: BLE001 — DIS optional
        serial = ""
    try:
        name = await strip.read_name()
    except proto.NameUnsupported:
        name = None  # nothing to show beside the id
    print(render_status(serial, name, await strip.read_status(), await strip.read_policy(), strip.port_count))


async def _pick(scan_timeout: float) -> finder.Target | None:
    print(f"scanning {scan_timeout:.0f}s for {proto.ADV_NAME_PREFIX}* over BLE and the LAN …", file=sys.stderr)
    found = await finder.discover(scan_timeout)
    if not found:
        print("no art-ac-strip devices found", file=sys.stderr)
        return None
    if len(found) == 1:
        print(f"found {render_target(found[0])}", file=sys.stderr)
        return found[0]
    for i, target in enumerate(found):
        print(f"  [{i}] {render_target(target)}", file=sys.stderr)
    try:
        return found[int(input("pick: "))]
    except (ValueError, IndexError, EOFError):
        print("error: invalid selection", file=sys.stderr)
        return None


def render_target(target: finder.Target) -> str:
    ways = [f"wifi {target.host}" if target.host else None, f"ble @{target.address}" if target.address else None]
    return f"{label(target.id, target.name)}  {'  '.join(w for w in ways if w)}"


async def _over_wifi(cmd: str, args: argparse.Namespace) -> int:
    if cmd in _BLE_ONLY:
        print(f"error: {cmd} works over BLE only — give -a its BLE address", file=sys.stderr)
        return 2
    try:
        async with wifi_client.connect(args.host) as strip:
            if cmd == "enroll":
                return await _wifi_enroll(strip, args)
            if strip.info.security == wifi_client.SECURITY_HMAC:
                strip.use_secret(_resolve_secret(args, strip.info.id))
            if cmd == "version":
                print(strip.info.firmware)
            elif cmd == "ota":
                print(f"  uploading {os.path.getsize(args.file) // 1024} KB…", file=sys.stderr)
                await strip.update_firmware(args.file)
                print("  staged & validated — device rebooting into the new image", file=sys.stderr)
            elif _reads_name(cmd, args):
                await _print_name(strip)
            elif cmd == "logs":
                await _wifi_logs(strip)
            else:
                await _apply(cmd, args, strip)
                await _show_status(strip)
    except wifi_client.WifiError as e:
        print(_describe_wifi_error(e), file=sys.stderr)
        return 1
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        print(f"error: {describe_error(e)}", file=sys.stderr)
        return 1
    return 0


async def _wifi_logs(strip: wifi_client.WifiStrip) -> None:
    print(f"streaming logs from {strip.info.id} — Ctrl-C to stop", file=sys.stderr)
    await strip.subscribe_logs(lambda line: print(line, end="", flush=True))
    await strip.disconnected.wait()
    print(f"stream closed: {strip.link_error}" if strip.link_error else "stream closed", file=sys.stderr)


def _describe_wifi_error(e: wifi_client.WifiError) -> str:
    hint = _WIFI_ERROR_HINTS.get(e.code)
    return f"error: {describe_error(e)}" + (f" — {hint}" if hint else "")


async def _wifi_enroll(strip: wifi_client.WifiStrip, args: argparse.Namespace) -> int:
    if strip.info.security != wifi_client.SECURITY_HMAC:
        print(f"error: the strip isn't in hmac mode (LAN security: {strip.info.security})", file=sys.stderr)
        return 1
    secret = _key_bytes(args.key) if args.key else keystore.generate()
    try:
        await strip.enroll(secret)
    except wifi_client.WifiError as e:
        print(_describe_wifi_error(e), file=sys.stderr)
        return 1
    keystore.save(strip.info.id, secret)
    print(f"enrolled — secret saved for {strip.info.id}", file=sys.stderr)
    return 0


async def _wifi_credentials(host: str, args: argparse.Namespace) -> tuple[str, wifi_client.Signer | None, bytes | None]:
    """Id, signer, and a secret to enroll alongside (window only; saved before sending)."""
    info = await wifi_client.get_info(host)
    if info.security != wifi_client.SECURITY_HMAC:
        return info.id, None, None
    secret = _resolve_secret(args, info.id)
    if not (await wifi_client.wifi_status(host)).window:
        return info.id, None if secret is None else wifi_client.Signer(secret), None
    if args.wifi_cmd == _WIFI_FORGET:
        return info.id, None, None
    secret = secret or keystore.generate()
    keystore.save(info.id, secret)
    return info.id, None, secret


async def _ble_wifi(address: str, args: argparse.Namespace) -> int:
    if args.wifi_cmd not in _BLE_WIFI_CMDS:
        print(f"error: `wifi {args.wifi_cmd}` runs over the LAN only — give -a its LAN host", file=sys.stderr)
        return 1
    station = args.wifi_cmd == "station"
    psk = "" if not station or args.open else getpass.getpass(f"password for {args.ssid}: ")
    try:
        secret = _resolve_secret(args, address)
        async with ble_client.connect(address, secret, require_auth=station) as strip:
            if not station:
                print(render_wifi_link(await strip.read_wifi()))
                return 0
            link = await join_and_wait(strip, args.ssid, psk)
    except Exception as e:  # noqa: BLE001 — bleak/value errors
        print(f"error: {describe_error(e)}", file=sys.stderr)
        return 1
    print(render_wifi_link(link))
    if link.state == proto.WIFI_JOINING:
        print(f"still joining after {WIFI_JOIN_TIMEOUT_S:.0f} s; `wifi status` tells how it ends", file=sys.stderr)
        return 1
    if link.state != proto.WIFI_CONNECTED:
        print("the join failed; the strip kept its old setting", file=sys.stderr)
        return 1
    print(f"joined — reach it with -a {link.ip}", file=sys.stderr)
    return 0


async def _wifi(args: argparse.Namespace) -> int:
    if args.address:
        return await _ble_wifi(args.address, args)
    host: str = args.host or wifi_client.AP_HOST
    try:
        if args.wifi_cmd == "status":
            print(render_wifi(await wifi_client.wifi_status(host)))
            return 0
        device_id, signer, enroll = await _wifi_credentials(host, args)
        if args.wifi_cmd == "station":
            psk = "" if args.open else getpass.getpass(f"password for {args.ssid}: ")
            print(render_wifi(await wifi_client.wifi_station(host, args.ssid, psk, signer=signer, enroll=enroll)))
            print("joining; `wifi status` shows when it has a lease", file=sys.stderr)
        elif args.wifi_cmd == "ap":
            psk = getpass.getpass("AP password (8-63 chars): ") if args.password else ""
            print(render_wifi(await wifi_client.wifi_ap(host, args.ssid, psk, signer=signer, enroll=enroll)))
        else:
            print(render_wifi(await wifi_client.wifi_forget(host, signer=signer)))
            return 0
        if enroll is not None:
            print(f"enrolled — secret saved for {device_id}", file=sys.stderr)
    except wifi_client.WifiError as e:
        print(_describe_wifi_error(e), file=sys.stderr)
        return 1
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        print(f"error: {describe_error(e)}", file=sys.stderr)
        return 1
    return 0
