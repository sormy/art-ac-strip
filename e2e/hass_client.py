"""A live Home Assistant, driven the way its UI does: REST for flows, services, and states; the websocket
for what REST doesn't expose (flows already in progress)."""

from __future__ import annotations

import itertools
import os
import shlex
import subprocess
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path

import aiohttp

import wire as proto
from harness import eventually

URL_ENV = "E2E_HASS_URL"
TOKEN_ENV = "E2E_HASS_TOKEN"
SSH_ENV = "E2E_HASS_SSH"     # set → deploy this checkout's integration there before the tests
INTEGRATION = Path(__file__).resolve().parent.parent / "hass" / "custom_components" / "art_ac_strip"
REMOTE_COMPONENTS = "/config/custom_components"
DOMAIN = "art_ac_strip"
RESTART_TIMEOUT_S = 300
POLL_S = 2.0


def token() -> str | None:
    return os.environ.get(TOKEN_ENV) or None


def deploy(ssh_host: str) -> None:
    """Replace the integration on the HA host with this checkout's, then restart HA core."""
    tar = subprocess.run(["tar", "czf", "-", "--exclude", "__pycache__", "-C", str(INTEGRATION.parent), DOMAIN],
                         check=True, capture_output=True).stdout
    target = shlex.quote(f"{REMOTE_COMPONENTS}/{DOMAIN}")
    remote = f"rm -rf {target} && tar xzf - -C {REMOTE_COMPONENTS} && ha core restart"
    subprocess.run(["ssh", "-o", "BatchMode=yes", ssh_host, remote], input=tar, check=True, capture_output=True)


REFRESH_ROUNDS = 4
REFRESH_TIMEOUT_S = 300
HEAR_TIMEOUT_S = 30   # an advert re-creates a dropped BlueZ record


def refresh_ble_table(ssh_host: str, name: str, vendor_chars: int) -> None:
    """Make the HA host's BlueZ hold the strip's current GATT table: drop its record (bond and cache), connect,
    count the vendor characteristics, repeat until they match. BlueZ serves a peer it isn't bonded to the table
    it cached before a reflash, and the first connect after a drop can still see it."""
    script = f"""
heard() {{ for _ in $(seq {HEAR_TIMEOUT_S}); do
  mac=$(bluetoothctl devices | awk -v name={shlex.quote(name)} '$3 == name {{print $2}}' | head -1)
  [ -n "$mac" ] && return 0; sleep 1; done; return 1; }}
heard || {{ echo "BlueZ hasn't heard {name}"; exit 3; }}
for round in $(seq {REFRESH_ROUNDS}); do
  bluetoothctl remove $mac >/dev/null 2>&1
  heard || {{ echo "BlueZ didn't hear {name} again"; exit 3; }}
  timeout 20 bluetoothctl --timeout 15 connect $mac >/dev/null 2>&1 & sleep 10
  seen=$(bluetoothctl gatt.list-attributes $mac 2>/dev/null | grep {proto.UUID_VENDOR_PREFIX} | grep -vc {proto.SVC})
  bluetoothctl disconnect $mac >/dev/null 2>&1; wait
  [ "$seen" = {vendor_chars} ] && exit 0
  echo "round $round: BlueZ sees $seen vendor characteristics, the strip has {vendor_chars}"
done
exit 1"""
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", ssh_host, script], capture_output=True, text=True,
                       timeout=REFRESH_TIMEOUT_S, check=False)
    assert r.returncode == 0, f"HA host's BlueZ never saw the strip's table: {r.stdout.strip()}"


@dataclass(frozen=True)
class Flow:
    flow_id: str
    source: str
    unique_id: str | None


class Hass:
    def __init__(self, session: aiohttp.ClientSession, url: str, access_token: str) -> None:
        self._s, self.url, self._token = session, url.rstrip("/"), access_token
        self._ids = itertools.count(1)

    async def call(self, method: str, path: str, body: object | None = None) -> object:
        async with self._s.request(method, f"{self.url}{path}", json=body,
                                   headers={"Authorization": f"Bearer {self._token}"}) as r:
            r.raise_for_status()
            return await r.json() if r.content_length != 0 else None

    async def ws(self, command: str, **fields: object) -> object:
        async with self._s.ws_connect(f"{self.url}/api/websocket") as ws:
            await ws.receive_json()                                   # auth_required
            await ws.send_json({"type": "auth", "access_token": self._token})
            assert (await ws.receive_json())["type"] == "auth_ok"
            msg_id = next(self._ids)
            await ws.send_json({"id": msg_id, "type": command, **fields})
            reply = await ws.receive_json()
            assert reply["success"], reply
            return reply["result"]

    async def _running(self) -> bool:
        try:
            await self.call("GET", "/api/")
            return (await self.call("GET", "/api/config"))["state"] == "RUNNING"
        except (aiohttp.ClientError, TimeoutError, ValueError):   # ValueError: a half-up HA's empty body
            return False

    async def wait_up(self) -> None:
        await eventually(self._running, "Home Assistant up", RESTART_TIMEOUT_S, POLL_S)

    async def flows(self) -> list[Flow]:
        progress = await self.ws("config_entries/flow/progress")
        return [Flow(f["flow_id"], f["context"].get("source", ""), f["context"].get("unique_id"))
                for f in progress if f["handler"] == DOMAIN]

    async def entries(self) -> list[dict]:
        return await self.call("GET", f"/api/config/config_entries/entry?domain={DOMAIN}")

    async def step(self, flow_id: str, user_input: dict) -> dict:
        return await self.call("POST", f"/api/config/config_entries/flow/{flow_id}", user_input)

    async def abort_flow(self, flow_id: str) -> None:
        """Gone already is the goal too: HA ends a flow on its own, e.g. a manual setup that heard no strip."""
        try:
            await self.call("DELETE", f"/api/config/config_entries/flow/{flow_id}")
        except aiohttp.ClientResponseError as e:
            if e.status != HTTPStatus.NOT_FOUND:
                raise

    async def remove_entry(self, entry_id: str) -> None:
        await self.call("DELETE", f"/api/config/config_entries/entry/{entry_id}")

    async def state(self, entity_id: str) -> dict:
        return await self.call("GET", f"/api/states/{entity_id}")

    async def states(self) -> list[dict]:
        return await self.call("GET", "/api/states")

    async def service(self, domain: str, service: str, **data: object) -> None:
        await self.call("POST", f"/api/services/{domain}/{service}", data)
