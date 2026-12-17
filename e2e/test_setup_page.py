"""The setup network as a phone sees it: raised only in the window, every name resolving to the strip, a
captive-portal probe sent to the setup page, and the page's join taking the strip onto the bench Wi-Fi.

Needs a bench phone (bench.toml `[wifi] phone`, see phone.py); skips without one. Tests run in file
order: the last one joins for real, which closes the window and takes the setup network down.
"""

import os
import time

import pytest

from conftest import WIFI_PSK_ENV, WIFI_SSID_ENV
from harness import PAIRING_HOLD_MS, eventually
from phone import STRIP_IP, Phone
from wifi_client import WifiClient

pytestmark = [pytest.mark.wifi, pytest.mark.slow]

PHONE_SSH_ENV, PHONE_IFACE_ENV = "E2E_PHONE_SSH", "E2E_PHONE_IFACE"
SETTLE_S = 2.0
PAGE_URL = f"http://{STRIP_IP}/"
JOIN_S = 60.0
CAPTIVE_PROBES = [   # what Android, iOS/macOS, and Windows fetch to decide a network is captive
    ("connectivitycheck.gstatic.com", "/generate_204"),
    ("captive.apple.com", "/hotspot-detect.html"),
    ("www.msftconnecttest.com", "/connecttest.txt"),
]


def open_window(wifi: WifiClient) -> None:
    assert wifi.write("POST", "/v1/debug", {"command": f"button {PAIRING_HOLD_MS}"}).status == 200
    time.sleep(PAIRING_HOLD_MS / 1000 + SETTLE_S)
    assert wifi.get("/v1/wifi").json()["setup"] is True


def setup_ssid(wifi: WifiClient) -> str:
    return wifi.get("/v1/info").json()["id"]


@pytest.fixture(scope="module")
def phone():
    ssh, iface = os.environ.get(PHONE_SSH_ENV), os.environ.get(PHONE_IFACE_ENV)
    if not ssh or not iface:
        pytest.skip(f"set {PHONE_SSH_ENV} and {PHONE_IFACE_ENV} (bench.toml [wifi] phone) to play a phone")
    p = Phone(ssh, iface)
    yield p
    p.leave()


@pytest.fixture
def on_setup(phone: Phone, wifi: WifiClient) -> Phone:
    """The phone on the setup network, the window open; stays joined for the following tests."""
    if wifi.get("/v1/wifi").json()["setup"] is False:
        open_window(wifi)
    ssid = setup_ssid(wifi)
    assert phone.join(ssid, ssid), "the phone never saw the setup network"
    return phone


def test_no_setup_network_without_the_window(phone: Phone, wifi: WifiClient):
    assert wifi.get("/v1/wifi").json()["setup"] is False
    ssid = setup_ssid(wifi)
    try:
        assert not phone.join(ssid, ssid)
    finally:
        phone.leave()


def test_every_name_resolves_to_the_strip(on_setup: Phone):
    assert on_setup.dns("captive.apple.com") == [STRIP_IP]
    assert on_setup.dns("example.org") == [STRIP_IP]
    assert on_setup.dns("example.org", "AAAA") == []


@pytest.mark.parametrize("host,path", CAPTIVE_PROBES)
def test_captive_probe_sent_to_the_page(on_setup: Phone, host: str, path: str):
    r = on_setup.http("GET", path, host=host)
    assert (r.status, r.location) == (302, PAGE_URL)


def test_page_served(on_setup: Phone):
    r = on_setup.http("GET", "/")
    assert r.status == 200
    assert '<form id="join">' in r.body
    assert 'fetch("/v1/wifi"' in r.body


def test_control_refused(on_setup: Phone):
    r = on_setup.http("GET", "/v1/ports")
    assert (r.status, r.json()["error"]) == (403, "setup_network")


def test_page_join_of_an_absent_network_refused(on_setup: Phone):
    r = on_setup.http("PUT", "/v1/wifi", '{"mode":"station","ssid":"e2e-no-such-net","psk":""}')
    assert (r.status, r.json()["error"]) == (404, "ssid_not_found")


async def test_page_join_with_a_wrong_password_reports_it(on_setup: Phone):
    r = on_setup.http("PUT", "/v1/wifi", f'{{"mode":"station","ssid":"{os.environ[WIFI_SSID_ENV]}","psk":"e2e-wrong-psk"}}')
    assert r.status == 202, r

    async def failed() -> dict | None:
        try:
            status = on_setup.http("GET", "/v1/wifi").json()
        except OSError:
            return None   # the strip's radio hops while it tries
        return status if status["state"] != "joining" else None

    status = await eventually(failed, "the trial to fail", JOIN_S)
    assert (status["error"], status["setup"]) == ("auth_failed", True)


async def test_page_join_takes_the_strip_onto_the_network(on_setup: Phone, wifi: WifiClient):
    body = f'{{"mode":"station","ssid":"{os.environ[WIFI_SSID_ENV]}","psk":"{os.environ[WIFI_PSK_ENV]}"}}'
    assert on_setup.http("PUT", "/v1/wifi", body).status == 202

    async def joined() -> dict | None:
        try:
            status = wifi.get("/v1/wifi").json()
        except OSError:
            return None
        return status if status["state"] == "connected" and not status["setup"] else None

    status = await eventually(joined, "the join to land and the setup network to drop", JOIN_S)
    assert (status["window"], status["error"]) == (False, None)
    with pytest.raises(OSError):
        on_setup.http("GET", "/v1/info")
