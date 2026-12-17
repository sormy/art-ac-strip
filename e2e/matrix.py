"""The integration matrix: build each firmware variant, flash it, run the hardware suite against it.

    uv run python matrix.py                    # every variant, the full suite
    uv run python matrix.py --quick            # smoke + Wi-Fi + CLI + Home Assistant per variant
    uv run python matrix.py ble-wifi.ble-auth-open.wifi-auth-hmac   # just these variants

The bench comes from bench.toml (copy bench.example.toml). Logs land in .matrix/<variant>.log, and the
strip's own USB console beside them in .matrix/<variant>.console.log.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import glob
import os
import socket
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Self, TextIO

import serial

import hostbt
from conftest import (
    FIRMWARE_IMAGE_ENV,
    NO_BLE_ENV,
    STRIP_HOST_ENV,
    WIFI_PSK_ENV,
    WIFI_SSID_ENV,
)
from harness import SECRET, connect, factory_reset, find
from wifi_client import WifiClient

HERE = Path(__file__).resolve().parent
FIRMWARE = HERE.parent / "firmware"
BENCH = HERE / "bench.toml"
LOGS = HERE / ".matrix"
USB_PORTS = ("/dev/cu.usbmodem*", "/dev/ttyACM*")   # macOS, Linux: the XIAO's USB-Serial-JTAG
BOOT_SETTLE_S = 8.0                                   # app boot + first advert
QUICK = "smoke or wifi or cli or hass"
JOIN_TIMEOUT_S = 60.0                                 # associate, DHCP, then mDNS catching up
JOIN_POLL_S = 2.0
CONSOLE_BAUD = 115200     # USB-Serial-JTAG ignores the rate; pyserial wants one
CONSOLE_READ_S = 0.5
CONSOLE_REOPEN_S = 0.2
CONSOLE_CHUNK = 4096


@dataclass(frozen=True)
class Variant:
    transport: str   # the firmware Makefile's settings (firmware/README.md)
    ble_auth: str = "bonded"
    wifi_auth: str = "open"

    @property
    def name(self) -> str:
        parts = [self.transport]
        if self.transport != "wifi":
            parts.append(f"ble-auth-{self.ble_auth}")
        if self.transport != "ble":
            parts.append(f"wifi-auth-{self.wifi_auth}")
        return ".".join(parts)

    @property
    def has_ble(self) -> bool:
        return self.transport != "wifi"

    def make_args(self) -> list[str]:
        return [f"TRANSPORT={self.transport}", f"BLE_AUTH={self.ble_auth}", f"WIFI_AUTH={self.wifi_auth}"]


VARIANTS = (
    Variant("ble"),
    Variant("ble", ble_auth="open"),
    Variant("ble", ble_auth="hmac"),
    Variant("ble-wifi"),   # the default build
    Variant("ble-wifi", wifi_auth="hmac"),
    Variant("ble-wifi", ble_auth="open"),
    Variant("ble-wifi", ble_auth="open", wifi_auth="hmac"),
    Variant("ble-wifi", ble_auth="hmac", wifi_auth="hmac"),
    Variant("ble-wifi", ble_auth="hmac"),
    Variant("wifi"),   # needs USB: joined to the bench Wi-Fi by PROVISIONER first (no BLE to do it over)
    Variant("wifi", wifi_auth="hmac"),
)
PROVISIONER = Variant("ble-wifi", ble_auth="open")   # Wi-Fi settings live in NVS, which a USB flash keeps


@dataclass(frozen=True)
class Bench:
    strip: str                       # BLE address (macOS: the CoreBluetooth UUID)
    board: str                       # strip | bare: a dev board with no strip around it
    flash: str                       # auto | usb | ble
    env: dict[str, str]              # what the suite reads: Wi-Fi, Home Assistant

    @classmethod
    def load(cls, path: Path) -> Bench:
        if not path.is_file():
            sys.exit(f"no {path.name}: copy bench.example.toml to {path.name} and fill it in")
        doc = tomllib.loads(path.read_text())
        wifi, hass = doc.get("wifi", {}), doc.get("hass", {})
        env = {
            "E2E_WIFI_SSID": wifi.get("ssid", ""),
            "E2E_WIFI_PSK": wifi.get("psk", ""),
            "E2E_PHONE_SSH": wifi.get("phone", ""),
            "E2E_PHONE_IFACE": wifi.get("phone_iface", ""),
            "E2E_HASS_URL": hass.get("url", ""),
            "E2E_HASS_SSH": hass.get("ssh", ""),
            "E2E_HASS_TOKEN": hass.get("token", ""),
        }
        return cls(doc["strip"], doc.get("board", "strip"), doc.get("flash", "auto"),
                   {k: v for k, v in env.items() if v and k not in os.environ})   # the environment wins


class Console:
    """Copies the strip's USB console to a file in the background, so a failure has the strip's side too."""

    def __init__(self, port: str, path: Path) -> None:
        self._port = port
        self._path = path
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._copy, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join()

    def _copy(self) -> None:
        with self._path.open("wb") as out:
            while not self._stop.is_set():
                try:
                    with serial.Serial(self._port, CONSOLE_BAUD, timeout=CONSOLE_READ_S) as port:
                        while not self._stop.is_set():
                            out.write(port.read(CONSOLE_CHUNK))
                            out.flush()
                except (serial.SerialException, OSError):
                    self._stop.wait(CONSOLE_REOPEN_S)   # the port drops across a strip reboot


def console(variant: Variant) -> contextlib.AbstractContextManager[object]:
    port = usb_port()
    return Console(port, LOGS / f"{variant.name}.console.log") if port else contextlib.nullcontext()


def usb_port() -> str | None:
    return next((p for pattern in USB_PORTS for p in sorted(glob.glob(pattern))), None)


def run(cmd: list[str], log: TextIO, cwd: Path, env: dict[str, str] | None = None) -> bool:
    log.write(f"\n$ {' '.join(cmd)}\n")
    log.flush()
    return subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                          env={**os.environ, **(env or {})}, check=False).returncode == 0


def flash(variant: Variant, bench: Bench, log: TextIO) -> bool:
    """Build and flash: USB when a port is attached (any mode to any mode), else BLE OTA from the running image."""
    make = ["make", "debug", *variant.make_args(), f"BOARD={bench.board}"]
    over_usb = bench.flash == "usb" or (bench.flash == "auto" and usb_port() is not None)
    if not over_usb and not variant.has_ble:
        log.write("a build without BLE flashes over USB only\n")
        return False
    if over_usb:
        ok = run([*make, "flash"], log, FIRMWARE) and run(["make", "boot"], log, FIRMWARE)
    else:   # the running image gates OTA: unsigned on open, the suite's key on hmac, the host bond on bonded
        ota = [*make, "ota", f"ADDRESS={bench.strip}", "CHANGE=1"]
        ok = run(ota, log, FIRMWARE) or run([*ota, f"KEY={SECRET.hex()}"], log, FIRMWARE)
    time.sleep(BOOT_SETTLE_S)
    return ok


async def _join_bench_wifi(bench: Bench) -> str:
    """Factory-reset the running PROVISIONER build and join it to the bench Wi-Fi over BLE; its mDNS host."""
    setting = {**bench.env, **os.environ}
    ssid, psk = setting.get(WIFI_SSID_ENV), setting.get(WIFI_PSK_ENV)
    if not ssid or psk is None:
        raise RuntimeError(f"a build without BLE needs {WIFI_SSID_ENV} + {WIFI_PSK_ENV} to be joined first")
    host = f"{(await find(bench.strip)).name}.local"
    if hostbt.CAN_UNPAIR and await hostbt.has_bond(bench.strip):
        await hostbt.forget(bench.strip)   # macOS serves a bonded peer's GATT table from cache, the old build's
    async with connect(bench.strip) as s:
        await factory_reset(s)
    async with connect(bench.strip) as s:
        await s.join_wifi(ssid, psk)
    deadline = time.monotonic() + JOIN_TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            if WifiClient(socket.gethostbyname(host)).get("/v1/wifi").json()["state"] == "connected":
                return host
        except OSError:
            pass   # not on the network yet
        await asyncio.sleep(JOIN_POLL_S)
    raise RuntimeError(f"{host} didn't join {ssid} in {JOIN_TIMEOUT_S:.0f}s")


def provision(bench: Bench, log: TextIO) -> str | None:
    """Flash PROVISIONER and join the bench Wi-Fi, for a build without BLE to inherit; its host, None on failure."""
    if not flash(PROVISIONER, bench, log):
        return None
    try:
        host = asyncio.run(_join_bench_wifi(bench))
    except Exception as e:   # noqa: BLE001 — any failure here is the variant's, logged
        log.write(f"provisioning failed: {e!r}\n")
        return None
    log.write(f"provisioned: {host} on the bench Wi-Fi\n")
    return host


def image(variant: Variant, bench: Bench) -> str:
    """The variant's built firmware image, as the Makefile places it."""
    cmd = ["make", "-s", "debug", *variant.make_args(), f"BOARD={bench.board}", "image"]
    return subprocess.run(cmd, cwd=FIRMWARE, capture_output=True, text=True, check=True).stdout.strip()


