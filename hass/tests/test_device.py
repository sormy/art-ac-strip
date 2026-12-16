"""Unit tests for the device layer: advertisement decode + write payloads."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakCharacteristicNotFoundError, BleakError

from homeassistant.exceptions import HomeAssistantError

from custom_components.art_ac_strip import const, device
from custom_components.art_ac_strip.device import StripDevice
from custom_components.art_ac_strip.strip import StripInfo


class FakeBLEDevice:
    def __init__(self, address: str = "AA:BB:CC:DD:EE:FF") -> None:
        self.address = address


class FakeClient:
    """Records writes and replays a canned status read."""

    def __init__(
        self,
        status: int,
        policy: bytes = bytes(3),
        counter: int | None = None,  # set → strip exposes CHR_COUNTER (open+hmac-cmd), at this value
        has_ports: bool = True,  # cleared → simulate incomplete GATT discovery
        name: bytes | None = None,  # set → strip exposes CHR_NAME with this value
    ) -> None:
        self._name = name
        self._status = status
        self._policy = bytes(policy)
        self._counter = counter
        self._has_ports = has_ports
        self.written: list[tuple[str, bytes]] = []
        self.disconnected = False
        self.is_connected = True  # held-connection model checks this on reuse

    async def pair(self) -> bool:
        return True

    class _Services:
        def __init__(self, present: set[str]) -> None:
            self._present = present

        def get_characteristic(self, uuid: str):
            return object() if uuid in self._present else None

    @property
    def services(self) -> "FakeClient._Services":
        present = {
            const.CHR_PORTS: self._has_ports,
            const.CHR_COUNTER: self._counter is not None,
            const.CHR_NAME: self._name is not None,
        }
        return FakeClient._Services({uuid for uuid, exposed in present.items() if exposed})

    async def write_gatt_char(self, uuid: str, payload: bytes, response: bool) -> None:
        self.written.append((uuid, bytes(payload)))
        if uuid == const.CHR_POLICY:
            self._policy = bytes(payload)

    async def read_gatt_char(self, uuid: str) -> bytes:
        if uuid == const.CHR_COUNTER and self._counter is not None:
            return self._counter.to_bytes(const.COUNTER_LEN, "little")
        if uuid == const.CHR_INFO:
            return bytes([1, 6])  # [version][port_count]
        if uuid == const.CHR_NAME and self._name is not None:
            return self._name
        if uuid == const.CHR_POLICY:
            return self._policy
        return bytes([self._status])

    async def start_notify(self, uuid: str, callback) -> None:
        # the strip pushes the current value on subscribe (mirrors the firmware notify_initial)
        if uuid == const.CHR_POLICY:
            callback(None, bytearray(self._policy))
        elif uuid == const.CHR_PORTS:
            callback(None, bytearray([self._status & 0xFF, (self._status >> 8) & 0xFF]))

    async def disconnect(self) -> None:
        self.disconnected = True
        self.is_connected = False


@pytest.fixture
def dev() -> StripDevice:
    d = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")
    d.port_count = 6  # a discovered 6-outlet strip (setup applies this from the entry)
    return d


def adv(mask: int | None, bonding: int = 0) -> dict[int, bytes]:
    # mfg payload: byte 0 = security mode, bytes 1-2 = 16-bit LE status (omitted when mask is None)
    if mask is None:
        return {const.ADV_COMPANY_ID: bytes([bonding])}
    return {const.ADV_COMPANY_ID: bytes([bonding, mask & 0xFF, (mask >> 8) & 0xFF])}


def test_initial_state_unknown(dev: StripDevice) -> None:
    assert dev.mask is None
    assert dev.is_on(0) is None


def test_advertisement_sets_mask_and_fires_callback(dev: StripDevice) -> None:
    calls = []
    dev.register_callback(lambda: calls.append(dev.mask))
    dev.update_advertisement(FakeBLEDevice(), adv(0b000101))
    assert dev.mask == 0b000101
    assert dev.is_on(0) is True
    assert dev.is_on(1) is False
    assert dev.is_on(2) is True
    assert calls == [0b000101]


def test_advertisement_masks_high_bits(dev: StripDevice) -> None:
    dev.update_advertisement(FakeBLEDevice(), adv(0xFF))
    assert dev.mask == 0x3F  # clamped to the 6 outlets


def test_advert_too_narrow_falls_back_to_notify(dev: StripDevice, caplog) -> None:
    dev.port_count = 20  # needs ceil(20/8)=3 status bytes; a 2-byte advert can't cover it
    dev.update_advertisement(FakeBLEDevice(), adv(0b101))
    assert dev.advert_has_status is False  # ignore the partial advert, read over the connection
    assert dev.mask is None
    assert "using the connection instead" in caplog.text


def test_advertisement_without_company_id_keeps_mask(dev: StripDevice) -> None:
    dev.update_advertisement(FakeBLEDevice(), adv(0b1))
    dev.update_advertisement(FakeBLEDevice(), adv(None))
    assert dev.mask == 0b1


def test_advert_has_status_false_for_mode_only(dev: StripDevice) -> None:
    assert dev.advert_has_status is None
    dev.update_advertisement(FakeBLEDevice(), adv(None))  # mode byte only (ADV_STATUS_BYTE=n)
    assert dev.advert_has_status is False


def test_advert_has_status_sticky_true(dev: StripDevice) -> None:
    dev.update_advertisement(FakeBLEDevice(), adv(0b1))  # status-bearing advert
    assert dev.advert_has_status is True
    dev.update_advertisement(FakeBLEDevice(), adv(None))  # a later mode-only advert must not un-flag it
    assert dev.advert_has_status is True


def test_callback_fires_only_on_change(dev: StripDevice) -> None:
    calls = []
    dev.register_callback(lambda: calls.append(1))
    dev.update_advertisement(FakeBLEDevice(), adv(0b1))
    dev.update_advertisement(FakeBLEDevice(), adv(0b1))
    assert calls == [1]


def test_unregister_callback(dev: StripDevice) -> None:
    calls = []
    unregister = dev.register_callback(lambda: calls.append(1))
    unregister()
    dev.update_advertisement(FakeBLEDevice(), adv(0b1))
    assert calls == []


@pytest.fixture
def fake_connect(monkeypatch):
    """Patch establish_connection; expose the client for assertions."""
    holder: dict[str, FakeClient] = {}

    def make(status: int) -> None:
        async def _connect(_cls, _ble_device, _name, **_kw):
            client = FakeClient(status)
            holder["client"] = client
            return client

        monkeypatch.setattr(device, "establish_connection", _connect)

    make.holder = holder  # type: ignore[attr-defined]
    return make


async def test_set_port_writes_payload_and_holds_connection(dev, fake_connect) -> None:
    fake_connect(0b000100)
    await dev.set_port(2, True)
    client = fake_connect.holder["client"]
    assert client.written == [(const.CHR_PORTS, bytes([const.OP_PORT_ON, 2]))]
    assert not client.disconnected  # held for reuse, not dropped per command
    await dev.async_shutdown()  # released (and idle timer cancelled) on shutdown
    assert client.disconnected


async def test_set_port_off_payload(dev, fake_connect) -> None:
    fake_connect(0)
    await dev.set_port(5, False)
    assert fake_connect.holder["client"].written[0][1] == bytes([const.OP_PORT_OFF, 5])


def test_port_count_unknown_until_set() -> None:
    dev = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")
    assert dev.port_count is None  # never fabricated — read from the info char at setup
    assert dev.policy is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (None, None),  # firmware from before names: no characteristic
        (b"", None),  # unset
        ("Grow lights ☀".encode(), "Grow lights ☀"),
        (b"bad \xff", "bad \ufffd"),
    ],
)
async def test_read_info_returns_outlet_count_and_name(monkeypatch, name, expected) -> None:
    client = FakeClient(0, name=name)
    patch_connect(monkeypatch, client)
    dev = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")
    assert await dev.async_read_info() == StripInfo(port_count=6, name=expected)
    assert dev.port_count == 6


async def test_read_info_raises_on_short_payload(monkeypatch) -> None:
    client = FakeClient(0)

    async def _short(_uuid: str) -> bytes:
        return b"\x01"  # version only, no count → never trust it

    monkeypatch.setattr(client, "read_gatt_char", _short)
    patch_connect(monkeypatch, client)
    dev = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")
    with pytest.raises(BleakError):
        await dev.async_read_info()
    assert dev.port_count is None


def patch_connect(monkeypatch, client: FakeClient) -> None:
    async def _connect(_cls, _ble, _name, **_kw):
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)


async def test_control_signs_command_against_counter(monkeypatch) -> None:
    secret = bytes(range(32))
    client = FakeClient(0, counter=41)  # strip's current replay counter
    patch_connect(monkeypatch, client)
    dev = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123", secret)
    dev.port_count = 6
    await dev.set_port(0, True)
    command = bytes([const.OP_PORT_ON, 0])
    assert (const.CHR_PORTS, device.sign_command(secret, 42, command)) in client.written  # resumes at +1


async def test_control_without_key_fails_fast(monkeypatch) -> None:
    client = FakeClient(0, counter=0)  # strip offers CHR_COUNTER...
    patch_connect(monkeypatch, client)
    dev = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")  # ...but we hold no key
    dev.port_count = 6
    reauths: list[None] = []
    dev.on_auth_failed = lambda: reauths.append(None)
    with pytest.raises(HomeAssistantError, match="needs an HMAC key"):
        await dev.set_port(0, True)
    assert reauths == [None]
    assert not any(uuid == const.CHR_PORTS for uuid, _ in client.written)


async def test_read_policy_without_key_is_allowed(monkeypatch) -> None:
    client = FakeClient(0, policy=bytes(3), counter=0)  # counter char present
    patch_connect(monkeypatch, client)
    dev = StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")  # no key, but a read signs nothing
    await dev.async_load_policy()  # must not raise
    assert dev.policy is not None


async def test_load_policy_unpacks(dev, monkeypatch) -> None:
    # system=LAST(2); ports 0..5 = ON,OFF,INHERIT,LAST,ON,INHERIT → packed [2, 0xB1, 0x0D]
    patch_connect(monkeypatch, FakeClient(0, policy=bytes([2, 0xB1, 0x0D])))
    await dev.async_load_policy()
    assert dev.policy is not None
    assert dev.policy.system == 2
    assert dev.policy.per_port == [1, 0, 3, 2, 1, 3]


async def test_set_port_policy_uses_cached_policy(dev, monkeypatch) -> None:
    client = FakeClient(0, policy=bytes([1, 0, 0]))  # system ON, all ports OFF
    patch_connect(monkeypatch, client)
    await dev.async_load_policy()  # cache populated; set must not re-read
    await dev.set_port_policy(2, const.PORT_POLICY_OPTIONS["Inherit"])
    assert client.written[-1] == (const.CHR_POLICY, bytes([1, 0x30, 0x00]))  # port 2 → Inherit (wire 3)
    assert dev.policy is not None
    assert dev.policy.per_port[2] == 3


async def test_set_system_policy_reads_first_when_unknown(dev, monkeypatch) -> None:
    patch_connect(monkeypatch, FakeClient(0, policy=bytes([0, 0, 0])))
    assert dev.policy is None
    await dev.set_system_policy(const.SYSTEM_POLICY_OPTIONS["Last state"])
    assert dev.policy is not None
    assert dev.policy.system == 2


async def test_set_system_policy_uses_cached_policy(dev, monkeypatch) -> None:
    client = FakeClient(0, policy=bytes([0, 0x09, 0x00]))  # system OFF; ports 0,1 = ON,LAST
    patch_connect(monkeypatch, client)
    await dev.async_load_policy()  # cache populated; set must not re-read
    await dev.set_system_policy(const.SYSTEM_POLICY_OPTIONS["On"])
    assert client.written[-1] == (const.CHR_POLICY, bytes([1, 0x09, 0x00]))
    assert dev.policy is not None
    assert dev.policy.system == 1


async def test_set_port_policy_reads_first_when_unknown(dev, monkeypatch) -> None:
    client = FakeClient(0, policy=bytes([2, 0, 0]))
    patch_connect(monkeypatch, client)
    assert dev.policy is None
    await dev.set_port_policy(0, const.PORT_POLICY_OPTIONS["On"])
    assert dev.policy is not None
    assert dev.policy.per_port[0] == 1


async def test_incomplete_discovery_fails_fast(dev, monkeypatch) -> None:
    # Link dropped mid-discovery: control characteristic absent → raise, never misread
    # as "open" and add a dead device. Guards every op (here: detect).
    patch_connect(monkeypatch, FakeClient(0, has_ports=False))
    with pytest.raises(BleakError):
        await dev.async_detect_mode()


async def test_detect_mode_hmac_when_counter_char_present(dev, monkeypatch) -> None:
    patch_connect(monkeypatch, FakeClient(0, counter=0))
    assert await dev.async_detect_mode() == "hmac"


async def test_detect_mode_open_when_no_counter_char(dev, monkeypatch) -> None:
    # no counter char → open (bonding is detected from the advert, never here)
    patch_connect(monkeypatch, FakeClient(0))
    assert await dev.async_detect_mode() == "open"


def test_advert_requires_bonding() -> None:
    from custom_components.art_ac_strip.device import advert_requires_bonding

    assert advert_requires_bonding({const.ADV_COMPANY_ID: bytes([1, 0])}) is True
    assert advert_requires_bonding({const.ADV_COMPANY_ID: bytes([0, 5])}) is False
    assert advert_requires_bonding({}) is False


@pytest.mark.parametrize(("settings", "hmac"), [(0x04, True), (0x06, True), (0x00, False), (0x01, False)])
def test_advert_says_hmac(settings: int, hmac: bool) -> None:
    from custom_components.art_ac_strip.device import advert_says_hmac

    assert advert_says_hmac({const.ADV_COMPANY_ID: bytes([settings, 0])}) is hmac
    assert advert_says_hmac({}) is False


async def test_setup_probe_and_info_read_share_one_link(dev, monkeypatch) -> None:
    """A reconnect right after a disconnect can stall in BlueZ: setup steps reuse the probe's link. With the
    outlet count still unknown, they subscribe to nothing."""
    dev.port_count = None
    client = FakeClient(0)
    client.start_notify = AsyncMock()  # type: ignore[method-assign]
    connects = 0

    async def _connect(_cls, _ble, _name, **_kw):
        nonlocal connects
        connects += 1
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)
    assert await dev.async_detect_mode() == "open"
    assert not client.disconnected
    assert (await dev.async_read_info()).port_count == 6
    assert (connects, client.disconnected) == (1, True)
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize(("bonded", "forgets"), [(False, True), (True, False)])
async def test_missing_characteristic_forgets_an_unbonded_record(dev, monkeypatch, bonded, forgets) -> None:
    """A reflash leaves BlueZ serving the old table to an unbonded peer: drop its record and rediscover."""
    client = FakeClient(0)

    async def missing(*_a, **_k) -> None:
        raise BleakCharacteristicNotFoundError(const.CHR_PORTS)

    client.write_gatt_char = missing  # type: ignore[method-assign]
    patch_connect(monkeypatch, client)
    monkeypatch.setattr(device, "is_bonded", AsyncMock(return_value=bonded))
    forget = AsyncMock()
    monkeypatch.setattr(device, "remove_bond", forget)
    with pytest.raises(HomeAssistantError):
        await dev.set_port(0, True)
    assert forget.await_count == (device.MAX_ATTEMPTS if forgets else 0)


async def test_load_status_sets_mask(dev, monkeypatch) -> None:
    # async_load_status READS the current mask, then subscribes for later changes.
    patch_connect(monkeypatch, FakeClient(0b0101))
    await dev.async_load_status()
    assert dev.mask == 0b0101


async def test_load_status_subscribes_once_per_connection(dev, monkeypatch) -> None:
    """Re-loading on a held connection re-reads but must not re-subscribe (keeps the change path cheap)."""
    client = FakeClient(0b0011)
    subscribes = 0
    real = client.start_notify

    async def counting(uuid, cb):
        nonlocal subscribes
        if uuid == const.CHR_PORTS:
            subscribes += 1
        await real(uuid, cb)

    client.start_notify = counting  # type: ignore[method-assign]
    patch_connect(monkeypatch, client)
    await dev.async_load_status()
    await dev.async_load_status()
    assert subscribes == 1
    assert dev.mask == 0b0011


async def test_held_link_follows_changes_even_when_adverts_carry_status(dev, monkeypatch) -> None:
    """BlueZ drops a connected peer's adverts, so the held command link carries other clients' changes."""
    client = FakeClient(0)
    pushes: list = []
    real = client.start_notify

    async def capturing(uuid, cb):
        if uuid == const.CHR_PORTS:
            pushes.append(cb)
        await real(uuid, cb)

    client.start_notify = capturing  # type: ignore[method-assign]
    patch_connect(monkeypatch, client)
    dev.update_advertisement(FakeBLEDevice(), adv(0))
    assert dev.advert_has_status
    await dev.set_port(1, True)
    pushes[0](None, bytearray([0b100, 0]))  # another client switches outlet 2
    assert dev.mask == 0b100
    await dev.async_shutdown()


async def test_failed_write_drops_the_connection(dev, monkeypatch) -> None:
    client = FakeClient(0)

    async def boom(_uuid, _payload, response):
        raise BleakError("write failed")

    client.write_gatt_char = boom  # type: ignore[method-assign]

    async def _connect(_cls, _ble, _name, **_kw):
        client.is_connected = True  # re-established each retry attempt
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)
    with pytest.raises(HomeAssistantError):  # exhausts retries, then raises
        await dev.set_port(0, False)
    assert client.disconnected  # dead link is dropped, not held


def _patch_hanging_read(monkeypatch, client: FakeClient) -> None:
    """The initial read never returns → the load stalls until the op timeout fires."""

    async def hangs(_uuid):
        await asyncio.Event().wait()

    client.read_gatt_char = hangs  # type: ignore[method-assign]

    async def _connect(_cls, _ble, _name, **_kw):
        client.is_connected = True  # re-established on each retry
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)


async def test_stalled_read_clears_the_connection(dev, monkeypatch) -> None:
    """If the initial read never returns, the load must drop the link (not hang forever)."""
    monkeypatch.setattr(device, "READ_TIMEOUT", 0.01)
    client = FakeClient(0)
    _patch_hanging_read(monkeypatch, client)
    with pytest.raises(BleakError):  # exhausts retries, then raises "timed out"
        await dev.async_load_policy()
    assert client.disconnected


async def test_external_cancel_mid_load_clears_the_connection(dev, monkeypatch) -> None:
    """An outer cancellation while the load is reading must still clear the link."""
    client = FakeClient(0)
    _patch_hanging_read(monkeypatch, client)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.02):
            await dev.async_load_policy()
    assert client.disconnected


async def test_bond_times_out_instead_of_hanging(dev, monkeypatch) -> None:
    """A stalled pair during setup must time out and drop the link, not hang the config flow."""
    monkeypatch.setattr(device, "BOND_TIMEOUT", 0.01)
    monkeypatch.setattr(device.sys, "platform", "darwin")  # skip the BlueZ agent path
    client = FakeClient(0)

    async def hang_pair() -> bool:
        await asyncio.sleep(10)
        return True

    client.pair = hang_pair  # type: ignore[method-assign]

    async def _connect(_cls, _ble, _name, **_kw):
        client.is_connected = True
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)
    with pytest.raises(TimeoutError):
        await dev.async_bond()
    assert client.disconnected


JOINING = bytes([1, 1, 0, 0, 0, 0, 0])
CONNECTED = bytes([1, 2, 0, 192, 168, 1, 208])
REFUSED = bytes([0, 0, 1, 0, 0, 0, 0])  # back to no network, auth_failed


class WifiClient(FakeClient):
    """A Wi-Fi build: CHR_WIFI reads replay `readings`, the last one repeating."""

    def __init__(self, readings: list[bytes], counter: int | None = None) -> None:
        super().__init__(0, counter=counter)
        self._readings = readings

    async def read_gatt_char(self, uuid: str) -> bytes:
        if uuid == const.CHR_WIFI:
            return self._readings.pop(0) if len(self._readings) > 1 else self._readings[0]
        return await super().read_gatt_char(uuid)


@pytest.fixture
def setup_dev() -> StripDevice:
    return StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")  # at setup: outlet count not read yet


async def test_read_wifi(setup_dev: StripDevice, monkeypatch) -> None:
    patch_connect(monkeypatch, WifiClient([CONNECTED]))
    assert await setup_dev.async_read_wifi() == device.WifiLink("station", "connected", None, "192.168.1.208")


async def test_join_wifi_waits_for_the_lease(setup_dev: StripDevice, monkeypatch) -> None:
    client = WifiClient([JOINING, JOINING, CONNECTED])
    patch_connect(monkeypatch, client)
    monkeypatch.setattr(device, "WIFI_JOIN_POLL", 0)
    link = await setup_dev.async_join_wifi("home", "hunter22")
    assert link.state == const.WIFI_CONNECTED and link.ip == "192.168.1.208"
    assert client.written == [(const.CHR_WIFI, bytes([4]) + b"home" + b"hunter22")]


async def test_join_wifi_returns_the_failure(setup_dev: StripDevice, monkeypatch) -> None:
    patch_connect(monkeypatch, WifiClient([JOINING, REFUSED]))
    monkeypatch.setattr(device, "WIFI_JOIN_POLL", 0)
    link = await setup_dev.async_join_wifi("home", "wrongpass")
    assert link.state == "idle" and link.error == "auth_failed"


async def test_join_wifi_gives_up_still_joining(setup_dev: StripDevice, monkeypatch) -> None:
    patch_connect(monkeypatch, WifiClient([JOINING]))
    monkeypatch.setattr(device, "WIFI_JOIN_TIMEOUT", 0)
    assert (await setup_dev.async_join_wifi("home", "hunter22")).state == const.WIFI_JOINING


async def test_join_wifi_rejects_bad_lengths_before_sending(setup_dev: StripDevice, monkeypatch) -> None:
    client = WifiClient([CONNECTED])
    patch_connect(monkeypatch, client)
    with pytest.raises(ValueError):
        await setup_dev.async_join_wifi("home", "short")
    assert client.written == []


async def test_join_wifi_is_signed_once_a_key_is_set(setup_dev: StripDevice, monkeypatch) -> None:
    secret = bytes(range(32))
    client = WifiClient([CONNECTED], counter=41)
    patch_connect(monkeypatch, client)
    await setup_dev.async_read_wifi()  # a link held from before the key (the enroll step)
    await setup_dev.async_set_secret(secret)
    await setup_dev.async_join_wifi("home", "hunter22")
    join = bytes([4]) + b"home" + b"hunter22"
    assert (const.CHR_WIFI, device.sign_command(secret, 42, join)) in client.written
