"""One target per strip across both radios, and the last pick remembered."""

import pytest

from art_ac_strip_cli import ble_client, finder, wifi_client

BOTH = "art-ac-strip-aaaaaa"
BLE_ONLY = "art-ac-strip-bbbbbb"
LAN_ONLY = "art-ac-strip-cccccc"


def ble(strip_id: str, address: str) -> ble_client.Found:
    return ble_client.Found(strip_id, address, None, False, "bonded", True)


def lan(strip_id: str, host: str, name: str | None = None) -> wifi_client.WifiFound:
    return wifi_client.WifiFound(strip_id, host, 6, "open", "v1", name)


def test_merge_joins_radios_by_id() -> None:
    merged = finder.merge(
        [ble(BLE_ONLY, "BB"), ble(BOTH, "AA")],
        [lan(LAN_ONLY, "10.0.0.3:80"), lan(BOTH, "10.0.0.1:80", "Grow lights")],
    )
    assert merged == [
        finder.Target(BOTH, "Grow lights", "AA", "10.0.0.1:80"),
        finder.Target(BLE_ONLY, None, "BB", None),
        finder.Target(LAN_ONLY, None, None, "10.0.0.3:80"),
    ]


def test_merge_of_nothing() -> None:
    assert finder.merge([], []) == []


def test_last_round_trips() -> None:
    assert finder.load_last() is None
    target = finder.Target(BOTH, None, "AA", "10.0.0.1:80")
    finder.save_last(target)
    assert finder.load_last() == target


@pytest.mark.parametrize("text", ["not json", "{}", '{"id": 1, "name": null, "address": null, "host": null}', "[]"])
def test_unreadable_last_is_ignored(tmp_path, capsys, text: str) -> None:
    path = tmp_path / "art-ac-strip" / "last.json"
    path.parent.mkdir()
    path.write_text(text)
    assert finder.load_last() is None
    assert "ignoring unreadable" in capsys.readouterr().err


async def test_discover_survives_lan_failure(monkeypatch, capsys) -> None:
    async def scan(timeout: float):
        return [ble(BOTH, "AA")]

    async def broken(timeout: float):
        raise OSError("no interface")

    monkeypatch.setattr(ble_client, "scan", scan)
    monkeypatch.setattr(wifi_client, "discover", broken)
    assert await finder.discover(1.0) == [finder.Target(BOTH, None, "AA", None)]
    assert "LAN discovery failed: no interface" in capsys.readouterr().err
