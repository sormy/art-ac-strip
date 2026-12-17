"""The full-screen app, driven headless through Textual's Pilot against fake strips."""

import asyncio
import contextlib

import pytest
from textual.widgets import DataTable, ListView, Static

from art_ac_strip_cli import protocol as proto, tui
from art_ac_strip_cli.finder import Target
from art_ac_strip_cli.protocol import PortPowerOnPolicy

OFF, ON, LAST, INHERIT = PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST, PortPowerOnPolicy.INHERIT
PORTS = 6
LAN = Target("art-ac-strip-aaaaaa", "Grow lights", "AA", "10.0.0.1:80")
BLE = Target("art-ac-strip-bbbbbb", None, "BB", None)


class FakeStrip:
    def __init__(self, mask: int = 0b000101) -> None:
        self.port_count = PORTS
        self.mask = mask
        self.policy = proto.PowerOnPolicy([OFF, INHERIT, LAST, OFF, OFF, OFF], ON)
        self.disconnected = asyncio.Event()
        self.link_error: Exception | None = None
        self.calls: list[tuple[str, object]] = []
        self.on_status = lambda mask: None
        self.on_policy = lambda policy: None
        self.refuse: Exception | None = None
        self.link = proto.WifiLink("station", "connected", None, "10.0.0.1")
        self.joined_link = proto.WifiLink("station", "connected", None, "10.0.0.2")
        self.join_error: Exception | None = None
        self.has_wifi = True

    async def ensure_controllable(self) -> None:
        if self.refuse:
            raise self.refuse

    async def read_status(self) -> int:
        return self.mask

    async def read_policy(self) -> proto.PowerOnPolicy:
        return proto.PowerOnPolicy(list(self.policy.per_port), self.policy.system)

    async def subscribe_status(self, callback) -> None:
        self.on_status = callback

    async def subscribe_policy(self, callback) -> None:
        self.on_policy = callback

    async def toggle(self, port: int) -> None:
        self.calls.append(("toggle", port))
        self.mask ^= 1 << port

    async def all_on(self) -> None:
        self.calls.append(("all_on", None))
        self.mask = (1 << PORTS) - 1

    async def all_off(self) -> None:
        self.calls.append(("all_off", None))
        self.mask = 0

    async def write_policy(self, policy: proto.PowerOnPolicy) -> None:
        self.calls.append(("write_policy", policy))
        self.policy = policy

    async def read_wifi(self) -> proto.WifiLink:
        if not self.has_wifi:
            raise proto.WifiSetupUnsupported
        return self.link

    async def join_wifi(self, ssid: str, psk: str) -> None:
        self.calls.append(("join_wifi", (ssid, psk)))
        if self.join_error:
            raise self.join_error
        self.link = self.joined_link


class Bench:
    """The app's outside world: strips by id, what a scan finds, what was remembered."""

    def __init__(self, found: list[Target]) -> None:
        self.strips = {LAN.id: FakeStrip(), BLE.id: FakeStrip(mask=0)}
        self.found = found
        self.opened: list[str] = []
        self.remembered: list[Target] = []
        self.unreachable: set[str] = set()

    @contextlib.asynccontextmanager
    async def connect(self, target: Target):
        self.opened.append(target.id)
        if target.id in self.unreachable:
            raise ConnectionError("no route")
        yield self.strips[target.id]

    async def discover(self) -> list[Target]:
        return self.found

    def app(self, initial: Target | None) -> tui.StripApp:
        return tui.StripApp(initial, self.connect, self.discover, self.remembered.append)


async def join_done(pilot) -> None:
    """The Wi-Fi join run to its end (the session worker runs for as long as the strip is live)."""
    await pilot.pause()  # the form's dismissal starts the join
    joins = [w for w in pilot.app.workers if w.group == tui.WIFI]
    if joins:  # an empty list means every worker to Textual
        await pilot.app.workers.wait_for_complete(joins)


def rows(app: tui.StripApp) -> list[list[str]]:
    table = app.query_one("#outlets", DataTable)
    return [[str(cell) for cell in table.get_row_at(i)] for i in range(table.row_count)]


