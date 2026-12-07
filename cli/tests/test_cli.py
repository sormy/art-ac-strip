import argparse
import asyncio
import contextlib

import pytest

from art_ac_strip_cli import ble_client, cli, protocol as proto, tui
from art_ac_strip_cli.protocol import PortPowerOnPolicy


class FakeStrip:
    def __init__(self) -> None:
        self.address = "AA:BB:CC:DD:EE:FF"
        self.port_count = 6
        self.name_unsupported = False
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

    async def set_policy(self, port: int, value: PortPowerOnPolicy) -> None:
        self.calls.append(("set_policy", port, value))

    async def set_system_policy(self, value: PortPowerOnPolicy) -> None:
        self.calls.append(("set_system_policy", value))


@pytest.fixture
def strip(monkeypatch) -> FakeStrip:
    s = FakeStrip()

    @contextlib.asynccontextmanager
    async def fake_connect(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        yield s

    monkeypatch.setattr(ble_client, "connect", fake_connect)
    return s


def patch_scan(monkeypatch, found: list[ble_client.Found]) -> None:
    async def fake_scan(timeout: float):
        return found

    monkeypatch.setattr(ble_client, "scan", fake_scan)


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
    assert cli.render_scan([]) == "no art-ac-strip devices found"


def test_render_scan_with_and_without_status() -> None:
    out = cli.render_scan(
        [ble_client.Found("art-ac-strip-aa", "AA:BB", 0x05), ble_client.Found("art-ac-strip-bb", "CC:DD", None)]
    )
    assert "art-ac-strip-aa  @AA:BB   2 on (0x05)" in out
    assert "art-ac-strip-bb  @CC:DD   status not advertised" in out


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
    assert cli.main(["-a", "AA", "status"]) == 0
    assert strip.calls == []
    assert "2/6 outlets on" in capsys.readouterr().out


def test_no_subcommand_defaults_to_status(strip) -> None:
    assert cli.main(["-a", "AA"]) == 0


@pytest.mark.parametrize(
    "argv,expected",
    [
        (["on", "2"], ("set_port", 2, True)),
        (["off", "4"], ("set_port", 4, False)),
        (["toggle", "1"], ("toggle", 1)),
        (["all-on"], ("all_on",)),
        (["all-off"], ("all_off",)),
        (["mask", "0x07"], ("set_mask", 7)),
        (["port-policy", "3", "last"], ("set_policy", 3, PortPowerOnPolicy.LAST)),
        (["port-policy", "2", "system"], ("set_policy", 2, PortPowerOnPolicy.INHERIT)),
        (["system-policy", "on"], ("set_system_policy", PortPowerOnPolicy.ON)),
        (["name", "Grow lights"], ("set_name", "Grow lights")),
        (["name", "--clear"], ("set_name", None)),
    ],
)
def test_commands_dispatch(strip, argv, expected) -> None:
    assert cli.main(["-a", "AA", *argv]) == 0
    assert expected in strip.calls


@pytest.mark.parametrize(("name", "out", "err"), [("Grow lights", "Grow lights\n", ""), (None, "", "no name set\n")])
def test_name_reads_without_auth(monkeypatch, strip, capsys, name, out, err) -> None:
    strip.name = name
    auth: list[bool] = []

    @contextlib.asynccontextmanager
    async def connect(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        auth.append(require_auth)
        yield strip

    monkeypatch.setattr(ble_client, "connect", connect)
    assert cli.main(["-a", "AA", "name"]) == 0
    assert cli.main(["-a", "AA", "name", "Desk"]) == 0
    assert auth == [False, True]
    shown = capsys.readouterr()
    assert shown.out.startswith(out)
    assert shown.err == err


def test_name_rejects_bad_text(strip, capsys) -> None:
    assert cli.main(["-a", "AA", "name", "x" * 33]) == 1
    assert "name must be 1..32 bytes" in capsys.readouterr().err
    assert strip.calls == []


def test_name_and_clear_are_exclusive(strip, capsys) -> None:
    with pytest.raises(SystemExit):
        cli.main(["-a", "AA", "name", "Desk", "--clear"])


def test_status_header_carries_the_name(strip, capsys) -> None:
    strip.name = "Grow lights"
    assert cli.main(["-a", "AA"]) == 0
    assert capsys.readouterr().out.startswith("Grow lights (art-ac-strip-test)   0/6 outlets on")


def test_old_firmware_status_shows_the_id_and_name_says_why(strip, capsys) -> None:
    strip.name_unsupported = True
    assert cli.main(["-a", "AA"]) == 0
    assert capsys.readouterr().out.startswith("art-ac-strip-test   0/6 outlets on")
    assert cli.main(["-a", "AA", "name"]) == 1
    assert "firmware predates names" in capsys.readouterr().err


def test_command_prints_status_after(strip, capsys) -> None:
    cli.main(["-a", "AA", "on", "0"])
    assert "outlets on" in capsys.readouterr().out


def test_serial_read_failure_falls_back(strip, capsys) -> None:
    strip.serial_raises = True
    assert cli.main(["-a", "AA"]) == 0
    assert "art-ac-strip   " in capsys.readouterr().out


def test_bad_mask_returns_error(strip, capsys) -> None:
    assert cli.main(["-a", "AA", "mask", "0xFF"]) == 1
    assert "error:" in capsys.readouterr().err


def test_connect_error_returns_1(monkeypatch, capsys) -> None:
    @contextlib.asynccontextmanager
    async def boom(address: str, secret: bytes | None = None, *, require_auth: bool = False):
        raise RuntimeError("connect failed")
        yield  # pragma: no cover

    monkeypatch.setattr(ble_client, "connect", boom)
    assert cli.main(["-a", "AA", "on", "1"]) == 1
    assert "error: connect failed" in capsys.readouterr().err


def test_scan_command(monkeypatch, capsys) -> None:
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-aa", "AA:BB", 0x01)])
    assert cli.main(["scan"]) == 0
    assert "art-ac-strip-aa" in capsys.readouterr().out


def test_status_scans_and_picks_single(monkeypatch, strip) -> None:
    patch_scan(monkeypatch, [ble_client.Found("art-ac-strip-x", "XX", None)])
    assert cli.main([]) == 0


def test_no_devices_returns_2(monkeypatch) -> None:
    patch_scan(monkeypatch, [])
    assert cli.main([]) == 2


def test_multiple_devices_prompts(monkeypatch, strip) -> None:
    patch_scan(monkeypatch, [ble_client.Found("a", "AA", None), ble_client.Found("b", "BB", None)])
    monkeypatch.setattr("builtins.input", lambda _: "1")
    assert cli.main([]) == 0


def test_multiple_devices_invalid_pick_returns_2(monkeypatch) -> None:
    patch_scan(monkeypatch, [ble_client.Found("a", "AA", None), ble_client.Found("b", "BB", None)])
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
    assert cli.main(["-a", "AA", "version"]) == 0
    assert capsys.readouterr().out.strip() == "9.9.9"


def test_ota_command_pushes_file(strip, tmp_path, capsys) -> None:
    fw = tmp_path / "art-ac-strip.bin"
    fw.write_bytes(b"\x00" * 1024)
    assert cli.main(["-a", "AA", "ota", str(fw)]) == 0
    assert strip.ota_path == str(fw)
    assert "rebooting" in capsys.readouterr().err


def test_ota_missing_file_returns_1(strip, capsys) -> None:
    assert cli.main(["-a", "AA", "ota", "/no/such/file.bin"]) == 1
    assert "no such file" in capsys.readouterr().err


async def _no_sleep(_seconds) -> None:
    pass


def test_ota_retries_then_succeeds(strip, tmp_path, monkeypatch, capsys) -> None:
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"\x00" * 64)
    strip.ota_fail_times = 1  # first attempt drops, second succeeds
    monkeypatch.setattr(cli.asyncio, "sleep", _no_sleep)
    assert cli.main(["-a", "AA", "ota", str(fw)]) == 0
    assert strip.ota_calls == 2
    assert strip.ota_path == str(fw)
    assert "reconnecting" in capsys.readouterr().err


def test_ota_gives_up_after_attempts(strip, tmp_path, monkeypatch, capsys) -> None:
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"\x00" * 64)
    strip.ota_fail_times = 99  # never succeeds
    monkeypatch.setattr(cli.asyncio, "sleep", _no_sleep)
    assert cli.main(["-a", "AA", "ota", str(fw)]) == 1
    assert strip.ota_calls == cli._OTA_ATTEMPTS
    assert "failed after" in capsys.readouterr().err


