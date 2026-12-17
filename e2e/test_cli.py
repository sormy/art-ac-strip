"""The CLI against the real strip: the shipped `art-ac-strip` command, checked through the harness's own link."""

import asyncio
import json
import os
import tempfile
from pathlib import Path

import pytest

import wire as proto
from harness import SECRET
from wifi_client import WifiClient

pytestmark = pytest.mark.cli

CLI_PROJECT = Path(__file__).resolve().parent.parent / "cli"
CLI_TIMEOUT_S = 60.0
CLI_CONFIG = tempfile.mkdtemp(prefix="e2e-cli-")   # the CLI's saved secrets: never the user's own


async def cli(*argv: str, key: bytes | None = None) -> tuple[int, str, str]:
    """Run the CLI; (exit code, stdout, stderr). `key` signs for hmac strips."""
    keyed = ("-k", key.hex()) if key else ()
    proc = await asyncio.create_subprocess_exec(
        "uv", "run", "--quiet", "--project", str(CLI_PROJECT), "art-ac-strip", *keyed, *argv,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "XDG_CONFIG_HOME": CLI_CONFIG},
    )
    out, err = await asyncio.wait_for(proc.communicate(), CLI_TIMEOUT_S)
    return proc.returncode or 0, out.decode(), err.decode()


def _key(strip) -> bytes | None:
    return SECRET if strip.secret is not None else None


async def _resync(strip) -> None:
    """The CLI's signed writes spent counters the harness doesn't know of."""
    if strip.secret is not None:
        await strip.sync_counter()


async def test_status_over_ble(strip, strip_addr):
    rc, out, err = await cli("-a", strip_addr, "status", key=_key(strip))
    assert rc == 0, err
    assert "outlets on" in out and "system policy:" in out


async def test_switch_over_ble(strip, strip_addr):
    try:
        rc, _, err = await cli("-a", strip_addr, "on", "0", key=_key(strip))
        assert rc == 0, err
        assert proto.port_states(await strip.read_status())[0]
    finally:
        rc, _, err = await cli("-a", strip_addr, "all-off", key=_key(strip))
    assert rc == 0, err
    assert await strip.read_status() == 0


async def test_name_over_ble(strip, strip_addr):
    try:
        rc, _, err = await cli("-a", strip_addr, "name", "Bench strip", key=_key(strip))
        assert rc == 0, err
        assert await strip.read_name() == "Bench strip"
        rc, out, _ = await cli("-a", strip_addr, "name")
        assert out.strip() == "Bench strip"
    finally:
        await _resync(strip)
        await strip.write_name(None)


@pytest.mark.wifi
async def test_wifi_status_over_ble(strip, strip_addr, wifi_host):
    rc, out, err = await cli("-a", strip_addr, "wifi", "status")
    assert rc == 0, err
    assert out.strip() == f"station: connected  ip {wifi_host}"


@pytest.mark.wifi
async def test_switch_over_wifi(wifi: WifiClient):
    key = SECRET if wifi.secret is not None else None
    try:
        rc, _, err = await cli("-H", wifi.host, "on", "1", key=key)
        assert rc == 0, err
        assert wifi.get("/v1/ports").json()["on"][1] is True
        rc, out, err = await cli("-H", wifi.host, "status")
        assert rc == 0, err
        assert "1/" in out.splitlines()[0]
    finally:
        rc, _, err = await cli("-H", wifi.host, "all-off", key=key)
    assert rc == 0, err



@pytest.mark.wifi
async def test_last_pick_reached_over_wifi_without_a_scan(wifi: WifiClient):
    """No -a or -H: the remembered strip, straight over the LAN (a scan would also see strips not on the bench)."""
    device_id = wifi.get("/v1/info").json()["id"]
    last = Path(CLI_CONFIG) / "art-ac-strip" / "last.json"
    last.parent.mkdir(parents=True, exist_ok=True)
    last.write_text(json.dumps({"id": device_id, "name": None, "address": None, "host": wifi.host}))
    try:
        rc, out, err = await cli("status")
    finally:
        last.unlink()
    assert rc == 0, err
    assert device_id in out.splitlines()[0]
    assert "scanning" not in err
