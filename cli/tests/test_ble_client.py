"""Tests for the bleak wrapper, with bleak's client/scanner faked.

The fake records GATT traffic and serves canned reads, so every StripClient method, `scan`, and
`connect` is exercised on host — the wire format itself is `protocol`'s job (tested there)."""

import asyncio

import pytest
from bleak.exc import BleakGATTProtocolError, BleakGATTProtocolErrorCode

from art_ac_strip_cli import ble_client, protocol as proto, strip as strip_mod
from art_ac_strip_cli.protocol import PortPowerOnPolicy, PowerOnPolicy


class FakeClient:
    """Stands in for bleak's BleakClient: records writes, serves canned reads."""

    def __init__(self, address: str = "AA:BB:CC:DD:EE:FF", disconnected_callback=None) -> None:
        self.address = address
        self.disconnected_callback = disconnected_callback
        self.mtu_size = 23
        self.reads: dict[str, bytes] = {proto.CHR_INFO: bytes([1, 6])}  # connect() reads the outlet count
        self.writes: list[tuple[str, bytes, bool]] = []
        self.notify: dict[str, object] = {}
        self.connect_calls = 0
        self.disconnect_calls = 0
        self.disconnect_raises = False
        self.fail_reboot_write = False
        self.has_counter_char = False  # open+hmac-cmd strips expose CHR_COUNTER
        self.has_name_char = True  # firmware before names has no CHR_NAME
        self.has_wifi_char = True  # BLE-only builds have no CHR_WIFI
        self.refuse_writes = False  # strip rejects control with refuse_code
        self.refuse_code = BleakGATTProtocolErrorCode.INSUFFICIENT_AUTHENTICATION  # bonded: unbonded link
        self.refuse_reads = False  # bonded strip rejects unbonded reads too

    class _Services:
        def __init__(self, present: set[str]) -> None:
            self._present = present

        def get_characteristic(self, uuid: str):
            return object() if uuid in self._present else None

    @property
    def services(self) -> "FakeClient._Services":
        present = {proto.CHR_COUNTER} if self.has_counter_char else set()
        present |= {proto.CHR_NAME} if self.has_name_char else set()
        return FakeClient._Services(present | ({proto.CHR_WIFI} if self.has_wifi_char else set()))

    async def connect(self) -> None:
        self.connect_calls += 1

    async def disconnect(self) -> None:
        self.disconnect_calls += 1
        if self.disconnect_raises:
            raise RuntimeError("disconnect boom")

    async def read_gatt_char(self, uuid: str) -> bytes:
        if self.refuse_reads:
            raise BleakGATTProtocolError(BleakGATTProtocolErrorCode.INSUFFICIENT_AUTHENTICATION)
        return self.reads[uuid]

    async def write_gatt_char(self, uuid: str, data: bytes, response: bool = False) -> None:
        if self.refuse_writes:
            raise BleakGATTProtocolError(int(self.refuse_code))
        self.writes.append((uuid, bytes(data), response))
        if self.fail_reboot_write and bytes(data) == proto.encode_ota_reboot():
            raise RuntimeError("link dropped before reboot ACK")

    async def start_notify(self, uuid: str, cb) -> None:
        self.notify[uuid] = cb


@pytest.fixture
def fake() -> FakeClient:
    return FakeClient()


@pytest.fixture
def strip(fake: FakeClient) -> ble_client.StripClient:
    return ble_client.StripClient(fake, asyncio.Event(), port_count=6)


# ---- reads -----------------------------------------------------------------


async def test_address_passthrough(strip, fake) -> None:
    assert strip.address == fake.address


async def test_read_serial_decodes_utf8(strip, fake) -> None:
    fake.reads[proto.CHR_DIS_SERIAL] = b"art-ac-strip-test"
    assert await strip.read_serial() == "art-ac-strip-test"


async def test_read_version(strip, fake) -> None:
    fake.reads[proto.CHR_FW_REVISION] = b"1.2.3"
    assert await strip.read_version() == "1.2.3"


async def test_read_status_decodes_mask(strip, fake) -> None:
    fake.reads[proto.CHR_PORTS] = bytes([0x05, 0x00])
    assert await strip.read_status() == 0x05


async def test_read_info_decodes_version_and_count(strip, fake) -> None:
    fake.reads[proto.CHR_INFO] = bytes([1, 6])
    assert await strip.read_info() == (1, 6)