def test_ota_hints_power_cycle_when_reboot_unconfirmed(strip, tmp_path, capsys) -> None:
    fw = tmp_path / "fw.bin"
    fw.write_bytes(b"\x00" * 64)
    strip.ota_rebooted = False  # link never dropped → reboot unconfirmed
    assert cli.main(["-a", "AA", "ota", str(fw)]) == 0
    assert "power-cycle" in capsys.readouterr().err


def test_hold_returns_when_link_drops(strip, capsys) -> None:
    strip.disconnected.set()  # peer already gone → _hold returns at once
    assert cli.main(["-a", "AA", "hold"]) == 0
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
    assert cli.main(["-a", "AA", "hold"]) == 0
    assert reads == [1]


def test_hold_stops_on_read_error(strip) -> None:
    async def boom() -> str:
        raise RuntimeError("link gone")

    strip.read_version = boom
    assert cli.main(["-a", "AA", "hold"]) == 0


def test_ui_command_dispatches(strip, monkeypatch) -> None:
    seen = []

    async def fake_run(s):
        seen.append(s)

    monkeypatch.setattr(tui, "run", fake_run)
    assert cli.main(["-a", "AA", "ui"]) == 0
    assert seen == [strip]


def test_ui_refuses_to_start_when_not_authorized(strip, monkeypatch, capsys) -> None:
    started = []
    monkeypatch.setattr(tui, "run", lambda s: started.append(s))  # must never run
    strip.controllable = False
    assert cli.main(["-a", "AA", "ui"]) == 1
    assert started == []
    assert "control refused" in capsys.readouterr().err


