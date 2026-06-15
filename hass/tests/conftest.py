"""Shared fixtures: enable the custom integration for all tests."""

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


# HA's own bluetooth/usb components leave background timers running; not our code.
@pytest.fixture
def expected_lingering_timers() -> bool:
    return True


@pytest.fixture
def mock_ble(enable_bluetooth):
    """Mocked BLE (device handle, advert, connection) for the whole test."""
    from tests.helpers import FakeClient, patch_ble

    client = FakeClient()
    with patch_ble(client):
        yield client
