"""Tests for the open+hmac-cmd secret keystore."""
import importlib

import pytest

from art_ac_strip_cli import keystore, protocol as proto


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    return importlib.reload(keystore)   # re-evaluate _PATH against the temp config home


def test_generate_is_right_length_and_random(store) -> None:
    a, b = store.generate(), store.generate()
    assert len(a) == proto.AUTH_SECRET_LEN
    assert a != b


def test_round_trip(store) -> None:
    secret = bytes(range(32))
    store.save("AA:BB:CC", secret)
    assert store.load("AA:BB:CC") == secret


def test_address_is_case_insensitive(store) -> None:
    secret = store.generate()
    store.save("aa:bb:cc", secret)
    assert store.load("AA:BB:CC") == secret


def test_load_unknown_is_none(store) -> None:
    assert store.load("DE:AD:BE:EF") is None


def test_missing_file_is_none(store) -> None:
    assert store.load("AA") is None      # nothing saved yet → no file → None, not a crash