# ---- open+hmac-cmd: secret resolution + enroll ---------------------------------


def _args(**kw):
    return argparse.Namespace(**kw)


def test_resolve_secret_prefers_key_flag(monkeypatch) -> None:
    monkeypatch.setenv("ART_AC_STRIP_KEY", "bb" * 32)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: b"\xcc" * 32)
    assert cli._resolve_secret(_args(key="aa" * 32), "AA") == b"\xaa" * 32


def test_resolve_secret_falls_back_to_env(monkeypatch) -> None:
    monkeypatch.setenv("ART_AC_STRIP_KEY", "bb" * 32)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: b"\xcc" * 32)
    assert cli._resolve_secret(_args(key=None), "AA") == b"\xbb" * 32


def test_resolve_secret_falls_back_to_keystore(monkeypatch) -> None:
    monkeypatch.delenv("ART_AC_STRIP_KEY", raising=False)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: b"\xcc" * 32)
    assert cli._resolve_secret(_args(key=None), "AA") == b"\xcc" * 32


def test_resolve_secret_none_when_unknown(monkeypatch) -> None:
    monkeypatch.delenv("ART_AC_STRIP_KEY", raising=False)
    monkeypatch.setattr(cli.keystore, "load", lambda _a: None)
    assert cli._resolve_secret(_args(key=None), "AA") is None


def test_enroll_writes_secret_and_saves(strip, monkeypatch) -> None:
    saved = {}
    monkeypatch.setattr(cli.keystore, "save", lambda addr, sec: saved.update(addr=addr, sec=sec))
    key = "ab" * 32
    assert cli.main(["-a", "AA", "--key", key, "enroll"]) == 0
    assert ("enroll", bytes.fromhex(key)) in strip.calls
    assert saved == {"addr": "AA", "sec": bytes.fromhex(key)}


def test_enroll_generates_when_no_key(strip, monkeypatch) -> None:
    saved = {}
    monkeypatch.setattr(cli.keystore, "save", lambda addr, sec: saved.update(sec=sec))
    assert cli.main(["-a", "AA", "enroll"]) == 0
    assert len(saved["sec"]) == proto.AUTH_SECRET_LEN  # a fresh random secret was made
    assert ("enroll", saved["sec"]) in strip.calls


def test_enroll_table_full_message(strip, monkeypatch, capsys) -> None:
    async def boom(secret):
        raise RuntimeError("Insufficient Resources (0x11)")

    strip.enroll = boom
    monkeypatch.setattr(cli.keystore, "save", lambda *a: None)
    assert cli.main(["-a", "AA", "enroll"]) == 1
    assert "key table is full" in capsys.readouterr().err


def test_enroll_generic_failure_hints_button(strip, monkeypatch, capsys) -> None:
    async def boom(secret):
        raise RuntimeError("disconnected")

    strip.enroll = boom
    monkeypatch.setattr(cli.keystore, "save", lambda *a: None)
    assert cli.main(["-a", "AA", "enroll"]) == 1
    assert "hold the button" in capsys.readouterr().err
