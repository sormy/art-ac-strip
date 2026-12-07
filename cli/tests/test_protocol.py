import hashlib
import hmac

import pytest

from art_ac_strip_cli import protocol as p
from art_ac_strip_cli.protocol import PortPowerOnPolicy

N = 6  # outlet count the wire codecs are exercised at (the stock strip)


def test_encode_set_port_on_off() -> None:
    # ceil(N/8)=1 byte at N=6 → op + 1 index byte
    assert p.encode_set_port(3, True, N) == bytes([0x02, 3])  # PORT_ON
    assert p.encode_set_port(3, False, N) == bytes([0x03, 3])  # PORT_OFF


@pytest.mark.parametrize("port", [-1, 6, 99])
def test_encode_set_port_rejects_bad_port(port: int) -> None:
    with pytest.raises(ValueError):
        p.encode_set_port(port, True, N)


def test_encode_toggle() -> None:
    assert p.encode_toggle(5, N) == bytes([0x04, 5])  # PORT_TOGGLE
    with pytest.raises(ValueError):
        p.encode_toggle(6, N)


def test_encode_set_mask() -> None:
    assert p.encode_set_mask(0x05, N) == bytes([0x01, 0x05])  # 1 mask byte at N=6
    assert p.encode_set_mask(0x3F, N) == bytes([0x01, 0x3F])  # all 6 outlets


@pytest.mark.parametrize("mask", [0x40, 0x80, 0xFF])
def test_encode_set_mask_rejects_bits_above_count(mask: int) -> None:
    with pytest.raises(ValueError):
        p.encode_set_mask(mask, N)


def test_encode_set_mask_reaches_all_outlets() -> None:
    # The mask is ceil(N/8) bytes, so it reaches every outlet on a wide strip — no 16-bit cap.
    assert p.encode_set_mask((1 << 20) - 1, 20) == bytes([0x01]) + ((1 << 20) - 1).to_bytes(3, "little")
    with pytest.raises(ValueError):
        p.encode_set_mask(1 << 20, 20)  # bit 20 is above outlet 19


def test_encode_all_on_off() -> None:
    assert p.encode_all_on() == bytes([0x05])
    assert p.encode_all_off() == bytes([0x06])


def test_decode_status_is_length_driven() -> None:
    assert p.decode_status(bytes([0x05])) == 0x05  # 1-byte status (≤8 outlets)
    assert p.decode_status(bytes([0x00, 0x01])) == 0x100  # 2-byte status (9–16 outlets), LE
    assert p.decode_status(bytes([0xFF, 0xFF, 0xFF, 0xFF])) == 0xFFFFFFFF  # wide strip
    assert p.decode_status(b"") == 0


def test_port_states() -> None:
    assert p.port_states(0x05, N) == [True, False, True, False, False, False]


def test_status_and_policy_len() -> None:
    assert [p.status_len(n) for n in (1, 8, 9, 16, 17, 255)] == [1, 1, 2, 2, 3, 32]
    assert [p.policy_len(n) for n in (1, 4, 5, 6, 255)] == [2, 2, 3, 3, 65]


def test_decode_info() -> None:
    assert p.decode_info(bytes([1, 6])) == (1, 6)
    assert p.decode_info(bytes([1, 255])) == (1, 255)  # protocol max
    assert p.decode_info(bytes([1, 6, 99])) == (1, 6)  # lenient on trailing bytes


def test_decode_info_bad_length() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_info(bytes([1]))


def test_policy_roundtrip() -> None:
    policy = p.PowerOnPolicy(
        per_port=[
            PortPowerOnPolicy.ON,
            PortPowerOnPolicy.OFF,
            PortPowerOnPolicy.LAST,
            PortPowerOnPolicy.INHERIT,
            PortPowerOnPolicy.ON,
            PortPowerOnPolicy.LAST,
        ],
        system=PortPowerOnPolicy.LAST,
    )
    buf = p.encode_policy(policy)
    # system policy, then ports 0-3 (01,00,10,11)=0xE1, ports 4-5 (01,10)=0x09
    assert buf == bytes([2, 0xE1, 0x09])
    assert p.decode_policy(buf, N) == policy