async def test_read_policy_decodes(strip, fake) -> None:
    pol = PowerOnPolicy(
        [
            PortPowerOnPolicy.ON,
            PortPowerOnPolicy.OFF,
            PortPowerOnPolicy.LAST,
            PortPowerOnPolicy.INHERIT,
            PortPowerOnPolicy.OFF,
            PortPowerOnPolicy.OFF,
        ],
        PortPowerOnPolicy.ON,
    )
    fake.reads[proto.CHR_POLICY] = proto.encode_policy(pol)
    got = await strip.read_policy()
    assert got.per_port == pol.per_port and got.system == pol.system


# ---- writes ----------------------------------------------------------------


async def test_set_port_writes_encoded_request(strip, fake) -> None:
    await strip.set_port(2, True)
    assert fake.writes == [(proto.CHR_PORTS, proto.encode_set_port(2, True, 6), True)]


async def test_toggle(strip, fake) -> None:
    await strip.toggle(1)
    assert fake.writes[-1] == (proto.CHR_PORTS, proto.encode_toggle(1, 6), True)


async def test_set_mask(strip, fake) -> None:
    await strip.set_mask(0x07)
    assert fake.writes[-1] == (proto.CHR_PORTS, proto.encode_set_mask(0x07, 6), True)


async def test_all_on(strip, fake) -> None:
    await strip.all_on()
    assert fake.writes[-1] == (proto.CHR_PORTS, proto.encode_all_on(), True)


async def test_all_off(strip, fake) -> None:
    await strip.all_off()
    assert fake.writes[-1] == (proto.CHR_PORTS, proto.encode_all_off(), True)


async def test_write_policy(strip, fake) -> None:
    pol = PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF)
    await strip.write_policy(pol)
    assert fake.writes[-1] == (proto.CHR_POLICY, proto.encode_policy(pol), True)


async def test_set_policy_read_modify_writes_one_port(strip, fake) -> None:
    fake.reads[proto.CHR_POLICY] = proto.encode_policy(
        PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF)
    )
    await strip_mod.set_port_policy(strip, 3, PortPowerOnPolicy.LAST)
    uuid, payload, response = fake.writes[-1]
    assert uuid == proto.CHR_POLICY and response is True
    written = proto.decode_policy(payload, 6)
    assert written.per_port[3] == PortPowerOnPolicy.LAST
    assert written.per_port[0] == PortPowerOnPolicy.OFF  # others untouched


async def test_set_policy_rejects_bad_port_before_io(strip, fake) -> None:
    with pytest.raises(ValueError):
        await strip_mod.set_port_policy(strip, 99, PortPowerOnPolicy.ON)
    assert fake.writes == []


async def test_set_system_policy_read_modify_writes_system(strip, fake) -> None:
    fake.reads[proto.CHR_POLICY] = proto.encode_policy(
        PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF)
    )
    await strip_mod.set_system_policy(strip, PortPowerOnPolicy.LAST)
    assert proto.decode_policy(fake.writes[-1][1], 6).system == PortPowerOnPolicy.LAST


# ---- control authorization -------------------------------------------------


async def test_refused_write_raises_not_authorized(strip, fake) -> None:
    fake.refuse_writes = True  # unbonded link → ATT Insufficient Authentication
    with pytest.raises(ble_client.NotAuthorized):
        await strip.set_port(0, True)


async def test_wrong_hmac_key_raises_not_authorized(monkeypatch) -> None:
    """A wrong key → AUTH_FAILED (0x80). It must surface as NotAuthorized, not a raw BleakError after a
    pointless counter-resync — 0x80 is an auth refusal, so `_write_cmd` skips the replay retry."""
    created: dict = {}

    class FakeBleak(FakeClient):
        def __init__(self, address, disconnected_callback=None):
            super().__init__(address, disconnected_callback)
            self.has_counter_char = True
            self.reads[proto.CHR_COUNTER] = (0).to_bytes(8, "little")
            self.refuse_writes = True
            self.refuse_code = proto.ATT_AUTH_FAILED
            created["client"] = self

    monkeypatch.setattr(ble_client, "BleakClient", FakeBleak)
    async with ble_client.connect("AA", bytes(32)) as strip:
        with pytest.raises(ble_client.NotAuthorized):
            await strip.all_on()


async def test_ensure_controllable_rewrites_current_mask_without_change(strip, fake) -> None:
    fake.reads[proto.CHR_PORTS] = bytes([0x05, 0x00])
    await strip.ensure_controllable()  # rewrites the same mask the strip already holds
    assert fake.writes[-1] == (proto.CHR_PORTS, proto.encode_set_mask(0x05, 6), True)


