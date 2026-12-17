import argparse
import asyncio
import contextlib

import aiohttp
import pytest
from bleak.exc import BleakDeviceNotFoundError

from art_ac_strip_cli import ble_client, cli, finder, protocol as proto, strip as strip_module, tui, wifi_client
from art_ac_strip_cli.protocol import PortPowerOnPolicy


class FakeStrip:
    def __init__(self) -> None:
        self.address = "AA:BB:CC:DD:EE:FF"
        self.port_count = 6
        self.name_unsupported = False
        self.wifi_unsupported = False
        self.wifi_links = [proto.WifiLink("none", "idle", None, None)]  # read in turn; the last one repeats
        self.mask = 0
        self.policy = proto.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF)
        self.serial = "art-ac-strip-test"
        self.name: str | None = None
        self.version = "1.2.3"
        self.serial_raises = False
        self.ota_path: str | None = None
        self.ota_calls = 0
        self.ota_fail_times = 0  # raise on this many leading attempts, then succeed
        self.ota_rebooted = True  # what update_firmware reports (link dropped?)
        self.disconnected = asyncio.Event()
        self.link_error: Exception | None = None
        self.controllable = True  # ensure_controllable() raises NotAuthorized when False
        self.calls: list[tuple] = []

    async def ensure_controllable(self) -> None:
        if not self.controllable:
            raise ble_client.NotAuthorized("control refused")

    async def read_serial(self) -> str:
        if self.serial_raises:
            raise RuntimeError("no DIS")
        return self.serial

    async def read_version(self) -> str:
        return self.version

    async def read_wifi(self) -> proto.WifiLink:
        if self.wifi_unsupported:
            raise proto.WifiSetupUnsupported
        return self.wifi_links.pop(0) if len(self.wifi_links) > 1 else self.wifi_links[0]

    async def join_wifi(self, ssid: str, psk: str) -> None:
        proto.encode_wifi_join(ssid, psk)
        self.calls.append(("join_wifi", ssid, psk))

    async def read_name(self) -> str | None:
        if self.name_unsupported:
            raise proto.NameUnsupported
        return self.name

    async def set_name(self, name: str | None) -> None:
        proto.encode_name(name)
        self.calls.append(("set_name", name))

    async def update_firmware(self, path, progress=None) -> bool:
        self.ota_calls += 1
        if self.ota_calls <= self.ota_fail_times:
            raise RuntimeError("disconnected")
        self.ota_path = path
        if progress:
            progress(1, 1)
        return self.ota_rebooted

    async def read_status(self) -> int:
        return self.mask

    async def read_info(self) -> tuple[int, int]:
        return (1, 6)

    async def read_policy(self) -> proto.PowerOnPolicy:
        return proto.PowerOnPolicy(list(self.policy.per_port), self.policy.system)

    async def enroll(self, secret: bytes) -> None:
        self.calls.append(("enroll", bytes(secret)))

    # Validate inputs through the proto encoders exactly like the real StripClient,
    # so bad ports/masks raise here as they would on the wire.
    async def set_port(self, port: int, on: bool) -> None:
        proto.encode_set_port(port, on, self.port_count)
        self.calls.append(("set_port", port, on))

    async def toggle(self, port: int) -> None:
        proto.encode_toggle(port, self.port_count)
        self.calls.append(("toggle", port))

    async def set_mask(self, mask: int) -> None:
        proto.encode_set_mask(mask, self.port_count)
        self.calls.append(("set_mask", mask))

    async def all_on(self) -> None:
        self.calls.append(("all_on",))

    async def all_off(self) -> None:
        self.calls.append(("all_off",))

    async def write_policy(self, policy: proto.PowerOnPolicy) -> None:
        self.policy = policy


@pytest.fixture
def strip(monkeypatch) -> FakeStrip:
    s = FakeStrip()

    @contextlib.asynccontextmanager
    async def fake_connect(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        yield s

    monkeypatch.setattr(ble_client, "connect", fake_connect)
    return s


def patch_scan(
    monkeypatch, found: list[ble_client.Found], wifi_found: list[wifi_client.WifiFound] | None = None
) -> None:
    async def fake_scan(timeout: float):
        return found

    async def fake_discover(timeout: float):
        return wifi_found or []

    monkeypatch.setattr(ble_client, "scan", fake_scan)
    monkeypatch.setattr(wifi_client, "discover", fake_discover)


# ---- pure renderers --------------------------------------------------------


def test_render_status() -> None:
    out = cli.render_status(
        "art-ac-strip-aa",
        None,
        0x05,
        proto.PowerOnPolicy(
            [
                PortPowerOnPolicy.ON,
                PortPowerOnPolicy.OFF,
                PortPowerOnPolicy.LAST,
                PortPowerOnPolicy.INHERIT,
                PortPowerOnPolicy.OFF,
                PortPowerOnPolicy.OFF,
            ],
            PortPowerOnPolicy.ON,
        ),
        6,
    )
    assert "art-ac-strip-aa   2/6 outlets on" in out
    assert "   0  ON     ON" in out
    assert "   2  ON     LAST" in out
    assert "   1  off    OFF" in out
    assert "   3  off    INHERIT" in out
    assert "system policy: ON" in out


def test_render_status_shows_the_name_beside_the_id() -> None:
    out = cli.render_status(
        "art-ac-strip-aa", "Grow lights", 0, proto.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF), 6
    )
    assert out.startswith("Grow lights (art-ac-strip-aa)   0/6 outlets on")


def test_render_status_fallback_name() -> None:
    out = cli.render_status("", None, 0, proto.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF), 6)
    assert out.startswith("art-ac-strip   0/6 outlets on")


def test_render_scan_empty() -> None:
    assert cli.render_scan([], []) == "no art-ac-strip devices found"


def test_parse_mask_accepts_hex_and_decimal() -> None:
    assert cli._parse_mask("0x07") == 7
    assert cli._parse_mask("7") == 7


def test_describe_error_uses_message_when_present() -> None:
    assert cli.describe_error(RuntimeError("boom")) == "boom"


def test_describe_error_names_empty_exception() -> None:
    assert cli.describe_error(TimeoutError()) == "TimeoutError"


def test_describe_error_surfaces_cause_of_blank_exception() -> None:
    try:
        try:
            raise OSError("link dropped")
        except OSError as cause:
            raise RuntimeError() from cause  # blank message, but a useful cause
    except RuntimeError as e:
        assert cli.describe_error(e) == "RuntimeError: link dropped"