def test_encode_policy_sizes_off_the_count() -> None:
    # A wider policy just makes a wider payload — no hardcoded outlet count.
    buf = p.encode_policy(p.PowerOnPolicy([PortPowerOnPolicy.ON] * 20, PortPowerOnPolicy.OFF))
    assert len(buf) == p.policy_len(20)  # 1 + ceil(20/4) = 6


def test_encode_policy_rejects_inherit_as_system() -> None:
    with pytest.raises(ValueError):
        p.encode_policy(p.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.INHERIT))


def test_decode_policy_bad_length() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_policy(bytes(p.policy_len(N) - 1), N)


def test_decode_policy_ignores_padding_bits() -> None:
    # ports 4,5 = 01,11; padding bits 4-7 of byte 2 must be ignored (N=6)
    policy = p.decode_policy(bytes([0, 0x00, 0xFD]), N)
    assert policy.per_port[4] == PortPowerOnPolicy.ON
    assert policy.per_port[5] == PortPowerOnPolicy.INHERIT


def test_decode_policy_rejects_inherit_as_system() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_policy(bytes([3, 0, 0]), N)  # byte 0 = Inherit not a system policy


def test_decode_policy_rejects_out_of_range_byte() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_policy(bytes([4, 0, 0]), N)  # 4 is not a valid policy value


def test_decode_adv_status_present() -> None:
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0x2A])}) == 0x2A  # 1-byte status
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0x00, 0x01])}) == 0x100  # 2-byte status, LE


def test_decode_adv_status_absent() -> None:
    assert p.decode_adv_status({}) is None
    assert p.decode_adv_status({0x004C: bytes([1, 2, 3])}) is None
    assert p.decode_adv_status({p.ADV_COMPANY_ID: b""}) is None
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([1])}) is None  # mode byte only, no status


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
    expected_tag = hmac.new(secret, body, hashlib.sha256).digest()[: p.AUTH_TAG_LEN]
    assert out == body + expected_tag
    assert len(out) == len(cmd) + p.COUNTER_LEN + p.AUTH_TAG_LEN


def test_sign_command_changes_with_counter() -> None:
    secret, cmd = bytes(range(32)), bytes([0x04, 0, 0])
    assert p.sign_command(secret, 1, cmd) != p.sign_command(secret, 2, cmd)


def test_decode_counter_roundtrip() -> None:
    assert p.decode_counter((1234).to_bytes(8, "little")) == 1234
    with pytest.raises(p.ProtocolError):
        p.decode_counter(bytes(7))


@pytest.mark.parametrize(
    ("name", "wire"),
    [
        (None, b""),
        ("Grow lights", b"Grow lights"),
        ("Сад", "Сад".encode()),
        ("x" * p.NAME_MAX_LEN, b"x" * p.NAME_MAX_LEN),
        ("é" * (p.NAME_MAX_LEN // 2), "é".encode() * (p.NAME_MAX_LEN // 2)),
    ],
)
def test_encode_name(name: str | None, wire: bytes) -> None:
    assert p.encode_name(name) == wire


@pytest.mark.parametrize(
    "name",
    [
        "",
        "x" * (p.NAME_MAX_LEN + 1),
        "é" * (p.NAME_MAX_LEN // 2 + 1),
        "a\nb",
        "\x00",
        "del\x7f",
        "c1\x9f",
        "soft\u00adhyphen",
        "zero\u200bwidth",
        "bom\ufeff",
        "tag\U000e007f",
    ],
)
def test_encode_name_rejects_what_the_strip_rejects(name: str) -> None:
    with pytest.raises(ValueError, match="name"):
        p.encode_name(name)


@pytest.mark.parametrize(("wire", "name"), [(b"", None), (b"Grow lights", "Grow lights"), ("Сад".encode(), "Сад")])
def test_decode_name(wire: bytes, name: str | None) -> None:
    assert p.decode_name(wire) == name


def test_decode_name_rejects_invalid_utf8() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_name(b"\xff")