async def test_ensure_controllable_raises_when_refused(strip, fake) -> None:
    fake.reads[proto.CHR_PORTS] = bytes([0x00, 0x00])
    fake.refuse_writes = True
    with pytest.raises(ble_client.NotAuthorized):
        await strip.ensure_controllable()


async def test_ensure_controllable_raises_when_read_refused(strip, fake) -> None:
    fake.refuse_reads = True  # bonded strips gate reads too
    with pytest.raises(ble_client.NotAuthorized):
        await strip.ensure_controllable()


# ---- notify ----------------------------------------------------------------


async def test_subscribe_status_decodes_and_forwards(strip, fake) -> None:
    got: list[int] = []
    await strip.subscribe_status(got.append)
    fake.notify[proto.CHR_PORTS](None, bytearray([0x05, 0x00]))
    assert got == [0x05]


async def test_subscribe_policy_decodes_and_forwards(strip, fake) -> None:
    got: list[proto.PowerOnPolicy] = []
    await strip.subscribe_policy(got.append)
    fake.notify[proto.CHR_POLICY](None, bytearray([0x01, 0xE4, 0x0F]))  # valid policy blob, system=ON
    assert len(got) == 1 and got[0].system == proto.PortPowerOnPolicy.ON


async def test_subscribe_policy_swallows_bad_payload(strip, fake) -> None:
    got: list[proto.PowerOnPolicy] = []
    await strip.subscribe_policy(got.append)
    fake.notify[proto.CHR_POLICY](None, bytearray())  # wrong length → ProtocolError swallowed
    assert got == []


# ---- update_firmware -------------------------------------------------------


async def test_update_firmware_sequence_and_chunks(strip, fake, tmp_path) -> None:
    image = bytes(range(50))
    path = tmp_path / "fw.bin"
    path.write_bytes(image)
    fake.mtu_size = 23  # chunk = max(20, 23-3) = 20
    strip.disconnected.set()  # reboot confirmed at once
    seen: list[tuple[int, int]] = []

    rebooted = await strip.update_firmware(str(path), lambda s, t: seen.append((s, t)))

    assert rebooted is True
    assert fake.writes[0] == (proto.CHR_OTA_CTRL, proto.encode_ota_begin(50), True)
    data = [w for w in fake.writes if w[0] == proto.CHR_OTA_DATA]
    assert [len(w[1]) for w in data] == [20, 20, 10]
    assert b"".join(w[1] for w in data) == image
    assert (proto.CHR_OTA_CTRL, proto.encode_ota_end(), True) in fake.writes
    assert fake.writes[-1] == (proto.CHR_OTA_CTRL, proto.encode_ota_reboot(), True)
    assert seen == [(20, 50), (40, 50), (50, 50)]


async def test_update_firmware_reboot_write_raises_but_link_drops(strip, fake, tmp_path) -> None:
    path = tmp_path / "fw.bin"
    path.write_bytes(b"\x00" * 10)
    fake.fail_reboot_write = True  # device resets before it can ACK
    strip.disconnected.set()
    assert await strip.update_firmware(str(path)) is True


async def test_update_firmware_reports_not_rebooted(strip, fake, tmp_path, monkeypatch) -> None:
    path = tmp_path / "fw.bin"
    path.write_bytes(b"\x00" * 10)
    fake.mtu_size = 0  # exercises the `mtu_size or 23` fallback

    async def instant_timeout(awaitable, timeout):
        awaitable.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(ble_client.asyncio, "wait_for", instant_timeout)
    assert await strip.update_firmware(str(path)) is False


# ---- scan ------------------------------------------------------------------


class _Dev:
    def __init__(self, name, address):
        self.name = name
        self.address = address


class _Adv:
    def __init__(self, local_name, manufacturer_data):
        self.local_name = local_name
        self.manufacturer_data = manufacturer_data


def _patch_scanner(monkeypatch, results: dict) -> None:
    class FakeScanner:
        @staticmethod
        async def discover(timeout, return_adv):
            return results

    monkeypatch.setattr(ble_client, "BleakScanner", FakeScanner)