# ---- dispatch --------------------------------------------------------------


def test_status_default_command_reads_only(strip, capsys) -> None:
    strip.mask = 0x05
    assert cli.main(["-a", ADDR, "status"]) == 0
    assert strip.calls == []
    assert "2/6 outlets on" in capsys.readouterr().out


def test_no_subcommand_defaults_to_status(strip) -> None:
    assert cli.main(["-a", ADDR]) == 0


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["on", "2"], ("set_port", 2, True)),
        (["off", "4"], ("set_port", 4, False)),
        (["toggle", "1"], ("toggle", 1)),
        (["all-on"], ("all_on",)),
        (["all-off"], ("all_off",)),
        (["mask", "0x07"], ("set_mask", 7)),
        (["name", "Grow lights"], ("set_name", "Grow lights")),
        (["name", "--clear"], ("set_name", None)),
    ],
)
def test_commands_dispatch(strip, argv, expected) -> None:
    assert cli.main(["-a", ADDR, *argv]) == 0
    assert expected in strip.calls


OFF, LAST, INHERIT, ON = PortPowerOnPolicy.OFF, PortPowerOnPolicy.LAST, PortPowerOnPolicy.INHERIT, PortPowerOnPolicy.ON


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["port-policy", "3", "last"], proto.PowerOnPolicy([OFF, OFF, OFF, LAST, OFF, OFF], OFF)),
        (["port-policy", "2", "inherit"], proto.PowerOnPolicy([OFF, OFF, INHERIT, OFF, OFF, OFF], OFF)),
        (["system-policy", "on"], proto.PowerOnPolicy([OFF] * 6, ON)),
    ],
)
def test_policy_commands_edit_one_field(strip, argv, expected) -> None:
    assert cli.main(["-a", ADDR, *argv]) == 0
    assert strip.policy == expected


@pytest.mark.parametrize(("name", "out", "err"), [("Grow lights", "Grow lights\n", ""), (None, "", "no name set\n")])
def test_name_reads_without_auth(monkeypatch, strip, capsys, name, out, err) -> None:
    strip.name = name
    auth: list[bool] = []

    @contextlib.asynccontextmanager
    async def connect(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        auth.append(require_auth)
        yield strip

    monkeypatch.setattr(ble_client, "connect", connect)
    assert cli.main(["-a", ADDR, "name"]) == 0
    assert cli.main(["-a", ADDR, "name", "Desk"]) == 0
    assert auth == [False, True]
    shown = capsys.readouterr()
    assert shown.out.startswith(out)
    assert shown.err == err


def test_name_rejects_bad_text(strip, capsys) -> None:
    assert cli.main(["-a", ADDR, "name", "x" * 33]) == 1
    assert "name must be 1..32 bytes" in capsys.readouterr().err
    assert strip.calls == []


def test_name_and_clear_are_exclusive(strip, capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["-a", ADDR, "name", "Desk", "--clear"])


def test_status_header_carries_the_name(strip, capsys) -> None:
    strip.name = "Grow lights"
    assert cli.main(["-a", ADDR]) == 0
    assert capsys.readouterr().out.startswith("Grow lights (art-ac-strip-test)   0/6 outlets on")


def test_old_firmware_status_shows_the_id_and_name_says_why(strip, capsys) -> None:
    strip.name_unsupported = True
    assert cli.main(["-a", ADDR]) == 0
    assert capsys.readouterr().out.startswith("art-ac-strip-test   0/6 outlets on")
    assert cli.main(["-a", ADDR, "name"]) == 1
    assert "firmware predates names" in capsys.readouterr().err


def test_command_prints_status_after(strip, capsys) -> None:
    cli.main(["-a", ADDR, "on", "0"])
    assert "outlets on" in capsys.readouterr().out


def test_serial_read_failure_falls_back(strip, capsys) -> None:
    strip.serial_raises = True
    assert cli.main(["-a", ADDR]) == 0
    assert "art-ac-strip   " in capsys.readouterr().out


def test_bad_mask_returns_error(strip, capsys) -> None:
    assert cli.main(["-a", ADDR, "mask", "0xFF"]) == 1
    assert "error:" in capsys.readouterr().err


def test_connect_error_returns_1(monkeypatch, capsys) -> None:
    @contextlib.asynccontextmanager
    async def boom(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        raise RuntimeError("connect failed")
        yield  # pragma: no cover

    monkeypatch.setattr(ble_client, "connect", boom)
    assert cli.main(["-a", ADDR, "on", "1"]) == 1
    assert "error: connect failed" in capsys.readouterr().err


def test_scan_command(monkeypatch, capsys) -> None:
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-aa", "AA:BB", 0x01, False, "open", False)])
    assert cli.main(["scan"]) == 0
    assert "art-ac-strip-aa" in capsys.readouterr().out


def test_status_scans_and_picks_single(monkeypatch, strip) -> None:
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-x", "XX", None, False, "open", False)])
    assert cli.main([]) == 0


def test_no_devices_returns_2(monkeypatch) -> None:
    patch_scan(monkeypatch, [])
    assert cli.main([]) == 2


def test_multiple_devices_prompts(monkeypatch, strip) -> None:
    patch_scan(
        monkeypatch,
        [
            ble_client.Found("a", ADDR, None, False, "open", False),
            ble_client.Found("b", "BB", None, False, "open", False),
        ],
    )
    monkeypatch.setattr("builtins.input", lambda _: "1")
    assert cli.main([]) == 0


def test_multiple_devices_invalid_pick_returns_2(monkeypatch) -> None:
    patch_scan(
        monkeypatch,
        [
            ble_client.Found("a", ADDR, None, False, "open", False),
            ble_client.Found("b", "BB", None, False, "open", False),
        ],
    )
    monkeypatch.setattr("builtins.input", lambda _: "nope")
    assert cli.main([]) == 2


def test_keyboard_interrupt_returns_130(monkeypatch) -> None:
    def boom(coro):
        coro.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.asyncio, "run", boom)
    assert cli.main(["scan"]) == 130


def test_version_command(strip, capsys) -> None:
    strip.version = "9.9.9"
    assert cli.main(["-a", ADDR, "version"]) == 0
    assert capsys.readouterr().out.strip() == "9.9.9"


def test_ota_command_pushes_file(strip, tmp_path, capsys) -> None:
    fw = tmp_path / "art-ac-strip.bin"
    fw.write_bytes(b"\x00" * 1024)
    assert cli.main(["-a", ADDR, "ota", str(fw)]) == 0
    assert strip.ota_path == str(fw)
    assert "rebooting" in capsys.readouterr().err


def test_ota_missing_file_returns_1(strip, capsys) -> None:
    assert cli.main(["-a", ADDR, "ota", "/no/such/file.bin"]) == 1
    assert "no such file" in capsys.readouterr().err


async def _no_sleep(_seconds) -> None:
    pass


def test_ota_retries_then_succeeds(strip, tmp_path, monkeypatch, capsys) -> None:
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"\x00" * 64)
    strip.ota_fail_times = 1  # first attempt drops, second succeeds
    monkeypatch.setattr(cli.asyncio, "sleep", _no_sleep)
    assert cli.main(["-a", ADDR, "ota", str(fw)]) == 0
    assert strip.ota_calls == 2
    assert strip.ota_path == str(fw)
    assert "reconnecting" in capsys.readouterr().err


