"""Unit tests for the BlueZ D-Bus bond helpers, with dbus_fast mocked."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.art_ac_strip import pairing_agent
from custom_components.art_ac_strip.pairing_agent import (
    _JustWorksAgent,
    is_bonded,
    just_works_agent,
    remove_bond,
)

ADDR = "40:4C:CA:F4:E5:A2"
DEV_PATH = "/org/bluez/hci0/dev_40_4C_CA_F4_E5_A2"


def _v(value: object) -> SimpleNamespace:
    return SimpleNamespace(value=value)   # stand-in for a dbus_fast Variant


def _fake_bus(managed: dict):
    """A MessageBus factory whose proxies expose one shared interface mock for every call."""
    iface = MagicMock()
    iface.call_get_managed_objects = AsyncMock(return_value=managed)
    for m in ("register_agent", "request_default_agent", "unregister_agent", "disconnect"):
        setattr(iface, f"call_{m}", AsyncMock())
    iface.call_remove_device = AsyncMock()
    proxy = MagicMock()
    proxy.get_interface = MagicMock(return_value=iface)
    bus = MagicMock()
    bus.connect = AsyncMock(return_value=bus)
    bus.introspect = AsyncMock(return_value=MagicMock())
    bus.get_proxy_object = MagicMock(return_value=proxy)
    bus.export = MagicMock()
    bus.disconnect = MagicMock()
    return MagicMock(return_value=bus), bus, iface


def _device(props: dict) -> dict:
    return {DEV_PATH: {pairing_agent._DEVICE_IFACE: props}}


@pytest.fixture(autouse=True)
def _force_linux(monkeypatch):
    monkeypatch.setattr(pairing_agent.sys, "platform", "linux")


async def test_is_bonded_true_when_device_bonded(monkeypatch) -> None:
    factory, *_ = _fake_bus(_device({"Address": _v(ADDR), "Bonded": _v(True)}))
    monkeypatch.setattr(pairing_agent, "MessageBus", factory)
    assert await is_bonded(ADDR.lower()) is True   # match is case-insensitive


async def test_is_bonded_false_when_paired_false(monkeypatch) -> None:
    factory, *_ = _fake_bus(_device({"Address": _v(ADDR), "Paired": _v(False)}))
    monkeypatch.setattr(pairing_agent, "MessageBus", factory)
    assert await is_bonded(ADDR) is False


async def test_is_bonded_false_when_device_absent(monkeypatch) -> None:
    factory, *_ = _fake_bus({})
    monkeypatch.setattr(pairing_agent, "MessageBus", factory)
    assert await is_bonded(ADDR) is False


async def test_is_bonded_off_linux_skips_dbus(monkeypatch) -> None:
    monkeypatch.setattr(pairing_agent.sys, "platform", "darwin")
    monkeypatch.setattr(
        pairing_agent, "MessageBus", MagicMock(side_effect=AssertionError("touched D-Bus"))
    )
    assert await is_bonded(ADDR) is False


async def test_remove_bond_disconnects_then_removes(monkeypatch) -> None:
    factory, _bus, iface = _fake_bus(_device({"Address": _v(ADDR)}))
    monkeypatch.setattr(pairing_agent, "MessageBus", factory)
    await remove_bond(ADDR.lower())
    iface.call_disconnect.assert_awaited_once()                  # drop the live link first
    iface.call_remove_device.assert_awaited_once_with(DEV_PATH)   # then forget the bond


async def test_remove_bond_off_linux_noop(monkeypatch) -> None:
    monkeypatch.setattr(pairing_agent.sys, "platform", "win32")
    monkeypatch.setattr(
        pairing_agent, "MessageBus", MagicMock(side_effect=AssertionError("touched D-Bus"))
    )
    await remove_bond(ADDR)   # must not raise, must not touch D-Bus


async def test_just_works_agent_registers_and_unregisters(monkeypatch) -> None:
    factory, bus, iface = _fake_bus({})
    monkeypatch.setattr(pairing_agent, "MessageBus", factory)
    async with just_works_agent():
        iface.call_register_agent.assert_awaited_once()
    iface.call_unregister_agent.assert_awaited_once()
    bus.disconnect.assert_called_once()


def test_just_works_agent_accepts_everything() -> None:
    # NoInputNoOutput agent: every callback auto-accepts (never prompts). Just exercise them.
    agent = _JustWorksAgent()
    for call in (
        agent.Release,
        lambda: agent.RequestAuthorization("/dev"),
        lambda: agent.AuthorizeService("/dev", "uuid"),
        lambda: agent.RequestConfirmation("/dev", 0),
        lambda: agent.RequestPinCode("/dev"),
        lambda: agent.RequestPasskey("/dev"),
        lambda: agent.DisplayPinCode("/dev", "0000"),
        lambda: agent.DisplayPasskey("/dev", 0, 0),
        agent.Cancel,
    ):
        call()   # must not raise
