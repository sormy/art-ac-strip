#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["bleak>=0.22"]
# ///
"""Standalone OTA pusher for art-ac-strip, over BLE or Wi-Fi — no CLI, no shared package.

Streams a firmware `.bin` to the strip's OTA characteristics (BEGIN → data → END → REBOOT), retrying
the whole transfer on a dropped link. Each retry re-BEGINs, which re-erases the inactive slot, and the
strip only stages/boots inside END after validating the whole image — so a failed attempt never
touches the running firmware and retrying is always safe.

Its one job is to write the update, not to police the contract (that's the CLI's job). It signs its
writes only when the strip speaks open+hmac-cmd (exposes a counter characteristic) AND you supply the key
— `--key HEX` or a gitignored `firmware/.ota-key`; otherwise writes go bare (open, or an
already-bonded encrypted link — pair once first with your OS/HA/CLI). The counter probe only picks the
write format; it never refuses on the mode it sees — point it wrong and the strip's own rejection
surfaces through the normal retry. When a key is given and the strip is in pairing mode, the key is
offered to enrollment first, so a fresh or factory-reset open+hmac-cmd strip can be brought up over the
air. Over Wi-Fi (`--host`) it uploads the image in one signed request, then reboots; a link that drops
retries the whole upload, a refusal fails at once. Wire formats mirror docs/BLE.md and docs/WIFI.md;
kept self-contained so the firmware repo ships its own updater after the monorepo split.

    uv run --script tools/ota.py <image.bin> [--address AA:BB:.. | --host HOST] [--key HEX]
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import hmac
import http.client
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError

_UUID = "d05e{:04x}-d055-4d05-e000-d055e6d055e6"
CHR_OTA_CTRL = _UUID.format(0x0004)
CHR_OTA_DATA = _UUID.format(0x0005)
CHR_COUNTER = _UUID.format(0x0006)
CHR_ENROLL = _UUID.format(0x0007)
NAME_PREFIX = "art-ac-strip"

KEY_FILE = Path(__file__).resolve().parent.parent / ".ota-key"   # firmware/.ota-key (gitignored)

OP_BEGIN, OP_END, OP_REBOOT = 0x01, 0x02, 0x04
COUNTER_LEN, AUTH_TAG_LEN = 8, 16

ATTEMPTS = 10
RETRY_SLEEP_SEC = 2.0

WIFI_API = "/v1"
WIFI_KEY_LABEL = b"art-ac-strip wifi"
WIFI_SECURITY_HMAC = "hmac"
WIFI_TIMEOUT_SEC = 300.0   # a 2 MB upload with flash erases along the way
COUNTER_HEADER = "X-Strip-Counter"
SIGNATURE_HEADER = "X-Strip-Signature"
DIGEST_HEADER = "X-Strip-Image-Digest"
IMAGE_TYPE = "application/octet-stream"


def _sign(secret: bytes, counter: int, command: bytes) -> bytes:
    body = command + counter.to_bytes(COUNTER_LEN, "little")
    return body + hmac.new(secret, body, hashlib.sha256).digest()[:AUTH_TAG_LEN]


def _load_secret(key_arg: str | None) -> bytes | None:
    """The signing key from --key, else the gitignored firmware/.ota-key, else None (write bare)."""
    hexkey, source = key_arg, "--key"
    if not hexkey and KEY_FILE.is_file():
        hexkey, source = KEY_FILE.read_text().strip(), str(KEY_FILE)
    if not hexkey:
        return None
    try:
        return bytes.fromhex(hexkey)
    except ValueError:
        raise SystemExit(f"error: key in {source} is not valid hex")


async def _enroll(client: BleakClient, secret: bytes) -> None:
    """Best-effort offer the key to enrollment, so a strip you just put in pairing mode accepts it.

    Sticks only while the enrollment window is open (re-enrolling a known key is a firmware no-op);
    otherwise the strip refuses and we carry on — the signed writes below prove the key either way.
    """
    try:
        await client.write_gatt_char(CHR_ENROLL, secret, response=True)
        print("  enrolled key (pairing window open)", file=sys.stderr)
    except Exception:   # noqa: BLE001 — window shut / no such char; not our call to judge, OTA will tell
        pass


class _Signer:
    """Confirmed writes, signed against the rolling counter when a key is set — else written bare.

    The caller decides whether to sign (it passes a key only for an hmac strip). On a counter rejection
    (strip rebooted, or another client advanced it) resync from the strip and retry once — the envelope
    is replay-protected, so a retry is safe.
    """

    def __init__(self, client: BleakClient, secret: bytes | None, counter: int) -> None:
        self._c = client
        self._secret = secret
        self._counter = counter

    @property
    def overhead(self) -> int:
        return (COUNTER_LEN + AUTH_TAG_LEN) if self._secret is not None else 0

    async def write(self, char: str, command: bytes) -> None:
        if self._secret is None:
            await self._c.write_gatt_char(char, command, response=True)
            return
        try:
            await self._c.write_gatt_char(char, self._wrap(command), response=True)
        except BleakError:
            raw = await self._c.read_gatt_char(CHR_COUNTER)
            self._counter = int.from_bytes(bytes(raw), "little") + 1
            await self._c.write_gatt_char(char, self._wrap(command), response=True)

    def _wrap(self, command: bytes) -> bytes:
        assert self._secret is not None
        payload = _sign(self._secret, self._counter, command)
        self._counter += 1
        return payload


async def _stream(signer: _Signer, client: BleakClient, image: bytes,
                  progress: Callable[[int, int], None]) -> None:
    total = len(image)
    await signer.write(CHR_OTA_CTRL, bytes([OP_BEGIN]) + total.to_bytes(4, "little"))
    chunk = max(20, (client.mtu_size or 23) - 3 - signer.overhead)   # leave room for the signed envelope
    sent = 0
    for off in range(0, total, chunk):
        piece = image[off:off + chunk]
        await signer.write(CHR_OTA_DATA, piece)
        sent += len(piece)
        progress(sent, total)
    # END validates the whole image and stages it; an ATT error here raises before REBOOT, so a
    # corrupt/short image is never booted.
    await signer.write(CHR_OTA_CTRL, bytes([OP_END]))


async def _push_once(address: str, image: bytes, secret: bytes | None,
                     progress: Callable[[int, int], None]) -> bool:
    """One full transfer. Returns True if the strip dropped the link in response to REBOOT."""
    loop = asyncio.get_running_loop()
    dropped = asyncio.Event()
    client = BleakClient(address, disconnected_callback=lambda _c: loop.call_soon_threadsafe(dropped.set))
    await client.connect()
    try:
        # Probe the counter char to pick the write format (bare vs signed), NOT to refuse: a stray key
        # must never wrap writes to an open/bonded strip that doesn't expect the envelope.
        hmac_strip = client.services.get_characteristic(CHR_COUNTER) is not None
        sign_secret = secret if hmac_strip else None
        counter = 0
        if sign_secret is not None:
            await _enroll(client, sign_secret)   # a strip in pairing mode records the key; a no-op otherwise
            with contextlib.suppress(Exception):   # seed the counter if present; _Signer resyncs otherwise
                counter = int.from_bytes(bytes(await client.read_gatt_char(CHR_COUNTER)), "little") + 1
        signer = _Signer(client, sign_secret, counter)
        await _stream(signer, client, image, progress)
        # Reboot via a *confirmed* write: a write-without-response gets dropped in the post-transfer
        # congestion, leaving the strip on the old image. The strip resets before it can ACK, so both
        # the write and the disconnect-wait raise — expected.
        with contextlib.suppress(Exception):
            await signer.write(CHR_OTA_CTRL, bytes([OP_REBOOT]))
        with contextlib.suppress(Exception):
            await asyncio.wait_for(dropped.wait(), timeout=10.0)
        return dropped.is_set()
    finally:
        with contextlib.suppress(Exception):
            await client.disconnect()


async def _resolve(address: str | None) -> str:
    if address:
        return address
    devices = await BleakScanner.discover(timeout=5.0, return_adv=True)
    strips = sorted(d.address for d, adv in devices.values()
                    if (adv.local_name or d.name or "").startswith(NAME_PREFIX))
    if not strips:
        raise SystemExit(f"error: no {NAME_PREFIX}-* strip found — power it on, or pass --address")
    if len(strips) > 1:
        raise SystemExit(f"error: {len(strips)} strips found ({', '.join(strips)}) — pass --address")
    return strips[0]


async def _run(args: argparse.Namespace) -> int:
    image = Path(args.image).read_bytes()
    secret = _load_secret(args.key)
    address = await _resolve(args.address)
    print(f"updating {address} from {args.image} ({len(image)} bytes)…", file=sys.stderr)

    attempt = 1

    def progress(sent: int, total: int) -> None:
        width = 30
        filled = sent * width // total
        tag = f"  ({attempt}/{ATTEMPTS})" if attempt > 1 else ""
        # One self-updating line: \r returns to its start, \033[K clears any leftover.
        print(f"\r  [{'#' * filled}{'.' * (width - filled)}] {sent * 100 // total:3d}%{tag}\033[K",
              end="", file=sys.stderr, flush=True)

    for attempt in range(1, ATTEMPTS + 1):
        try:
            rebooted = await _push_once(address, image, secret, progress)
            done = "rebooting into the new image" if rebooted else "power-cycle to boot the new image"
            print(f"\n  staged & validated — {done}", file=sys.stderr)
            return 0
        except Exception as e:   # noqa: BLE001 — a dropped link (or a refused write) mid-transfer; re-BEGIN is safe
            if attempt == ATTEMPTS:
                print(f"\nerror: OTA failed after {attempt} attempts: {e}", file=sys.stderr)
                return 1
            print(f"\r  reconnecting… ({attempt + 1}/{ATTEMPTS})\033[K", end="", file=sys.stderr, flush=True)
            await asyncio.sleep(RETRY_SLEEP_SEC)
    return 1


class _Refused(Exception):
    """The strip answered a Wi-Fi request with an error: retrying won't change its mind."""