def test_ota_gives_up_after_attempts(strip, tmp_path, monkeypatch, capsys) -> None:
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"\x00" * 64)
    strip.ota_fail_times = 99  # never succeeds
    monkeypatch.setattr(cli.asyncio, "sleep", _no_sleep)
    assert cli.main(["-a", ADDR, "ota", str(fw)]) == 1
    assert strip.ota_calls == cli._OTA_ATTEMPTS
    assert "failed after" in capsys.readouterr().err


def test_ota_hints_power_cycle_when_reboot_unconfirmed(strip, tmp_path, capsys) -> None:
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"\x00" * 64)
    strip.ota_rebooted = False  # link never dropped → reboot unconfirmed
    assert cli.main(["-a", ADDR, "ota", str(fw)]) == 0
    assert "power-cycle" in capsys.readouterr().err


def test_hold_returns_when_link_drops(strip, capsys) -> None:
    strip.disconnected.set()  # peer already gone → _hold returns at once
    assert cli.main(["-a", ADDR, "hold"]) == 0
    assert "holding link" in capsys.readouterr().err


def test_hold_pings_then_link_drops(strip, monkeypatch) -> None:
    reads = []

    async def fake_read() -> str:
        reads.append(1)
        return "1.0"

    async def stop_sleep(_) -> None:  # one keep-alive ping, then the peer drops
        strip.disconnected.set()

    strip.read_version = fake_read
    monkeypatch.setattr(cli.asyncio, "sleep", stop_sleep)
    assert cli.main(["-a", ADDR, "hold"]) == 0
    assert reads == [1]


def test_hold_stops_on_read_error(strip) -> None:
    async def boom() -> str:
        raise RuntimeError("link gone")

    strip.read_version = boom
    assert cli.main(["-a", ADDR, "hold"]) == 0


# ---- open+hmac-cmd: secret resolution + enroll ---------------------------------


def _args(**kw):
    return argparse.Namespace(**kw)


def test_resolve_secret_prefers_key_flag(monkeypatch) -> None:
    monkeypatch.setenv("ART_AC_STRIP_KEY", "bb" * 32)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: b"\xcc" * 32)
    assert cli._resolve_secret(_args(key="aa" * 32), ADDR) == b"\xaa" * 32


def test_resolve_secret_falls_back_to_env(monkeypatch) -> None:
    monkeypatch.setenv("ART_AC_STRIP_KEY", "bb" * 32)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: b"\xcc" * 32)
    assert cli._resolve_secret(_args(key=None), ADDR) == b"\xbb" * 32


def test_resolve_secret_falls_back_to_keystore(monkeypatch) -> None:
    monkeypatch.delenv("ART_AC_STRIP_KEY", raising=False)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: b"\xcc" * 32)
    assert cli._resolve_secret(_args(key=None), ADDR) == b"\xcc" * 32


def test_malformed_key_is_not_echoed(strip, capsys) -> None:
    assert cli.main(["-a", ADDR, "--key", "s3cr3t-not-hex", "status"]) == 1
    err = capsys.readouterr().err
    assert "key must be hex" in err and "s3cr3t" not in err


def test_resolve_secret_none_when_unknown(monkeypatch) -> None:
    monkeypatch.delenv("ART_AC_STRIP_KEY", raising=False)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: None)
    assert cli._resolve_secret(_args(key=None), ADDR) is None


def test_enroll_writes_secret_and_saves(strip, monkeypatch) -> None:
    saved: dict[str, bytes] = {}
    monkeypatch.setattr(cli.keystore, "save", saved.__setitem__)
    key = "ab" * 32
    assert cli.main(["-a", ADDR, "--key", key, "enroll"]) == 0
    assert ("enroll", bytes.fromhex(key)) in strip.calls
    assert saved == {ADDR: bytes.fromhex(key), strip.serial: bytes.fromhex(key)}  # BLE and -H find it


def test_enroll_generates_when_no_key(strip, monkeypatch) -> None:
    saved = {}
    monkeypatch.setattr(cli.keystore, "save", lambda addr, sec: saved.update(sec=sec))
    assert cli.main(["-a", ADDR, "enroll"]) == 0
    assert len(saved["sec"]) == proto.AUTH_SECRET_LEN  # a fresh random secret was made
    assert ("enroll", saved["sec"]) in strip.calls


def test_enroll_table_full_message(strip, monkeypatch, capsys) -> None:
    async def boom(secret):
        raise RuntimeError("Insufficient Resources (0x11)")

    strip.enroll = boom
    monkeypatch.setattr(cli.keystore, "save", lambda *a: None)
    assert cli.main(["-a", ADDR, "enroll"]) == 1
    assert "key table is full" in capsys.readouterr().err


def test_enroll_generic_failure_hints_button(strip, monkeypatch, capsys) -> None:
    async def boom(secret):
        raise RuntimeError("disconnected")

    strip.enroll = boom
    monkeypatch.setattr(cli.keystore, "save", lambda *a: None)
    assert cli.main(["-a", ADDR, "enroll"]) == 1
    assert "hold the button" in capsys.readouterr().err


