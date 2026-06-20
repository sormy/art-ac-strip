import hashlib
import hmac

import pytest

from art_ac_strip_cli import protocol as p
from art_ac_strip_cli.protocol import PortDefault


def test_encode_set_port_on_off() -> None:
    assert p.encode_set_port(3, True) == bytes([0x02, 3, 1])
    assert p.encode_set_port(3, False) == bytes([0x02, 3, 0])


@pytest.mark.parametrize("port", [-1, 6, 99])
def test_encode_set_port_rejects_bad_port(port: int) -> None:
    with pytest.raises(ValueError):
        p.encode_set_port(port, True)


def test_encode_toggle() -> None:
    assert p.encode_toggle(5) == bytes([0x03, 5, 0])
    with pytest.raises(ValueError):
        p.encode_toggle(6)


def test_encode_set_mask() -> None:
    assert p.encode_set_mask(0x05) == bytes([0x01, 0, 0x05])
    assert p.encode_set_mask(p.PORTS_MASK_ALL) == bytes([0x01, 0, 0x3F])


@pytest.mark.parametrize("mask", [0x40, 0x80, 0xFF])
def test_encode_set_mask_rejects_high_bits(mask: int) -> None:
    with pytest.raises(ValueError):
        p.encode_set_mask(mask)


def test_encode_all_on_off() -> None:
    assert p.encode_all_on() == bytes([0x04, 0, 0])
    assert p.encode_all_off() == bytes([0x05, 0, 0])


def test_decode_status_masks_high_bits() -> None:
    assert p.decode_status(bytes([0xFF])) == 0x3F
    assert p.decode_status(bytes([0x05])) == 0x05


@pytest.mark.parametrize("buf", [b"", b"\x00\x00"])
def test_decode_status_bad_length(buf: bytes) -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_status(buf)


def test_port_states() -> None:
    assert p.port_states(0x05) == [True, False, True, False, False, False]


def test_defaults_roundtrip() -> None:
    defaults = p.Defaults(
        per_port=[PortDefault.ON, PortDefault.OFF, PortDefault.LAST,
                  PortDefault.SYSTEM, PortDefault.ON, PortDefault.LAST],
        system=PortDefault.LAST)
    buf = p.encode_defaults(defaults)
    assert buf == bytes([2, 1, 0, 2, 3, 1, 2])   # system policy, then 6 per-port
    assert p.decode_defaults(buf) == defaults


def test_encode_defaults_rejects_wrong_count() -> None:
    with pytest.raises(ValueError):
        p.encode_defaults(p.Defaults([PortDefault.OFF] * 5, PortDefault.OFF))


def test_encode_defaults_rejects_system_as_system_policy() -> None:
    with pytest.raises(ValueError):
        p.encode_defaults(p.Defaults([PortDefault.OFF] * 6, PortDefault.SYSTEM))


def test_decode_defaults_bad_length() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_defaults(bytes(p.DEFAULTS_LEN - 1))


def test_decode_defaults_bad_per_port_value() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_defaults(bytes([0, 1, 2, 3, 4, 0, 0]))   # per-port byte 4 invalid (system byte 0 ok)


def test_decode_defaults_rejects_system_as_system_policy() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_defaults(bytes([3, 0, 1, 2, 3, 0, 0]))   # byte 0 = SYSTEM not a system policy


def test_decode_adv_status_present() -> None:
    # byte 0 = mode, byte 1 = status
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0x2A])}) == 0x2A


def test_decode_adv_status_masks_high_bits() -> None:
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0xFF])}) == 0x3F


def test_decode_adv_status_absent() -> None:
    assert p.decode_adv_status({}) is None
    assert p.decode_adv_status({0x004C: bytes([1, 2])}) is None
    assert p.decode_adv_status({p.ADV_COMPANY_ID: b""}) is None
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([1])}) is None   # mode byte only, no status


def test_decode_adv_bonding() -> None:
    assert p.decode_adv_bonding({p.ADV_COMPANY_ID: bytes([1, 0x2A])}) is True
    assert p.decode_adv_bonding({p.ADV_COMPANY_ID: bytes([0, 0x2A])}) is False
    assert p.decode_adv_bonding({}) is False


def test_encode_ota_begin() -> None:
    assert p.encode_ota_begin(0x00030D40) == bytes([0x01, 0x40, 0x0D, 0x03, 0x00])


@pytest.mark.parametrize("total", [0, -1])
def test_encode_ota_begin_rejects_empty(total: int) -> None:
    with pytest.raises(ValueError):
        p.encode_ota_begin(total)


def test_encode_ota_end_abort_reboot() -> None:
    assert p.encode_ota_end() == bytes([0x02])
    assert p.encode_ota_abort() == bytes([0x03])
    assert p.encode_ota_reboot() == bytes([0x04])


def test_sign_command_envelope_layout() -> None:
    secret = bytes(range(32))
    cmd = bytes([0x02, 0x03, 0x01])
    out = p.sign_command(secret, 5, cmd)
    body = cmd + (5).to_bytes(8, "little")
    expected_tag = hmac.new(secret, body, hashlib.sha256).digest()[:p.AUTH_TAG_LEN]
    assert out == body + expected_tag
    assert len(out) == len(cmd) + p.COUNTER_LEN + p.AUTH_TAG_LEN


def test_sign_command_changes_with_counter() -> None:
    secret, cmd = bytes(range(32)), bytes([0x04, 0, 0])
    assert p.sign_command(secret, 1, cmd) != p.sign_command(secret, 2, cmd)


def test_decode_counter_roundtrip() -> None:
    assert p.decode_counter((1234).to_bytes(8, "little")) == 1234
    with pytest.raises(p.ProtocolError):
        p.decode_counter(bytes(7))
