"""`art-ac-strip ui`: strips on the left, the chosen one's outlets on the right, live over either radio."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Input, Label, ListItem, ListView, Static

from . import protocol as proto
from .finder import Target
from .protocol import PortPowerOnPolicy
from .strip import WIFI_JOIN_TIMEOUT_S, Strip, join_and_wait

Connector = Callable[[Target], AbstractAsyncContextManager[Strip]]
Discover = Callable[[], Awaitable[list[Target]]]
Remember = Callable[[Target], None]

# A port cycles through all four policies; the system policy can't itself be INHERIT.
_PORT_POLICY_CYCLE = (PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST, PortPowerOnPolicy.INHERIT)
_SYSTEM_POLICY_CYCLE = (PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST)
ON_MARK, OFF_MARK = "● ON", "○ off"
SESSION, SCAN, WIFI = "session", "scan", "wifi"  # worker groups: one live strip, one scan, one join at a time


def _next_in(cycle: tuple[PortPowerOnPolicy, ...], current: PortPowerOnPolicy) -> PortPowerOnPolicy:
    return cycle[(cycle.index(current) + 1) % len(cycle)]


def next_port_policy(current: PortPowerOnPolicy) -> PortPowerOnPolicy:
    return _next_in(_PORT_POLICY_CYCLE, current)


def next_system_policy(current: PortPowerOnPolicy) -> PortPowerOnPolicy:
    return _next_in(_SYSTEM_POLICY_CYCLE, current)


def port_policy_label(policy: PortPowerOnPolicy, system: PortPowerOnPolicy) -> str:
    if policy is PortPowerOnPolicy.INHERIT:
        return f"inherit → {system.name.lower()}"  # follows the system policy
    return policy.name.lower()


def strip_title(target: Target) -> str:
    return f"{target.name} ({target.id})" if target.name else target.id


def strip_label(target: Target) -> str:
    ways = " + ".join(way for way, present in (("wifi", target.host), ("ble", target.address)) if present)
    return f"{target.name or target.id}\n  {ways}"


def merge_targets(known: list[Target], found: list[Target]) -> list[Target]:
    """The scan's view, filled in from what was known: a strip or a radio the scan didn't hear (a weak
    advert, a busy link) stays reachable. What the scan heard is fresher, so it wins."""
    by_id = {t.id: t for t in known}
    for t in found:
        old = by_id.get(t.id)
        by_id[t.id] = (
            t if old is None else Target(t.id, t.name or old.name, t.address or old.address, t.host or old.host)
        )
    return sorted(by_id.values(), key=lambda t: t.id)


def error_text(e: BaseException) -> str:
    return f"error: {str(e).strip() or type(e).__name__}"


def wifi_line(link: proto.WifiLink) -> str:
    line = f"wifi  {link.mode}: {link.state}"
    if link.ip:
        line += f"  ip {link.ip}"
    if link.error:
        line += f"  last error: {link.error}"
    return line


def join_outcome(ssid: str, link: proto.WifiLink) -> str:
    if link.state == proto.WIFI_CONNECTED:
        return f"joined {ssid}: {link.ip}"
    if link.state == proto.WIFI_JOINING:
        return f"still joining {ssid} after {WIFI_JOIN_TIMEOUT_S:.0f} s"
    return f"couldn't join {ssid} ({link.error}); the strip kept its old network"


Credentials = tuple[str, str]


class WifiForm(ModalScreen[Credentials | None]):
    """Network name and password; Enter joins, Esc cancels."""

    CSS = """
    WifiForm { align: center middle; }
    #form { width: 50; height: auto; border: round $accent; padding: 1 2; background: $surface; }
    #form Input { margin-bottom: 1; }
    """
    BINDINGS = [Binding("escape", "cancel", "cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(id="form"):
            yield Label("join a Wi-Fi network")
            yield Input(placeholder="network name", id="ssid", max_length=proto.SSID_MAX_LEN)
            yield Input(placeholder="password (empty: open network)", id="psk", password=True)
            yield Button("join", variant="primary", id="join")

    def on_input_submitted(self) -> None:
        self._submit()

    def on_button_pressed(self) -> None:
        self._submit()

    def _submit(self) -> None:
        ssid = self.query_one("#ssid", Input).value
        if ssid:
            self.dismiss((ssid, self.query_one("#psk", Input).value))

    def action_cancel(self) -> None:
        self.dismiss(None)


class StripApp(App[None]):
    TITLE = "art-ac-strip"
    CSS = """
    #strips { width: 30; border: round $primary; }
    #strip { border: round $secondary; padding: 0 1; }
    #outlets { height: auto; }
    #system, #status { margin-top: 1; }
    """
    BINDINGS = [
        Binding("q", "quit", "quit"),
        Binding("r", "rescan", "rescan"),
        Binding("space", "toggle_outlet", "toggle"),
        Binding("a", "all_on", "all on"),
        Binding("o", "all_off", "all off"),
        Binding("p", "port_policy", "port policy"),
        Binding("s", "system_policy", "system policy"),
        Binding("w", "wifi", "wifi"),
    ]

    def __init__(self, initial: Target | None, connect: Connector, discover: Discover, remember: Remember) -> None:
        super().__init__()
        self._initial = initial
        self._targets = [initial] if initial else []
        self._connect, self._discover, self._remember = connect, discover, remember
        self._strip: Strip | None = None
        self._open_id: str | None = None
        self._mask = 0
        self._policy: proto.PowerOnPolicy | None = None

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield ListView(id="strips")
            with Vertical(id="strip"):
                yield DataTable[str](id="outlets", cursor_type="row", zebra_stripes=True)
                yield Static(id="system")
                yield Static(id="wifi")
                yield Static("pick a strip on the left", id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#strips", ListView).border_title = "strips"
        self.query_one("#outlets", DataTable).add_columns("outlet", "state", "power-on")
        if self._initial:
            self._open(self._initial)
            self.query_one("#outlets", DataTable).focus()
        else:
            self.query_one("#strips", ListView).focus()
        self._show_targets()
        self.action_rescan()

    def _show_targets(self) -> None:
        strips = self.query_one("#strips", ListView)
        strips.clear()
        strips.extend(ListItem(Label(strip_label(t))) for t in self._targets)
        ids = [t.id for t in self._targets]
        strips.index = ids.index(self._open_id) if self._open_id in ids else 0

    def action_rescan(self) -> None:
        self.query_one("#strips", ListView).border_subtitle = "scanning…"
        self.run_worker(self._rescan(), group=SCAN, exclusive=True)

    async def _rescan(self) -> None:
        found = await self._discover()
        self._targets = merge_targets(self._targets, found)
        self._show_targets()
        self.query_one("#strips", ListView).border_subtitle = f"{len(found)} found"

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        target = self._targets[event.list_view.index or 0]
        self._remember(target)
        self._open(target)
        self.query_one("#outlets", DataTable).focus()

    def _open(self, target: Target) -> None:
        self._strip = None
        self._open_id = target.id
        self.run_worker(self._session(target), group=SESSION, exclusive=True)

    def _say(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    async def _session(self, target: Target) -> None:
        self.query_one("#strip", Vertical).border_title = strip_title(target)
        self.query_one("#outlets", DataTable).clear()
        self.query_one("#system", Static).update("")
        self.query_one("#wifi", Static).update("")
        self._say(f"connecting to {target.id}…")
        try:
            async with self._connect(target) as strip:
                await strip.ensure_controllable()
                self._policy = await strip.read_policy()
                self._mask = await strip.read_status()
                await strip.subscribe_status(self._on_status)
                await strip.subscribe_policy(self._on_policy)
                self._strip = strip
                self._draw()
                await self._show_wifi(strip)
                self._say(f"live over wifi {target.host}" if target.host else "live over ble")
                await strip.disconnected.wait()
                self._strip = None
                self._say(f"connection lost: {strip.link_error}" if strip.link_error else "connection lost")
        except Exception as e:  # noqa: BLE001 — shown in place; another strip is a click away
            self._strip = None
            self._say(error_text(e))

    def _on_status(self, mask: int) -> None:
        self._mask = mask
        self._draw()

    def _on_policy(self, policy: proto.PowerOnPolicy) -> None:
        self._policy = policy
        self._draw()

    def _draw(self) -> None:
        if self._strip is None or self._policy is None:
            return
        table = self.query_one("#outlets", DataTable)
        row = table.cursor_row
        table.clear()
        states = proto.port_states(self._mask, self._strip.port_count)
        for i, on in enumerate(states):
            policy = port_policy_label(self._policy.per_port[i], self._policy.system)
            table.add_row(str(i), ON_MARK if on else OFF_MARK, policy)
        table.move_cursor(row=row)
        system = self._policy.system.name.lower()
        self.query_one("#system", Static).update(f"{sum(states)}/{len(states)} on   system power-on: {system}")

    async def _write(self, change: Callable[[Strip, int], Awaitable[None]]) -> None:
        strip = self._strip
        if strip is None:
            return
        try:
            await change(strip, self.query_one("#outlets", DataTable).cursor_row)
            self._mask = await strip.read_status()  # notify also refreshes; this covers no-ops
            self._draw()
        except Exception as e:  # noqa: BLE001 — the strip said no; the session goes on
            self._say(error_text(e))

    async def _show_wifi(self, strip: Strip) -> None:
        try:
            line = wifi_line(await strip.read_wifi())
        except proto.WifiSetupUnsupported:
            line = "wifi  not in this build"
        self.query_one("#wifi", Static).update(line)

    def action_wifi(self) -> None:
        strip = self._strip
        if strip is None:
            return

        def join(credentials: Credentials | None) -> None:
            if credentials is not None:
                self.run_worker(self._join(strip, *credentials), group=WIFI, exclusive=True)

        self.push_screen(WifiForm(), join)

    async def _join(self, strip: Strip, ssid: str, psk: str) -> None:
        self._say(f"joining {ssid}…")
        try:
            self._say(join_outcome(ssid, await join_and_wait(strip, ssid, psk)))
            await self._show_wifi(strip)
        except Exception as e:  # noqa: BLE001 — over the LAN, a strip moving networks leaves this one
            self._say(error_text(e))

    async def action_toggle_outlet(self) -> None:
        await self._write(lambda strip, port: strip.toggle(port))

    async def action_all_on(self) -> None:
        await self._write(lambda strip, _: strip.all_on())

    async def action_all_off(self) -> None:
        await self._write(lambda strip, _: strip.all_off())

    async def action_port_policy(self) -> None:
        async def cycle(strip: Strip, port: int) -> None:
            policy = await strip.read_policy()
            policy.per_port[port] = next_port_policy(policy.per_port[port])
            await strip.write_policy(policy)
            self._policy = policy

        await self._write(cycle)

    async def action_system_policy(self) -> None:
        async def cycle(strip: Strip, _: int) -> None:
            policy = await strip.read_policy()
            policy.system = next_system_policy(policy.system)
            await strip.write_policy(policy)
            self._policy = policy

        await self._write(cycle)