WIFI_STRIP = wifi_client.WifiFound("art-ac-strip-a1b2c3", "192.168.1.10:80", 6, "open", "1.2.3", None)
CONNECTED = wifi_client.WifiStatus("station", "connected", False, False, "home", "192.168.1.10", 0, -55, None)


def test_scan_lists_wifi_strips(monkeypatch, capsys) -> None:
    patch_scan(monkeypatch, [], [WIFI_STRIP])
    assert cli.main(["scan"]) == 0
    assert "art-ac-strip-a1b2c3  6 outlets  1.2.3\n  wifi  192.168.1.10  open" in capsys.readouterr().out


def test_scan_survives_wifi_discovery_failure(monkeypatch, capsys) -> None:
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-aa", "AA:BB", 0x01, False, "open", False)])

    async def broken(timeout: float):
        raise OSError("no interface")

    monkeypatch.setattr(wifi_client, "discover", broken)
    assert cli.main(["scan"]) == 0
    out, err = capsys.readouterr()
    assert "art-ac-strip-aa" in out
    assert "LAN discovery failed: no interface" in err


@pytest.mark.parametrize(
    ("found", "wifi_found", "shown"),
    [
        (
            [ble_client.Found("art-ac-strip-x", "AA:BB", 0x3F, False, "bonded", True)],
            [
                wifi_client.WifiFound(
                    "art-ac-strip-x", "art-ac-strip-x.local:80", 6, "open", "v1", "Grow lights", "10.0.0.2"
                )
            ],
            "Grow lights (art-ac-strip-x)  6/6 on  v1\n"
            "  wifi  art-ac-strip-x.local  10.0.0.2  open\n"
            "  ble   AA:BB                           bonded",
        ),
        (
            [ble_client.Found("art-ac-strip-x", "AA:BB", 0x05, True, "open", True)],
            [],
            "art-ac-strip-x  2 on (0x05)\n  wifi  not on this network\n  ble   AA:BB                open  window open",
        ),
        (
            [ble_client.Found("art-ac-strip-x", "AA:BB", None, False, "hmac", False)],
            [],
            "art-ac-strip-x\n  ble  AA:BB  hmac",
        ),
        (
            [],
            [wifi_client.WifiFound("art-ac-strip-x", "10.0.0.2:8080", 6, None, None, None)],
            "art-ac-strip-x  6 outlets\n  wifi  10.0.0.2:8080",
        ),
        (
            [],
            [wifi_client.WifiFound("art-ac-strip-x", "10.0.0.2:80", None, None, None, None)],
            "art-ac-strip-x\n  wifi  10.0.0.2",
        ),
    ],
)
def test_render_scan(found, wifi_found, shown: str) -> None:
    assert cli.render_scan(found, wifi_found) == shown


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (CONNECTED, "station: connected to home  ip 192.168.1.10  -55 dBm"),
        (
            wifi_client.WifiStatus("none", "joining", True, True, "home", None, 0, None, None),
            "none: joining · home\nsetup network: up\nbutton window: open",
        ),
        (
            wifi_client.WifiStatus("none", "idle", True, False, None, None, 0, None, "auth_failed"),
            "none: idle  last error: auth_failed\nsetup network: up",
        ),
        (
            wifi_client.WifiStatus("ap", "serving", False, False, "barn", "192.168.4.1", 2, None, None),
            "ap: serving · barn  ip 192.168.4.1  2 joined",
        ),
    ],
)
def test_render_wifi(status, expected) -> None:
    assert cli.render_wifi(status) == expected


KEY = b"\xcc" * 32
STRIP_ID = "art-ac-strip-a1b2c3"


class WifiSetupStrip:
    """What `wifi` reads before changing anything: the strip's info and whether its window is open."""

    def __init__(self, monkeypatch) -> None:
        self.security = "open"
        self.window = False
        self.keys: dict[str, bytes] = {}
        self.hosts: list[str] = []
        monkeypatch.delenv("ART_AC_STRIP_KEY", raising=False)
        monkeypatch.setattr(wifi_client, "get_info", self._info)
        monkeypatch.setattr(wifi_client, "wifi_status", self._status)
        monkeypatch.setattr(cli.keystore, "load", lambda device: self.keys.get(device))
        monkeypatch.setattr(cli.keystore, "save", lambda device, secret: self.keys.__setitem__(device, secret))
        monkeypatch.setattr(cli.keystore, "generate", lambda: b"\x11" * 32)

    async def _info(self, host: str) -> wifi_client.Info:
        return wifi_client.Info(1, 6, STRIP_ID, "1.2.3", self.security, None)

    async def _status(self, host: str) -> wifi_client.WifiStatus:
        self.hosts.append(host)
        return wifi_client.WifiStatus("station", "connected", True, self.window, "home", "10.0.0.2", 0, -50, None)


@pytest.fixture
def wifi_strip(monkeypatch) -> WifiSetupStrip:
    return WifiSetupStrip(monkeypatch)


class Recorded:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def __call__(self, host: str, *args: str, signer=None, enroll=None) -> wifi_client.WifiStatus:
        self.calls.append({"host": host, "args": args, "signer": signer, "enroll": enroll})
        return CONNECTED


def test_wifi_set_prompts_for_password(monkeypatch, capsys, wifi_strip) -> None:
    join = Recorded()
    monkeypatch.setattr(wifi_client, "wifi_station", join)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "hunter22")
    assert cli.main(["wifi", "station", "home"]) == 0
    assert join.calls == [{"host": wifi_client.AP_HOST, "args": ("home", "hunter22"), "signer": None, "enroll": None}]
    out = capsys.readouterr()
    assert "hunter22" not in out.out
    assert "`wifi status` shows when it has a lease" in out.err


def test_wifi_set_open_network_skips_prompt(monkeypatch, wifi_strip) -> None:
    join = Recorded()

    def no_prompt(prompt: str) -> str:
        raise AssertionError("prompted for an open network")

    monkeypatch.setattr(wifi_client, "wifi_station", join)
    monkeypatch.setattr(cli.getpass, "getpass", no_prompt)
    assert cli.main(["-a", "10.0.0.2", "wifi", "station", "cafe", "--open"]) == 0
    assert join.calls[0]["args"] == ("cafe", "")


