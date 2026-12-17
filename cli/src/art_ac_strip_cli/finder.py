"""Which strip to talk to: both radios scanned into one entry per strip, and the last pick remembered."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from . import ble_client, wifi_client


@dataclass(frozen=True)
class Target:
    id: str
    name: str | None  # the strip's label, as the LAN announces it
    address: str | None  # BLE
    host: str | None  # LAN, "name.local:port"


def merge(ble: list[ble_client.Found], lan: list[wifi_client.WifiFound]) -> list[Target]:
    """One target per strip id, sorted by id: the advertised BLE name is the same id the LAN announces."""
    addresses = {f.name: f.address for f in ble}
    lan_by_id = {f.id: f for f in lan}
    ids = sorted(addresses.keys() | lan_by_id.keys())
    return [
        Target(
            strip_id,
            lan_by_id[strip_id].name if strip_id in lan_by_id else None,
            addresses.get(strip_id),
            lan_by_id[strip_id].host if strip_id in lan_by_id else None,
        )
        for strip_id in ids
    ]


async def discover_lan(timeout: float) -> list[wifi_client.WifiFound]:
    try:
        return await wifi_client.discover(timeout)
    except OSError as e:  # no usable network interface: BLE results still stand
        print(f"warning: LAN discovery failed: {e}", file=sys.stderr)
        return []


async def discover(timeout: float) -> list[Target]:
    ble, lan = await asyncio.gather(ble_client.scan(timeout), discover_lan(timeout))
    return merge(ble, lan)


def _path() -> Path:
    config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config / "art-ac-strip" / "last.json"


def load_last() -> Target | None:
    """The strip picked last time; None before the first pick or when the file doesn't read as one."""
    try:
        doc = json.loads(_path().read_text())
        strip_id, name, address, host = doc["id"], doc["name"], doc["address"], doc["host"]
        if not isinstance(strip_id, str) or not all(v is None or isinstance(v, str) for v in (name, address, host)):
            raise TypeError("not a strip")
        return Target(strip_id, name, address, host)
    except FileNotFoundError:
        return None
    except (ValueError, KeyError, TypeError):
        print(f"warning: ignoring unreadable {_path()}", file=sys.stderr)
        return None


def save_last(target: Target) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(target), indent=2))
