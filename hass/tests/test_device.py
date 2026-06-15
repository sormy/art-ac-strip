"""Unit tests for the device layer: advertisement decode + write payloads."""

import pytest

from custom_components.art_ac_strip import const, device
from custom_components.art_ac_strip.device import StripDevice


class FakeBLEDevice:
    def __init__(self, address: str = "AA:BB:CC:DD:EE:FF") -> None:
        self.address = address


class FakeClient:
    """Records writes and replays a canned status read."""

    def __init__(self, status: int, defaults: bytes = bytes(7)) -> None:
        self._status = status
        self._defaults = bytes(defaults)
        self.written: list[tuple[str, bytes]] = []
        self.disconnected = False

    async def pair(self) -> bool:
        return True

    async def write_gatt_char(self, uuid: str, payload: bytes, response: bool) -> None:
        self.written.append((uuid, bytes(payload)))
        if uuid == const.CHR_DEFAULTS:
            self._defaults = bytes(payload)

    async def read_gatt_char(self, uuid: str) -> bytes:
        if uuid == const.CHR_DEFAULTS:
            return self._defaults
        return bytes([self._status])

    async def disconnect(self) -> None:
        self.disconnected = True


@pytest.fixture
def dev() -> StripDevice:
    return StripDevice(FakeBLEDevice(), "art-ac-strip-abc123")


def adv(mask: int | None) -> dict[int, bytes]:
    return {} if mask is None else {const.ADV_COMPANY_ID: bytes([mask])}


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
    assert dev.mask == const.PORTS_MASK_ALL


def test_advertisement_without_company_id_keeps_mask(dev: StripDevice) -> None:
    dev.update_advertisement(FakeBLEDevice(), adv(0b1))
    dev.update_advertisement(FakeBLEDevice(), adv(None))
    assert dev.mask == 0b1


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


async def test_set_port_on_writes_payload_and_reads_back(dev, fake_connect) -> None:
    fake_connect(0b000100)
    await dev.set_port(2, True)
    client = fake_connect.holder["client"]
    assert client.written == [(const.CHR_PORTS, bytes([const.OP_SET_PORT, 2, 1]))]
    assert client.disconnected
    assert dev.mask == 0b000100


async def test_set_port_off_payload(dev, fake_connect) -> None:
    fake_connect(0)
    await dev.set_port(5, False)
    assert fake_connect.holder["client"].written[0][1] == bytes([const.OP_SET_PORT, 5, 0])


async def test_toggle_payload(dev, fake_connect) -> None:
    fake_connect(0b1)
    await dev.toggle(0)
    assert fake_connect.holder["client"].written[0][1] == bytes([const.OP_TOGGLE, 0, 0])


async def test_all_on_payload(dev, fake_connect) -> None:
    fake_connect(const.PORTS_MASK_ALL)
    await dev.all_on()
    assert fake_connect.holder["client"].written[0][1] == bytes([const.OP_ALL_ON, 0, 0])
    assert dev.mask == const.PORTS_MASK_ALL


async def test_all_off_payload(dev, fake_connect) -> None:
    fake_connect(0)
    await dev.all_off()
    assert fake_connect.holder["client"].written[0][1] == bytes([const.OP_ALL_OFF, 0, 0])
    assert dev.mask == 0


def test_default_port_count(dev: StripDevice) -> None:
    assert dev.port_count == const.PORTS_COUNT
    assert dev.defaults is None


def patch_connect(monkeypatch, client: FakeClient) -> None:
    async def _connect(_cls, _ble, _name, **_kw):
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)


async def test_read_defaults_sets_count_and_policies(dev, monkeypatch) -> None:
    # 1 system byte (LAST_STATE) + 8 per-port bytes → 8 ports.
    patch_connect(monkeypatch, FakeClient(0, defaults=bytes([2, 1, 0, 3, 3, 3, 3, 2, 1])))
    await dev.async_read_defaults()
    assert dev.port_count == 8
    assert dev.defaults is not None
    assert dev.defaults.system == 2
    assert dev.defaults.per_port == [1, 0, 3, 3, 3, 3, 2, 1]


async def test_set_port_default_uses_cached_defaults(dev, monkeypatch) -> None:
    client = FakeClient(0, defaults=bytes([1, 0, 0, 0, 0, 0, 0]))
    patch_connect(monkeypatch, client)
    await dev.async_read_defaults()  # cache populated; set must not re-read
    await dev.set_port_default(2, const.PORT_POLICY_OPTIONS["Strip default"])
    assert client.written[-1] == (const.CHR_DEFAULTS, bytes([1, 0, 0, 3, 0, 0, 0]))
    assert dev.defaults is not None
    assert dev.defaults.per_port[2] == 3


async def test_set_system_default_reads_first_when_unknown(dev, monkeypatch) -> None:
    patch_connect(monkeypatch, FakeClient(0, defaults=bytes([0, 0, 0, 0, 0, 0, 0])))
    assert dev.defaults is None
    await dev.set_system_default(const.SYSTEM_POLICY_OPTIONS["Last state"])
    assert dev.defaults is not None
    assert dev.defaults.system == 2


async def test_set_system_default_uses_cached_defaults(dev, monkeypatch) -> None:
    client = FakeClient(0, defaults=bytes([0, 1, 2, 0, 0, 0, 0]))
    patch_connect(monkeypatch, client)
    await dev.async_read_defaults()  # cache populated; set must not re-read
    await dev.set_system_default(const.SYSTEM_POLICY_OPTIONS["On"])
    assert client.written[-1] == (const.CHR_DEFAULTS, bytes([1, 1, 2, 0, 0, 0, 0]))
    assert dev.defaults is not None
    assert dev.defaults.system == 1


async def test_set_port_default_reads_first_when_unknown(dev, monkeypatch) -> None:
    client = FakeClient(0, defaults=bytes([2, 0, 0, 0, 0, 0, 0]))
    patch_connect(monkeypatch, client)
    assert dev.defaults is None
    await dev.set_port_default(0, const.PORT_POLICY_OPTIONS["On"])
    assert dev.defaults is not None
    assert dev.defaults.per_port[0] == 1


async def test_disconnect_runs_even_if_read_fails(dev, monkeypatch) -> None:
    client = FakeClient(0)

    async def boom(_uuid):
        raise RuntimeError("read failed")

    client.read_gatt_char = boom  # type: ignore[method-assign]

    async def _connect(_cls, _ble, _name, **_kw):
        return client

    monkeypatch.setattr(device, "establish_connection", _connect)
    with pytest.raises(RuntimeError):
        await dev.all_off()
    assert client.disconnected