def test_wifi_status_and_forget(monkeypatch, capsys, wifi_strip) -> None:
    forget = Recorded()
    monkeypatch.setattr(wifi_client, "wifi_forget", forget)
    assert cli.main(["-a", "10.0.0.2", "wifi", "status"]) == 0
    assert wifi_strip.hosts == ["10.0.0.2"]
    assert cli.main(["-a", "10.0.0.2", "wifi", "forget"]) == 0
    assert forget.calls[0]["host"] == "10.0.0.2"
    assert "station: connected to home" in capsys.readouterr().out


def test_wifi_reports_strip_error(monkeypatch, capsys, wifi_strip) -> None:
    async def refused(host: str, signer=None):
        raise wifi_client.WifiError("storage_failed")

    monkeypatch.setattr(wifi_client, "wifi_forget", refused)
    assert cli.main(["wifi", "forget"]) == 1
    assert "error: storage_failed" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "prompted", "expected"),
    [
        (["wifi", "ap"], False, ("", "")),
        (["wifi", "ap", "--ssid", "barn", "--password"], True, ("barn", "hunter22")),
    ],
)
def test_wifi_ap(monkeypatch, capsys, wifi_strip, argv, prompted, expected) -> None:
    ap = Recorded()
    prompts: list[str] = []

    def prompt(text: str) -> str:
        prompts.append(text)
        return "hunter22"

    monkeypatch.setattr(wifi_client, "wifi_ap", ap)
    monkeypatch.setattr(cli.getpass, "getpass", prompt)
    assert cli.main(argv) == 0
    assert ap.calls[0]["args"] == expected
    assert bool(prompts) == prompted


@pytest.mark.parametrize(("known", "sent"), [(None, b"\x11" * 32), (KEY, KEY)])
def test_wifi_in_the_window_enrolls_our_secret(monkeypatch, capsys, wifi_strip, known, sent) -> None:
    wifi_strip.security, wifi_strip.window = "hmac", True
    if known:
        wifi_strip.keys[STRIP_ID] = known
    ap = Recorded()
    monkeypatch.setattr(wifi_client, "wifi_ap", ap)
    assert cli.main(["wifi", "ap"]) == 0
    assert ap.calls[0]["enroll"] == sent and ap.calls[0]["signer"] is None
    assert wifi_strip.keys[STRIP_ID] == sent
    assert f"secret saved for {STRIP_ID}" in capsys.readouterr().err


def test_wifi_keeps_a_new_secret_the_strip_may_have_taken(monkeypatch, capsys, wifi_strip) -> None:
    wifi_strip.security, wifi_strip.window = "hmac", True
    sent: list[bytes | None] = []

    async def not_in_range(host: str, *args: str, signer=None, enroll=None) -> wifi_client.WifiStatus:
        sent.append(enroll)
        raise wifi_client.WifiError("ssid_not_found")

    monkeypatch.setattr(wifi_client, "wifi_station", not_in_range)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "hunter22")
    assert cli.main(["wifi", "station", "home"]) == 1
    monkeypatch.setattr(cli.keystore, "generate", lambda: b"\x22" * 32)
    assert cli.main(["wifi", "station", "home"]) == 1
    assert sent == [b"\x11" * 32] * 2
    assert wifi_strip.keys[STRIP_ID] == b"\x11" * 32


def test_wifi_forget_in_the_window_enrolls_nothing(monkeypatch, wifi_strip) -> None:
    wifi_strip.security, wifi_strip.window = "hmac", True
    forget = Recorded()
    monkeypatch.setattr(wifi_client, "wifi_forget", forget)
    assert cli.main(["wifi", "forget"]) == 0
    assert forget.calls[0]["signer"] is None
    assert wifi_strip.keys == {}


def test_wifi_window_closed_hints_the_button(monkeypatch, capsys, wifi_strip) -> None:
    async def closed(host: str, *args: str, signer=None, enroll=None) -> wifi_client.WifiStatus:
        raise wifi_client.WifiError("window_closed")

    monkeypatch.setattr(wifi_client, "wifi_ap", closed)
    assert cli.main(["wifi", "ap"]) == 1
    assert "hold the button" in capsys.readouterr().err


def test_wifi_outside_the_window_signs(monkeypatch, wifi_strip) -> None:
    wifi_strip.security = "hmac"
    wifi_strip.keys[STRIP_ID] = KEY
    forget = Recorded()
    monkeypatch.setattr(wifi_client, "wifi_forget", forget)
    assert cli.main(["-a", "10.0.0.2", "wifi", "forget"]) == 0
    assert isinstance(forget.calls[0]["signer"], wifi_client.Signer)


class FakeWifi:
    """Stands in for wifi_client.WifiStrip: records calls, serves a fixed state."""

    def __init__(self) -> None:
        self.info = wifi_client.Info(1, 6, "art-ac-strip-a1b2c3", "1.2.3", "open", None)
        self.port_count = 6
        self.calls: list[tuple[str, object]] = []
        self.secret: bytes | None = None
        self.enroll_error: wifi_client.WifiError | None = None
        self.disconnected = asyncio.Event()
        self.link_error: Exception | None = None

    def use_secret(self, secret: bytes | None) -> None:
        self.secret = secret

    async def enroll(self, secret: bytes) -> None:
        if self.enroll_error:
            raise self.enroll_error
        self.calls.append(("enroll", secret))

    async def read_serial(self) -> str:
        return self.info.id

    async def read_name(self) -> str | None:
        return self.info.name

    async def set_name(self, name: str | None) -> None:
        self.calls.append(("set_name", name))

    async def read_status(self) -> int:
        return 0b1

    async def read_policy(self):
        return proto.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.LAST)

    async def set_port(self, port: int, on: bool) -> None:
        self.calls.append(("set_port", (port, on)))

    async def write_policy(self, policy) -> None:
        self.calls.append(("write_policy", policy))

    async def ensure_controllable(self) -> None:
        self.calls.append(("ensure_controllable", None))

    async def update_firmware(self, path: str) -> None:
        self.calls.append(("update_firmware", path))

    async def subscribe_logs(self, callback) -> None:
        callback("I (1) boot\n")
        self.disconnected.set()  # the stream ends right after


@pytest.fixture
def fake_wifi(monkeypatch, wifi_strip):
    fake = FakeWifi()
    hosts: list[str] = []

    @contextlib.asynccontextmanager
    async def connect(host: str):
        hosts.append(host)
        yield fake

    monkeypatch.setattr(wifi_client, "connect", connect)
    return fake, hosts


