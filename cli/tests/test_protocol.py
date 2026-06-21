import hashlib
import hmac

import pytest

from art_ac_strip_cli import protocol as p
from art_ac_strip_cli.protocol import PortPowerOnPolicy


def test_encode_set_port_on_off() -> None:
    assert p.encode_set_port(3, True) == bytes([0x02, 3, 0])    # PORT_ON
    assert p.encode_set_port(3, False) == bytes([0x03, 3, 0])   # PORT_OFF


@pytest.mark.parametrize("port", [-1, 6, 99])
def test_encode_set_port_rejects_bad_port(port: int) -> None:
    with pytest.raises(ValueError):
        p.encode_set_port(port, True)


def test_encode_toggle() -> None:
    assert p.encode_toggle(5) == bytes([0x04, 5, 0])   # PORT_TOGGLE
    with pytest.raises(ValueError):
        p.encode_toggle(6)


def test_encode_set_mask() -> None:
    assert p.encode_set_mask(0x05) == bytes([0x01, 0x05, 0x00])   # mask_lo ‖ mask_hi
    assert p.encode_set_mask(p.PORTS_MASK_ALL) == bytes([0x01, 0x3F, 0x00])


@pytest.mark.parametrize("mask", [0x40, 0x80, 0xFF])
def test_encode_set_mask_rejects_high_bits(mask: int) -> None:
    with pytest.raises(ValueError):
        p.encode_set_mask(mask)


def test_encode_all_on_off() -> None:
    assert p.encode_all_on() == bytes([0x05, 0, 0])
    assert p.encode_all_off() == bytes([0x06, 0, 0])


def test_decode_status_masks_high_bits() -> None:
    assert p.decode_status(bytes([0xFF, 0xFF])) == 0x3F   # 16-bit LE, masked to N
    assert p.decode_status(bytes([0x05, 0x00])) == 0x05


@pytest.mark.parametrize("buf", [b"", b"\x00", b"\x00\x00\x00"])
def test_decode_status_bad_length(buf: bytes) -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_status(buf)


def test_port_states() -> None:
    assert p.port_states(0x05) == [True, False, True, False, False, False]


def test_decode_info() -> None:
    assert p.decode_info(bytes([1, 6])) == (1, 6)
    assert p.decode_info(bytes([1, 6, 99])) == (1, 6)   # lenient on trailing bytes


def test_decode_info_bad_length() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_info(bytes([1]))


def test_policy_roundtrip() -> None:
    policy = p.PowerOnPolicy(
        per_port=[PortPowerOnPolicy.ON, PortPowerOnPolicy.OFF, PortPowerOnPolicy.LAST,
                  PortPowerOnPolicy.INHERIT, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST],
        system=PortPowerOnPolicy.LAST)
    buf = p.encode_policy(policy)
    # system policy, then ports 0-3 (01,00,10,11)=0xE1, ports 4-5 (01,10)=0x09
    assert buf == bytes([2, 0xE1, 0x09])
    assert p.decode_policy(buf) == policy


def test_encode_policy_rejects_wrong_count() -> None:
    with pytest.raises(ValueError):
        p.encode_policy(p.PowerOnPolicy([PortPowerOnPolicy.OFF] * 5, PortPowerOnPolicy.OFF))


def test_encode_policy_rejects_inherit_as_system() -> None:
    with pytest.raises(ValueError):
        p.encode_policy(p.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.INHERIT))


def test_decode_policy_bad_length() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_policy(bytes(p.POLICY_LEN - 1))


def test_decode_policy_ignores_padding_bits() -> None:
    # ports 4,5 = 01,11; padding bits 4-7 of byte 2 must be ignored (N=6)
    policy = p.decode_policy(bytes([0, 0x00, 0xFD]))
    assert policy.per_port[4] == PortPowerOnPolicy.ON
    assert policy.per_port[5] == PortPowerOnPolicy.INHERIT


def test_decode_policy_rejects_inherit_as_system() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_policy(bytes([3, 0, 0]))   # byte 0 = Inherit not a system policy


def test_decode_policy_rejects_out_of_range_byte() -> None:
    with pytest.raises(p.ProtocolError):
        p.decode_policy(bytes([4, 0, 0]))   # 4 is not a valid policy value


def test_decode_adv_status_present() -> None:
    # byte 0 = mode, bytes 1-2 = 16-bit LE status
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0x2A, 0x00])}) == 0x2A


def test_decode_adv_status_masks_high_bits() -> None:
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0xFF, 0xFF])}) == 0x3F


def test_decode_adv_status_absent() -> None:
    assert p.decode_adv_status({}) is None
    assert p.decode_adv_status({0x004C: bytes([1, 2, 3])}) is None
    assert p.decode_adv_status({p.ADV_COMPANY_ID: b""}) is None
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([1])}) is None        # mode byte only
    assert p.decode_adv_status({p.ADV_COMPANY_ID: bytes([0, 0x05])}) is None  # status truncated (need 2 B)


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
