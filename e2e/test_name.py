"""The strip's name over BLE: a label beside the fixed id, persisted, validated."""

import pytest
from bleak.exc import BleakGATTProtocolError, BleakGATTProtocolErrorCode

import wire as proto

pytestmark = pytest.mark.main

UNICODE_NAME = "Café ☕ 🌱"
REJECTED = BleakGATTProtocolErrorCode.WRITE_REQUEST_REJECTED
TOO_LONG = BleakGATTProtocolErrorCode.INVALID_ATTRIBUTE_VALUE_LENGTH


@pytest.mark.parametrize("name", ["Grow lights", UNICODE_NAME, "x" * proto.NAME_MAX])
async def test_name_round_trip(strip, name):
    try:
        await strip.write_name(name)
        assert await strip.read_name() == name
    finally:
        await strip.write_name(None)
    assert await strip.read_name() is None


@pytest.mark.parametrize(("raw", "code"), [
    ("tab\there".encode(), REJECTED),
    ("zero\u200bwidth".encode(), REJECTED),   # a format (Cf) character
    (b"\xff\xfe", REJECTED),
    (("x" * (proto.NAME_MAX + 1)).encode(), TOO_LONG),
])
async def test_bad_name_refused_with_its_code(strip, raw, code):
    await strip.write_name("Keep")
    try:
        with pytest.raises(BleakGATTProtocolError) as refused:
            await strip.client.write_gatt_char(proto.CHR_NAME, strip._wrap(raw), response=True)
        assert refused.value.args[0] == code
        assert await strip.read_name() == "Keep"
    finally:
        await strip.write_name(None)