def test_host_routes_control_over_wifi(fake_wifi, capsys) -> None:
    fake, hosts = fake_wifi
    assert cli.main(["-a", "10.0.0.7", "on", "3"]) == 0
    assert cli.main(["-a", "10.0.0.7", "system-policy", "on"]) == 0
    assert hosts == ["10.0.0.7", "10.0.0.7"]
    assert fake.calls == [("set_port", (3, True)), ("write_policy", proto.PowerOnPolicy([OFF] * 6, ON))]
    out = capsys.readouterr().out
    assert "art-ac-strip-a1b2c3" in out
    assert "system policy: LAST" in out


@pytest.mark.parametrize(("security", "used"), [("hmac", KEY), ("open", None)])
def test_host_signs_with_the_saved_key_on_hmac_strips(fake_wifi, wifi_strip, security, used) -> None:
    fake, _ = fake_wifi
    fake.info = wifi_client.Info(1, 6, STRIP_ID, "1.2.3", security, None)
    wifi_strip.keys[STRIP_ID] = KEY
    assert cli.main(["-a", "10.0.0.7", "on", "1"]) == 0
    assert fake.secret == used


def test_host_enroll_needs_an_hmac_strip(fake_wifi, wifi_strip, capsys) -> None:
    fake, _ = fake_wifi
    assert cli.main(["-a", "10.0.0.7", "enroll"]) == 1
    assert "isn't in hmac mode" in capsys.readouterr().err
    assert fake.calls == []
    assert wifi_strip.keys == {}


def test_host_enroll_saves_the_secret(fake_wifi, wifi_strip, capsys) -> None:
    fake, _ = fake_wifi
    fake.info = wifi_client.Info(1, 6, STRIP_ID, "1.2.3", "hmac", None)
    assert cli.main(["-a", "10.0.0.7", "enroll"]) == 0
    assert fake.calls == [("enroll", b"\x11" * 32)]
    assert wifi_strip.keys[STRIP_ID] == b"\x11" * 32


@pytest.mark.parametrize(("code", "hint"), [("window_closed", "hold the button"), ("table_full", "factory-reset")])
def test_host_enroll_refused(fake_wifi, wifi_strip, capsys, code, hint) -> None:
    fake, _ = fake_wifi
    fake.info = wifi_client.Info(1, 6, STRIP_ID, "1.2.3", "hmac", None)
    fake.enroll_error = wifi_client.WifiError(code)
    assert cli.main(["-a", "10.0.0.7", "enroll"]) == 1
    assert hint in capsys.readouterr().err
    assert STRIP_ID not in wifi_strip.keys


def test_host_version(fake_wifi, capsys) -> None:
    assert cli.main(["-a", "10.0.0.7", "version"]) == 0
    assert capsys.readouterr().out.strip() == "1.2.3"


def test_host_ota(fake_wifi, capsys, tmp_path) -> None:
    fake, _ = fake_wifi
    image = tmp_path / "fw.bin"
    image.write_bytes(b"\0" * 4096)
    assert cli.main(["-a", "10.0.0.7", "ota", str(image)]) == 0
    assert fake.calls == [("update_firmware", str(image))]
    assert "rebooting" in capsys.readouterr().err


def test_host_ota_checks_the_file_first(fake_wifi, capsys) -> None:
    _, hosts = fake_wifi
    assert cli.main(["-a", "10.0.0.7", "ota", "/nonexistent/fw.bin"]) == 1
    assert hosts == []


def test_host_streams_logs(fake_wifi, capsys) -> None:
    assert cli.main(["-a", "10.0.0.7", "logs"]) == 0
    out = capsys.readouterr()
    assert out.out == "I (1) boot\n"
    assert "stream closed" in out.err


def test_host_refuses_ble_only_commands(fake_wifi, capsys) -> None:
    _, hosts = fake_wifi
    assert cli.main(["-a", "10.0.0.7", "hold"]) == 2
    assert hosts == []
    assert "BLE only" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("error", "shown"),
    [
        (wifi_client.WifiError("setup_network", "control is off on the setup network"), "setup_network"),
        (wifi_client.WifiError(wifi_client.BAD_SIGNATURE), "refused the key — `enroll` (with -a its LAN host)"),
    ],
)
def test_host_reports_strip_errors(monkeypatch, capsys, error, shown) -> None:
    @contextlib.asynccontextmanager
    async def connect(host: str):
        raise error
        yield  # pragma: no cover

    monkeypatch.setattr(wifi_client, "connect", connect)
    patch_info(monkeypatch, {"192.168.4.1": BOTH_ID})
    assert cli.main(["-a", "192.168.4.1", "status"]) == 1
    assert shown in capsys.readouterr().err


def test_host_names_the_strip(fake_wifi, capsys) -> None:
    fake, _ = fake_wifi
    assert cli.main(["-a", "10.0.0.7", "name", "Grow lights"]) == 0
    assert cli.main(["-a", "10.0.0.7", "name", "--clear"]) == 0
    assert fake.calls == [("set_name", "Grow lights"), ("set_name", None)]
    fake.info = wifi_client.Info(1, 6, STRIP_ID, "1.2.3", "open", "Grow lights")
    capsys.readouterr()
    assert cli.main(["-a", "10.0.0.7", "name"]) == 0
    assert capsys.readouterr().out == "Grow lights\n"


JOINING = proto.WifiLink("station", "joining", None, None)


def test_ble_wifi_status(strip, capsys) -> None:
    strip.wifi_links = [proto.WifiLink("station", "connected", None, "192.168.1.208")]
    assert cli.main(["-a", ADDR, "wifi", "status"]) == 0
    assert capsys.readouterr().out == "station: connected  ip 192.168.1.208\n"


@pytest.mark.parametrize(
    ("links", "rc", "out", "err"),
    [
        (
            [JOINING, proto.WifiLink("station", "connected", None, "10.0.0.7")],
            0,
            "connected  ip 10.0.0.7",
            "reach it with -a 10.0.0.7",
        ),
        (
            [JOINING, proto.WifiLink("none", "idle", "auth_failed", None)],
            1,
            "last error: auth_failed",
            "kept its old setting",
        ),
        ([JOINING], 1, "station: joining", "still joining"),
    ],
)
def test_ble_wifi_station_waits_for_the_join(monkeypatch, strip, capsys, links, rc, out, err) -> None:
    monkeypatch.setattr(strip_module, "WIFI_POLL_S", 0)
    monkeypatch.setattr(strip_module, "WIFI_JOIN_TIMEOUT_S", 0.05)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "hunter22")
    strip.wifi_links = links
    assert cli.main(["-a", ADDR, "wifi", "station", "home"]) == rc
    assert ("join_wifi", "home", "hunter22") in strip.calls
    shown = capsys.readouterr()
    assert out in shown.out
    assert err in shown.err