def _request(host: str, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None) -> dict:
    conn = http.client.HTTPConnection(host, timeout=WIFI_TIMEOUT_SEC)
    try:
        conn.request(method, WIFI_API + path, body=body, headers=headers or {})
        resp = conn.getresponse()
        reply = resp.read()
    finally:
        conn.close()
    if resp.status != http.client.OK:
        raise _Refused(f"{method} {WIFI_API}{path}: HTTP {resp.status} {reply.decode(errors='replace')}")
    return json.loads(reply)


def _signed(host: str, key: bytes, method: str, path: str, payload: bytes) -> dict[str, str]:
    counter = int(_request(host, "GET", "/auth/counter")["counter"]) + 1
    message = f"{method}\n{WIFI_API}{path}\n{counter}\n".encode() + payload
    tag = hmac.new(key, message, hashlib.sha256).digest()[:AUTH_TAG_LEN]
    return {COUNTER_HEADER: str(counter), SIGNATURE_HEADER: tag.hex()}


def _push_wifi(host: str, image: bytes, secret: bytes | None) -> int:
    """Signs only when the strip speaks hmac and a key is set, offering the key to an open window first."""
    key = None
    if secret is not None and _request(host, "GET", "/info")["security"] == WIFI_SECURITY_HMAC:
        key = hmac.new(secret, WIFI_KEY_LABEL, hashlib.sha256).digest()
        with contextlib.suppress(_Refused):   # window shut: the signed upload proves the key either way
            _request(host, "POST", "/auth/secrets", json.dumps({"secret": secret.hex()}).encode())
            print("  enrolled key (pairing window open)", file=sys.stderr)
    digest = hashlib.sha256(image).digest()
    print(f"updating {host} ({len(image)} bytes)…", file=sys.stderr)
    for attempt in range(1, ATTEMPTS + 1):
        try:
            headers = {"Content-Type": IMAGE_TYPE}
            if key is not None:
                headers |= {DIGEST_HEADER: digest.hex(), **_signed(host, key, "POST", "/ota", digest)}
            _request(host, "POST", "/ota", image, headers)
            _request(host, "POST", "/reboot", headers=_signed(host, key, "POST", "/reboot", b"") if key else None)
            print("  staged & validated — rebooting into the new image", file=sys.stderr)
            return 0
        except _Refused as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        except (OSError, http.client.HTTPException) as e:
            if attempt == ATTEMPTS:
                print(f"error: OTA failed after {attempt} attempts: {e}", file=sys.stderr)
                return 1
            print(f"  link dropped ({e}), retrying ({attempt + 1}/{ATTEMPTS})", file=sys.stderr)
            time.sleep(RETRY_SLEEP_SEC)
    return 1


def main() -> int:
    p = argparse.ArgumentParser(description="Push a firmware .bin to an art-ac-strip over BLE or Wi-Fi.")
    p.add_argument("image", help="firmware image (.bin)")
    where = p.add_mutually_exclusive_group()
    where.add_argument("-a", "--address", help="strip BLE address (default: scan for the only one in range)")
    where.add_argument("-H", "--host", help="strip host on the network: push over Wi-Fi instead of BLE")
    p.add_argument("--key", help="signing key as 64 hex chars "
                                 "(default: read firmware/.ota-key; omit to write bare)")
    args = p.parse_args()
    if not Path(args.image).is_file():
        raise SystemExit(f"error: no such image: {args.image}")
    if args.host:
        return _push_wifi(args.host, Path(args.image).read_bytes(), _load_secret(args.key))
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