def test(variant: Variant, bench: Bench, markers: str | None, log: TextIO, host: str | None = None) -> bool:
    cmd = ["uv", "run", "pytest", "-q", "--strip-addr", bench.strip, *(["-m", markers] if markers else [])]
    no_ble = {NO_BLE_ENV: "1", STRIP_HOST_ENV: host} if host else {}
    return run(cmd, log, HERE, {**bench.env, **no_ble, FIRMWARE_IMAGE_ENV: image(variant, bench)})


def summary_line(log_path: Path) -> str:
    lines = [ln for ln in log_path.read_text().splitlines() if " passed" in ln or " failed" in ln]
    return lines[-1].strip("= ") if lines else "no test summary (see log)"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("variants", nargs="*", help=f"default: all — {', '.join(v.name for v in VARIANTS)}")
    p.add_argument("--quick", action="store_true", help=f"per variant, only: {QUICK}")
    p.add_argument("--no-flash", action="store_true", help="test what's on the strip now (one pass)")
    args = p.parse_args()
    bench = Bench.load(BENCH)
    known = {v.name: v for v in VARIANTS}
    unknown = [n for n in args.variants if n not in known]
    if unknown:
        p.error(f"unknown variant(s): {', '.join(unknown)}")
    chosen = [known[n] for n in args.variants] or list(VARIANTS)
    if args.no_flash:
        chosen = chosen[:1]
    LOGS.mkdir(exist_ok=True)
    if sys.platform == "darwin":   # the pairing and forget UI automation fails behind a sleeping or locked display
        subprocess.Popen(["caffeinate", "-di", "-w", str(os.getpid())])
    results: list[tuple[str, str, str]] = []
    for variant in chosen:
        log_path = LOGS / f"{variant.name}.log"
        print(f">>> {variant.name}", flush=True)
        with log_path.open("w") as log:
            host = None
            if not variant.has_ble:
                host = None if args.no_flash else provision(bench, log)
                if host is None:
                    results.append((variant.name, "PROVISION FAILED", str(log_path)))
                    continue
            if not args.no_flash and not flash(variant, bench, log):
                results.append((variant.name, "FLASH FAILED", str(log_path)))
                continue
            with console(variant):
                passed = test(variant, bench, QUICK if args.quick else None, log, host)
        results.append((variant.name, "ok" if passed else "FAILED", summary_line(log_path)))
        print(f"    {results[-1][1]}: {results[-1][2]}", flush=True)
    width = max(len(name) for name, _, _ in results)
    print("\n" + "\n".join(f"{name:<{width}}  {status:<12}  {detail}" for name, status, detail in results))
    return 0 if all(status == "ok" for _, status, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