def test_ble_wifi_open_network_skips_the_prompt(strip) -> None:
    strip.wifi_links = [proto.WifiLink("station", "connected", None, "10.0.0.7")]
    assert cli.main(["-a", ADDR, "wifi", "station", "cafe", "--open"]) == 0
    assert ("join_wifi", "cafe", "") in strip.calls


@pytest.mark.parametrize("argv", [["wifi", "ap"], ["wifi", "forget"]])
def test_ble_wifi_leaves_ap_and_forget_to_wifi(strip, capsys, argv) -> None:
    assert cli.main(["-a", ADDR, *argv]) == 1
    assert "LAN only" in capsys.readouterr().err
    assert strip.calls == []


def test_ble_wifi_on_a_strip_without_it(strip, capsys) -> None:
    strip.wifi_unsupported = True
    assert cli.main(["-a", ADDR, "wifi", "status"]) == 1
    assert "doesn't take Wi-Fi over BLE" in capsys.readouterr().err


# ---- which strip: both radios, Wi-Fi first, the last pick remembered ---------

ADDR = "AA:BB:CC:DD:EE:FF"
BOTH_ID = "art-ac-strip-a1b2c3"
BOTH_BLE = ble_client.Found(BOTH_ID, ADDR, None, False, "bonded", True)
BOTH_LAN = wifi_client.WifiFound(BOTH_ID, "10.0.0.7:80", 6, "open", "v1", None)


def patch_info(monkeypatch, answers: dict[str, str]) -> None:
    """wifi_client.get_info: host → the id answering there; any other host is unreachable."""

    async def get_info(host: str) -> wifi_client.Info:
        if host not in answers:
            raise aiohttp.ClientConnectionError("unreachable")
        return wifi_client.Info(1, 6, answers[host], "v1", "open", None)

    monkeypatch.setattr(wifi_client, "get_info", get_info)


def test_pick_prefers_wifi_and_is_remembered(monkeypatch, fake_wifi, capsys) -> None:
    _, hosts = fake_wifi
    patch_scan(monkeypatch, [BOTH_BLE], [BOTH_LAN])
    assert cli.main(["on", "1"]) == 0
    assert hosts == ["10.0.0.7:80"]
    assert "wifi 10.0.0.7:80  ble @AA" in capsys.readouterr().err
    assert finder.load_last() == finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80")