async def test_scan_filters_sorts_and_decodes(monkeypatch) -> None:
    _patch_scanner(
        monkeypatch,
        {
            "CC": (
                _Dev("art-ac-strip-bb", "CC"),
                _Adv("art-ac-strip-bb", {proto.ADV_COMPANY_ID: bytes([proto.ADV_SETTINGS_WINDOW_OPEN, 0x03, 0x00])}),
            ),
            "AA": (_Dev(None, "AA"), _Adv("art-ac-strip-aa", {})),
            "ZZ": (_Dev("other-device", "ZZ"), _Adv("other-device", {})),  # filtered: wrong prefix
            "BB": (_Dev(None, "BB"), _Adv(None, {})),  # filtered: no name
        },
    )
    found = await ble_client.scan(1.0)
    assert [f.address for f in found] == ["AA", "CC"]
    assert found[0].name == "art-ac-strip-aa" and found[0].status_mask is None
    assert found[1].status_mask == 0x03
    assert found[1].window_open and not found[0].window_open


async def test_scan_falls_back_to_device_name(monkeypatch) -> None:
    _patch_scanner(monkeypatch, {"AA": (_Dev("art-ac-strip-dev", "AA"), _Adv(None, {}))})
    found = await ble_client.scan()
    assert found[0].name == "art-ac-strip-dev"


# ---- connect ---------------------------------------------------------------


def _patch_client(monkeypatch, created: dict, **client_attrs) -> None:
    class FakeBleak(FakeClient):
        def __init__(self, address, disconnected_callback=None):
            super().__init__(address, disconnected_callback)
            for k, v in client_attrs.items():
                setattr(self, k, v)
            created["client"] = self

    monkeypatch.setattr(ble_client, "BleakClient", FakeBleak)


async def test_connect_yields_client_and_disconnects(monkeypatch) -> None:
    created: dict = {}
    _patch_client(monkeypatch, created)
    async with ble_client.connect("AA:BB") as strip:
        assert isinstance(strip, ble_client.StripClient)
        assert strip.address == "AA:BB"
        assert strip.port_count == 6  # read from the info char at connect
        assert created["client"].connect_calls == 1
    assert created["client"].disconnect_calls == 1


async def test_connect_disconnect_callback_sets_event(monkeypatch) -> None:
    created: dict = {}
    _patch_client(monkeypatch, created)
    async with ble_client.connect("AA") as strip:
        assert not strip.disconnected.is_set()
        created["client"].disconnected_callback(created["client"])  # simulate the peripheral dropping
        await asyncio.sleep(0)  # let call_soon_threadsafe run
        assert strip.disconnected.is_set()


async def test_connect_suppresses_disconnect_error(monkeypatch) -> None:
    created: dict = {}
    _patch_client(monkeypatch, created, disconnect_raises=True)
    async with ble_client.connect("AA"):  # exiting must not raise despite the disconnect error
        pass
    assert created["client"].disconnect_calls == 1


async def test_connect_signs_writes_against_strip_counter(monkeypatch) -> None:
    created: dict = {}
    secret = bytes(range(32))

    class FakeBleak(FakeClient):
        def __init__(self, address, disconnected_callback=None):
            super().__init__(address, disconnected_callback)
            self.has_counter_char = True
            self.reads[proto.CHR_COUNTER] = (41).to_bytes(8, "little")  # strip's current counter
            created["client"] = self

    monkeypatch.setattr(ble_client, "BleakClient", FakeBleak)
    async with ble_client.connect("AA", secret) as strip:
        await strip.all_on()
    writes = [w for w in created["client"].writes if w[0] == proto.CHR_PORTS]
    # signed envelope, counter resumes at strip + 1 = 42
    assert writes and writes[0][1] == proto.sign_command(secret, 42, proto.encode_all_on())


async def test_connect_writes_bare_when_no_counter_char(monkeypatch) -> None:
    created: dict = {}
    _patch_client(monkeypatch, created, has_counter_char=False)
    async with ble_client.connect("AA", bytes(32)) as strip:  # bonding/open strip: nothing to sign
        await strip.all_off()
    writes = [w for w in created["client"].writes if w[0] == proto.CHR_PORTS]
    assert writes and writes[0][1] == proto.encode_all_off()  # bare command, no envelope


async def test_connect_require_auth_without_secret_raises(monkeypatch) -> None:
    created: dict = {}
    _patch_client(monkeypatch, created, has_counter_char=True)
    with pytest.raises(ble_client.AuthRequired):  # open+hmac-cmd strip, no key, control op → fail fast
        async with ble_client.connect("AA", None, require_auth=True):
            pass


