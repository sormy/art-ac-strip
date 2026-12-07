"""The CLI against the real strip: the shipped `art-ac-strip` command, checked through the harness's own link."""

import asyncio
from pathlib import Path

import pytest

import wire as proto
from harness import SECRET
from lan import Lan

pytestmark = pytest.mark.cli

CLI_PROJECT = Path(__file__).resolve().parent.parent / "cli"
CLI_TIMEOUT_S = 60.0


async def cli(*argv: str, key: bytes | None = None) -> tuple[int, str, str]:
    """Run the CLI; (exit code, stdout, stderr). `key` signs for hmac strips."""
    keyed = ("-k", key.hex()) if key else ()
    proc = await asyncio.create_subprocess_exec(
        "uv", "run", "--quiet", "--project", str(CLI_PROJECT), "art-ac-strip", *keyed, *argv,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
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


@pytest.mark.lan
async def test_wifi_status_over_ble(strip, strip_addr, lan_host):
    rc, out, err = await cli("-a", strip_addr, "wifi", "status")
    assert rc == 0, err
    assert out.strip() == f"station: connected  ip {lan_host}"


@pytest.mark.lan
async def test_switch_over_the_lan(lan: Lan, strip):
    key = SECRET if lan.secret is not None else None
    try:
        rc, _, err = await cli("-H", lan.host, "on", "1", key=key)
        assert rc == 0, err
        assert proto.port_states(await strip.read_status())[1]
        rc, out, err = await cli("-H", lan.host, "status")
        assert rc == 0, err
        assert "1/" in out.splitlines()[0]
    finally:
        rc, _, err = await cli("-H", lan.host, "all-off", key=key)
    assert rc == 0, err