def test_last_pick_used_without_a_scan(monkeypatch, fake_wifi) -> None:
    _, hosts = fake_wifi
    finder.save_last(finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80"))
    patch_info(monkeypatch, {"10.0.0.7:80": BOTH_ID})
    patch_scan(monkeypatch, [])  # a scan would find nothing
    assert cli.main([]) == 0
    assert hosts == ["10.0.0.7:80"]


@pytest.mark.parametrize("answers", [{}, {"10.0.0.7:80": "art-ac-strip-other"}])
def test_last_pick_off_the_lan_falls_back_to_ble(monkeypatch, strip, fake_wifi, answers) -> None:
    _, hosts = fake_wifi
    finder.save_last(finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80"))
    patch_info(monkeypatch, answers)
    patch_scan(monkeypatch, [])
    assert cli.main([]) == 0
    assert hosts == []


def test_last_pick_gone_from_the_lan_scans_again(monkeypatch, strip, capsys) -> None:
    finder.save_last(finder.Target(BOTH_ID, None, None, "10.0.0.7:80"))
    patch_info(monkeypatch, {})
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-x", "XX", None, False, "open", False)])
    assert cli.main([]) == 0
    assert "isn't at 10.0.0.7:80 any more" in capsys.readouterr().err
    assert finder.load_last() == finder.Target("art-ac-strip-x", None, "XX", None)


def test_last_ble_pick_connects_directly(monkeypatch, strip) -> None:
    finder.save_last(finder.Target("art-ac-strip-x", None, "XX", None))
    patch_scan(monkeypatch, [])
    assert cli.main([]) == 0


def test_pick_flag_scans_past_the_last(monkeypatch, strip) -> None:
    finder.save_last(finder.Target("art-ac-strip-old", None, "OLD", None))
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-x", "XX", None, False, "open", False)])
    assert cli.main(["--pick"]) == 0
    assert finder.load_last() == finder.Target("art-ac-strip-x", None, "XX", None)


def test_hold_stays_on_ble_for_a_strip_with_both(monkeypatch, strip, fake_wifi) -> None:
    _, hosts = fake_wifi
    patch_scan(monkeypatch, [BOTH_BLE], [BOTH_LAN])
    strip.disconnected.set()
    assert cli.main(["hold"]) == 0
    assert hosts == []


# ---- ui: the full-screen app, its first strip, and how it connects -----------


class RecordedApp:
    """Stands in for tui.StripApp: keeps what the CLI handed it."""

    made: list["RecordedApp"] = []

    def __init__(self, initial, connect, discover, remember) -> None:
        self.initial, self.connect, self.discover, self.remember = initial, connect, discover, remember
        RecordedApp.made.append(self)

    async def run_async(self) -> None:
        pass


@pytest.fixture
def ui_app(monkeypatch) -> list[RecordedApp]:
    RecordedApp.made = []
    monkeypatch.setattr(tui, "StripApp", RecordedApp)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    return RecordedApp.made


def test_ui_needs_a_terminal(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.main(["ui"]) == 2
    assert "needs a terminal" in capsys.readouterr().err


def test_ui_opens_the_last_pick_unless_told_otherwise(ui_app) -> None:
    last = finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80")
    finder.save_last(last)
    assert cli.main(["ui"]) == 0
    assert cli.main(["--pick", "ui"]) == 0
    assert [app.initial for app in ui_app] == [last, None]
    assert ui_app[0].remember is finder.save_last


def test_ui_with_flags_opens_that_strip(ui_app, monkeypatch) -> None:
    patch_info(monkeypatch, {"10.0.0.7": BOTH_ID})
    assert cli.main(["-a", "10.0.0.7", "ui"]) == 0
    assert cli.main(["-a", ADDR, "ui"]) == 0
    assert [app.initial for app in ui_app] == [
        finder.Target(BOTH_ID, None, None, "10.0.0.7"),
        finder.Target(ADDR, None, ADDR, None),
    ]


def test_ui_host_that_doesnt_answer(ui_app, monkeypatch, capsys) -> None:
    patch_info(monkeypatch, {})
    assert cli.main(["-a", "10.0.0.7", "ui"]) == 1
    assert "unreachable" in capsys.readouterr().err
    assert ui_app == []


def test_ui_discovers_both_radios(ui_app, monkeypatch) -> None:
    patch_scan(monkeypatch, [BOTH_BLE], [BOTH_LAN])
    assert cli.main(["ui"]) == 0
    assert asyncio.run(ui_app[0].discover()) == [finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80")]


@pytest.mark.parametrize("security", ["open", "hmac"])
async def test_connector_prefers_wifi_and_signs_for_hmac(fake_wifi, monkeypatch, security) -> None:
    fake, hosts = fake_wifi
    fake.info = wifi_client.Info(1, 6, BOTH_ID, "v1", security, None)
    monkeypatch.setattr(cli.keystore, "load", lambda key: b"\x22" * 32 if key == BOTH_ID else None)
    patch_info(monkeypatch, {"10.0.0.7:80": BOTH_ID})
    connect = cli._connector(cli._parse_args([]))
    async with connect(finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80")) as strip:
        assert strip is fake
    assert hosts == ["10.0.0.7:80"]
    assert fake.secret == (b"\x22" * 32 if security == "hmac" else None)


async def test_connector_falls_back_to_ble(strip, fake_wifi, monkeypatch) -> None:
    _, hosts = fake_wifi
    patch_info(monkeypatch, {})
    connect = cli._connector(cli._parse_args([]))
    async with connect(finder.Target(BOTH_ID, None, ADDR, "10.0.0.7:80")) as linked:
        assert linked is strip
    assert hosts == []


async def test_connector_with_no_way_in(monkeypatch) -> None:
    patch_info(monkeypatch, {})
    connect = cli._connector(cli._parse_args([]))
    with pytest.raises(ConnectionError, match="isn't at 10.0.0.7:80"):
        async with connect(finder.Target(BOTH_ID, None, None, "10.0.0.7:80")):
            pass


@pytest.fixture
def ble_addresses(monkeypatch, strip) -> list[str]:
    """The addresses BLE connects reach, against the `strip` fake."""
    seen: list[str] = []

    @contextlib.asynccontextmanager
    async def connect(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        seen.append(address)
        yield strip

    monkeypatch.setattr(ble_client, "connect", connect)
    return seen


@pytest.mark.parametrize("at", [ADDR, "aa:bb:cc:dd:ee:ff", "B4F7ED99-E4E2-18A5-68D2-531457373841"])
def test_at_a_ble_address_goes_straight_to_ble(monkeypatch, ble_addresses, at) -> None:
    patch_scan(monkeypatch, [], [BOTH_LAN])  # a scan would offer Wi-Fi
    assert cli.main(["-a", at, "on", "1"]) == 0
    assert ble_addresses == [at]
    assert finder.load_last() is None  # given, not picked


@pytest.mark.parametrize("at", [BOTH_ID, "Grow lights"])
def test_at_a_name_is_looked_up_on_both_radios(monkeypatch, fake_wifi, ble_addresses, at) -> None:
    _, hosts = fake_wifi
    named = wifi_client.WifiFound(BOTH_ID, "10.0.0.7:80", 6, "open", "v1", "Grow lights")
    patch_scan(monkeypatch, [BOTH_BLE], [named])
    assert cli.main(["-a", at, "on", "1"]) == 0
    assert (hosts, ble_addresses) == (["10.0.0.7:80"], [])
    assert finder.load_last() == finder.Target(BOTH_ID, "Grow lights", ADDR, "10.0.0.7:80")


@pytest.mark.parametrize(
    ("found", "shown"),
    [
        ([], "no strip in range called 'Grow lights'"),
        (
            [wifi_client.WifiFound(f"art-ac-strip-{n}", f"{n}.local:80", 6, "open", "v1", "Grow lights") for n in "xy"],
            "several strips called 'Grow lights'",
        ),
    ],
)
def test_at_a_name_needs_exactly_one_strip(monkeypatch, capsys, found, shown) -> None:
    patch_scan(monkeypatch, [], found)
    assert cli.main(["-a", "Grow lights", "status"]) == 1
    assert shown in capsys.readouterr().err


def test_at_a_host_that_doesnt_answer(monkeypatch, fake_wifi, capsys) -> None:
    _, hosts = fake_wifi
    patch_info(monkeypatch, {})
    assert cli.main(["-a", "art-ac-strip-a1b2c3.local", "status"]) == 1
    assert hosts == []
    assert "art-ac-strip-a1b2c3.local: unreachable" in capsys.readouterr().err


@pytest.mark.parametrize(("argv", "hinted"), [([], True), (["-a", ADDR], False)])
def test_a_strip_out_of_ble_range(monkeypatch, capsys, argv, hinted) -> None:
    @contextlib.asynccontextmanager
    async def connect(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        raise BleakDeviceNotFoundError(address)
        yield  # pragma: no cover

    monkeypatch.setattr(ble_client, "connect", connect)
    finder.save_last(finder.Target(BOTH_ID, None, ADDR, None))
    assert cli.main([*argv, "status"]) == 1
    assert ("-p picks another" in capsys.readouterr().err) == hinted


def test_at_the_last_picks_name_skips_the_scan(monkeypatch, fake_wifi, ble_addresses) -> None:
    _, hosts = fake_wifi
    finder.save_last(finder.Target(BOTH_ID, "Grow lights", ADDR, "10.0.0.7:80"))
    patch_scan(monkeypatch, [])  # a scan would find nothing
    patch_info(monkeypatch, {"10.0.0.7:80": BOTH_ID})
    assert cli.main(["-a", "Grow lights", "on", "1"]) == 0
    patch_info(monkeypatch, {})  # off the LAN: BLE
    assert cli.main(["-a", BOTH_ID, "on", "1"]) == 0
    assert (hosts, ble_addresses) == (["10.0.0.7:80"], [ADDR])