async def test_connect_no_secret_read_only_is_allowed(monkeypatch) -> None:
    created: dict = {}
    _patch_client(monkeypatch, created, has_counter_char=True)
    async with ble_client.connect("AA", None, require_auth=False):  # a read signs nothing
        pass
    assert not any(w[0] == proto.CHR_PORTS for w in created["client"].writes)


async def test_read_name(strip, fake) -> None:
    fake.reads[proto.CHR_NAME] = b""
    assert await strip.read_name() is None
    fake.reads[proto.CHR_NAME] = "Grow lights".encode()
    assert await strip.read_name() == "Grow lights"
    fake.has_name_char = False  # firmware that predates names
    with pytest.raises(proto.NameUnsupported):
        await strip.read_name()


@pytest.mark.parametrize(("name", "wire"), [("Grow lights", b"Grow lights"), (None, b"")])
async def test_set_name_writes_utf8_or_clears(strip, fake, name, wire) -> None:
    await strip.set_name(name)
    assert fake.writes == [(proto.CHR_NAME, wire, True)]


async def test_set_name_rejects_bad_text_before_io(strip, fake) -> None:
    with pytest.raises(ValueError, match="control"):
        await strip.set_name("a\tb")
    assert fake.writes == []


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (BleakGATTProtocolErrorCode.WRITE_REQUEST_REJECTED, "rejected the name"),
        (BleakGATTProtocolErrorCode.INVALID_ATTRIBUTE_VALUE_LENGTH, "too long"),
        (BleakGATTProtocolErrorCode.UNLIKELY_ERROR, "couldn't save"),
    ],
)
async def test_set_name_refusal_is_named(strip, fake, code, message) -> None:
    fake.refuse_writes, fake.refuse_code = True, code
    with pytest.raises(ble_client.NameRefused, match=message):
        await strip.set_name("Grow lights")


async def test_set_name_passes_other_errors_through(strip, fake) -> None:
    fake.refuse_writes, fake.refuse_code = True, BleakGATTProtocolErrorCode.INSUFFICIENT_RESOURCE
    with pytest.raises(BleakGATTProtocolError):
        await strip.set_name("Grow lights")


def _patch_hmac_client(monkeypatch, created: dict, counter: int, **client_attrs) -> None:
    reads = {proto.CHR_INFO: bytes([1, 6]), proto.CHR_COUNTER: counter.to_bytes(proto.COUNTER_LEN, "little")}
    _patch_client(monkeypatch, created, has_counter_char=True, reads=reads, **client_attrs)


async def test_set_name_is_signed_on_hmac_strips(monkeypatch) -> None:
    created: dict = {}
    secret = bytes(range(32))
    _patch_hmac_client(monkeypatch, created, 9)
    async with ble_client.connect("AA", secret, require_auth=True) as strip:
        await strip.set_name("Grow lights")
        await strip.set_name(None)
    writes = [w[1] for w in created["client"].writes if w[0] == proto.CHR_NAME]
    assert writes == [proto.sign_command(secret, 10, b"Grow lights"), proto.sign_command(secret, 11, b"")]


async def test_set_name_refusal_on_hmac_strips_survives_the_counter_resync(monkeypatch) -> None:
    code = BleakGATTProtocolErrorCode.WRITE_REQUEST_REJECTED
    _patch_hmac_client(monkeypatch, {}, 0, refuse_writes=True, refuse_code=code)
    async with ble_client.connect("AA", bytes(32)) as strip:
        with pytest.raises(ble_client.NameRefused):
            await strip.set_name("Grow lights")


async def test_wifi_join_then_read(strip, fake) -> None:
    await strip.join_wifi("home", "hunter22")
    assert fake.writes == [(proto.CHR_WIFI, b"\x04homehunter22", True)]
    fake.reads[proto.CHR_WIFI] = bytes([1, 2, 0, 10, 0, 0, 7])
    assert await strip.read_wifi() == proto.WifiLink("station", "connected", None, "10.0.0.7")


async def test_wifi_setup_absent_on_ble_only_builds(strip, fake) -> None:
    fake.has_wifi_char = False
    with pytest.raises(proto.WifiSetupUnsupported):
        await strip.read_wifi()
    with pytest.raises(proto.WifiSetupUnsupported):
        await strip.join_wifi("home", "hunter22")
    with pytest.raises(ValueError, match="password"):
        await strip.join_wifi("home", "short")  # checked before anything else
    assert fake.writes == []