def text(app: tui.StripApp, widget_id: str) -> str:
    return str(app.query_one(widget_id, Static).render())


async def test_opens_the_initial_strip_live_over_wifi() -> None:
    bench = Bench([LAN, BLE])
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        assert bench.opened == [LAN.id]
        assert rows(app) == [
            ["0", tui.ON_MARK, "off"],
            ["1", tui.OFF_MARK, "inherit → on"],
            ["2", tui.ON_MARK, "last"],
            ["3", tui.OFF_MARK, "off"],
            ["4", tui.OFF_MARK, "off"],
            ["5", tui.OFF_MARK, "off"],
        ]
        assert text(app, "#system") == "2/6 on   system power-on: on"
        assert text(app, "#status") == "live over wifi 10.0.0.1:80"
        assert len(app.query_one("#strips", ListView)) == 2


async def test_keys_switch_outlets_and_policies() -> None:
    bench = Bench([LAN])
    app = bench.app(LAN)
    strip = bench.strips[LAN.id]
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("down", "space")
        assert strip.calls == [("toggle", 1)]
        assert rows(app)[1][1] == tui.ON_MARK
        await pilot.press("p", "s", "o")
        assert [c[0] for c in strip.calls[1:]] == ["write_policy", "write_policy", "all_off"]
        assert strip.policy.per_port[1] is OFF  # inherit wraps to off
        assert strip.policy.system is LAST
        assert rows(app)[1] == ["1", tui.OFF_MARK, "off"]
        await pilot.press("a")
        assert text(app, "#system") == "6/6 on   system power-on: last"


async def test_follows_changes_made_elsewhere() -> None:
    bench = Bench([LAN])
    app = bench.app(LAN)
    strip = bench.strips[LAN.id]
    async with app.run_test() as pilot:
        await pilot.pause()
        strip.on_status(0b100000)
        strip.on_policy(proto.PowerOnPolicy([ON] * PORTS, OFF))
        await pilot.pause()
        assert rows(app)[5] == ["5", tui.ON_MARK, "on"]
        assert text(app, "#system") == "1/6 on   system power-on: off"


async def test_picking_another_strip_moves_the_session_and_remembers_it() -> None:
    bench = Bench([LAN, BLE])
    app = bench.app(None)
    async with app.run_test() as pilot:
        await pilot.pause()
        assert text(app, "#status") == "pick a strip on the left"
        await pilot.press("down", "enter")
        await pilot.pause()
        assert bench.opened == [BLE.id]
        assert bench.remembered == [BLE]
        assert text(app, "#status") == "live over ble"
        assert rows(app)[0][1] == tui.OFF_MARK


async def test_rescan_keeps_a_known_strip_the_scan_missed() -> None:
    bench = Bench([])
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        bench.found = [BLE]
        await pilot.press("r")
        await pilot.pause()
        strips = app.query_one("#strips", ListView)
        assert len(strips) == 2
        assert strips.border_subtitle == "1 found"


@pytest.mark.parametrize(
    ("fail", "status"),
    [("unreachable", "error: no route"), ("refused", "error: control refused"), ("dropped", "connection lost: gone")],
)
async def test_a_failed_session_says_why_and_the_app_stays(fail: str, status: str) -> None:
    bench = Bench([LAN])
    strip = bench.strips[LAN.id]
    if fail == "unreachable":
        bench.unreachable.add(LAN.id)
    elif fail == "refused":
        strip.refuse = PermissionError("control refused")
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        if fail == "dropped":
            strip.link_error = ConnectionError("gone")
            strip.disconnected.set()
            await pilot.pause()
            strip.on_status(0b111111)  # a straggling notify finds no live strip
        assert text(app, "#status") == status
        await pilot.press("space")  # no live strip: a no-op, not a crash
        assert strip.calls == []


async def test_a_refused_write_keeps_the_session() -> None:
    bench = Bench([LAN])
    strip = bench.strips[LAN.id]

    async def refuse(port: int) -> None:
        raise PermissionError("")

    strip.toggle = refuse
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("space")
        assert text(app, "#status") == "error: PermissionError"
        await pilot.press("a")
        assert text(app, "#system") == "6/6 on   system power-on: on"


