"""The integration matrix: build each firmware variant, flash it, run the hardware suite against it.

    uv run python matrix.py                    # every variant, the full suite
    uv run python matrix.py --quick            # smoke + LAN + CLI + Home Assistant per variant
    uv run python matrix.py bw-open-lan-hmac   # just these variants

The bench comes from bench.toml (copy bench.example.toml). Logs land in .matrix/<variant>.log.
"""

from __future__ import annotations

import argparse
import glob
import os
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from harness import SECRET

HERE = Path(__file__).resolve().parent
FIRMWARE = HERE.parent / "firmware"
BENCH = HERE / "bench.toml"
LOGS = HERE / ".matrix"
USB_PORTS = ("/dev/cu.usbmodem*", "/dev/ttyACM*")   # macOS, Linux: the XIAO's USB-Serial-JTAG
BOOT_SETTLE_S = 8.0                                   # app boot + first advert
QUICK = "smoke or lan or cli or hass"


@dataclass(frozen=True)
class Variant:
    name: str
    sdkconfig: tuple[str, ...]   # firmware/sdkconfig.* fragments over the debug defaults
    what: str


VARIANTS = (
    Variant("ble-bonded", (), "BLE only, bonded (the release default)"),
    Variant("ble-open", ("sdkconfig.open",), "BLE only, open"),
    Variant("ble-hmac", ("sdkconfig.openhmac-cmd",), "BLE only, open+hmac-cmd"),
    Variant("bw-bonded-lan-open", ("sdkconfig.ble_wifi",), "BLE bonded + LAN open"),
    Variant("bw-bonded-lan-hmac", ("sdkconfig.ble_wifi", "sdkconfig.lan-hmac"), "BLE bonded + LAN hmac"),
    Variant("bw-open-lan-open", ("sdkconfig.ble_wifi", "sdkconfig.open"), "BLE open + LAN open"),
    Variant("bw-open-lan-hmac", ("sdkconfig.ble_wifi", "sdkconfig.open", "sdkconfig.lan-hmac"),
            "BLE open + LAN hmac"),
    Variant("bw-hmac-lan-hmac", ("sdkconfig.ble_wifi", "sdkconfig.openhmac-cmd", "sdkconfig.lan-hmac"),
            "BLE open+hmac-cmd + LAN hmac"),
)


@dataclass(frozen=True)
class Bench:
    strip: str                       # BLE address (macOS: the CoreBluetooth UUID)
    extra_sdkconfig: tuple[str, ...]  # e.g. sdkconfig.bare-board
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
            "E2E_HASS_URL": hass.get("url", ""),
            "E2E_HASS_SSH": hass.get("ssh", ""),
            "E2E_HASS_TOKEN": hass.get("token", ""),
        }
        return cls(doc["strip"], tuple(doc.get("extra_sdkconfig", ())), doc.get("flash", "auto"),
                   {k: v for k, v in env.items() if v and k not in os.environ})   # the environment wins


def usb_port() -> str | None:
    return next((p for pattern in USB_PORTS for p in sorted(glob.glob(pattern))), None)


def run(cmd: list[str], log: TextIO, cwd: Path, env: dict[str, str] | None = None) -> bool:
    log.write(f"\n$ {' '.join(cmd)}\n")
    log.flush()
    return subprocess.run(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                          env={**os.environ, **(env or {})}).returncode == 0


def flash(variant: Variant, bench: Bench, log: TextIO) -> bool:
    """Build and flash: USB when a port is attached (any mode to any mode), else BLE OTA from the running image."""
    config = ";".join((*variant.sdkconfig, *bench.extra_sdkconfig))
    make = ["make", "debug", f"BUILD_DIR=.build/e2e-{variant.name}", f"EXTRA_SDKCFG={config}"]
    over_usb = bench.flash == "usb" or (bench.flash == "auto" and usb_port() is not None)
    if over_usb:
        ok = run([*make, "flash"], log, FIRMWARE) and run(["make", "boot"], log, FIRMWARE)
    else:   # the running image gates OTA: unsigned on open, the suite's key on hmac, the host bond on bonded
        ok = run([*make, "ota", f"ADDRESS={bench.strip}"], log, FIRMWARE) or \
            run([*make, "ota", f"ADDRESS={bench.strip}", f"KEY={SECRET.hex()}"], log, FIRMWARE)
    time.sleep(BOOT_SETTLE_S)
    return ok


def test(bench: Bench, markers: str | None, log: TextIO) -> bool:
    cmd = ["uv", "run", "pytest", "-q", "--strip-addr", bench.strip, *(["-m", markers] if markers else [])]
    return run(cmd, log, HERE, bench.env)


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
        print(f">>> {variant.name}: {variant.what}", flush=True)
        with log_path.open("w") as log:
            if not args.no_flash and not flash(variant, bench, log):
                results.append((variant.name, "FLASH FAILED", str(log_path)))
                continue
            passed = test(bench, QUICK if args.quick else None, log)
        results.append((variant.name, "ok" if passed else "FAILED", summary_line(log_path)))
        print(f"    {results[-1][1]}: {results[-1][2]}", flush=True)
    width = max(len(name) for name, _, _ in results)
    print("\n" + "\n".join(f"{name:<{width}}  {status:<12}  {detail}" for name, status, detail in results))
    return 0 if all(status == "ok" for _, status, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