def test_merge_keeps_what_the_scan_missed() -> None:
    lan_only = Target(LAN.id, None, None, "10.0.0.9:80")
    assert tui.merge_targets([LAN], [lan_only, BLE]) == [Target(LAN.id, "Grow lights", "AA", "10.0.0.9:80"), BLE]
    assert tui.merge_targets([BLE], []) == [BLE]


async def test_shows_how_the_strip_is_on_wifi() -> None:
    bench = Bench([LAN, BLE])
    bench.strips[BLE.id].has_wifi = False
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        assert text(app, "#wifi") == "wifi  station: connected  ip 10.0.0.1"
        app._open(BLE)
        await pilot.pause()
        assert text(app, "#wifi") == "wifi  not in this build"


@pytest.mark.parametrize(
    ("joined", "error", "status"),
    [
        (proto.WifiLink("station", "connected", None, "10.0.0.2"), None, "joined home: 10.0.0.2"),
        (proto.WifiLink("station", "connected", "auth_failed", "10.0.0.1"), None, "couldn't join home (auth_failed)"),
        (None, ConnectionError("left the LAN"), "error: left the LAN"),
    ],
)
async def test_wifi_form_joins_and_says_how_it_went(joined, error, status: str) -> None:
    bench = Bench([LAN])
    strip = bench.strips[LAN.id]
    strip.joined_link = joined or strip.link
    strip.join_error = error
    if joined and joined.error:
        strip.joined_link = proto.WifiLink("station", "idle", "auth_failed", None)
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("w")
        await pilot.press("enter")  # no network name yet: the form stays
        assert isinstance(app.screen, tui.WifiForm)
        await pilot.press(*"home", "tab", *"hunter22", "enter")
        await join_done(pilot)
        await pilot.pause()
        assert strip.calls == [("join_wifi", ("home", "hunter22"))]
        assert text(app, "#status").startswith(status)


async def test_wifi_form_cancels() -> None:
    bench = Bench([LAN])
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("w", *"home", "escape")
        await pilot.pause()
        assert not isinstance(app.screen, tui.WifiForm)
        assert bench.strips[LAN.id].calls == []


async def test_wifi_form_needs_a_live_strip() -> None:
    bench = Bench([LAN])
    app = bench.app(None)
    async with app.run_test() as pilot:
        await pilot.press("w")
        assert not isinstance(app.screen, tui.WifiForm)


async def test_wifi_form_join_button() -> None:
    bench = Bench([LAN])
    app = bench.app(LAN)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("w", *"home")
        await pilot.click("#join")
        await join_done(pilot)
        assert bench.strips[LAN.id].calls == [("join_wifi", ("home", ""))]


@pytest.mark.parametrize(
    ("link", "outcome"),
    [
        (proto.WifiLink("station", "joining", None, None), "still joining home after 45 s"),
        (
            proto.WifiLink("station", "idle", "ssid_not_found", None),
            "couldn't join home (ssid_not_found); the strip kept its old network",
        ),
    ],
)
def test_join_outcome(link: proto.WifiLink, outcome: str) -> None:
    assert tui.join_outcome("home", link) == outcome


def test_labels() -> None:
    assert tui.strip_label(LAN) == "Grow lights\n  wifi + ble"
    assert tui.strip_label(BLE) == "art-ac-strip-bbbbbb\n  ble"
    assert tui.strip_title(LAN) == "Grow lights (art-ac-strip-aaaaaa)"
    assert tui.strip_title(BLE) == "art-ac-strip-bbbbbb"


def test_next_port_policy_cycles_through_all_four() -> None:
    seq = [OFF]
    for _ in range(4):
        seq.append(tui.next_port_policy(seq[-1]))
    assert seq == [OFF, ON, LAST, INHERIT, OFF]


def test_next_system_policy_cycles_and_skips_inherit() -> None:
    seq = [OFF]
    for _ in range(3):
        seq.append(tui.next_system_policy(seq[-1]))
    assert seq == [OFF, ON, LAST, OFF]
