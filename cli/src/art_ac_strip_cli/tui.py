"""Tiny interactive terminal UI: arrow-key control over the outlets, live.

`render` and `decode_key` are pure and tested. `run` drives a raw terminal +
bleak and is IO — excluded from the coverage gate. Unix terminals only.
"""

from __future__ import annotations

import asyncio
import os
import sys
import termios
import tty
from enum import Enum, auto

from . import protocol as proto
from .protocol import PortPowerOnPolicy
from .strip import Strip


class Action(Enum):
    NONE = auto()
    LEFT = auto()
    RIGHT = auto()
    ON = auto()
    OFF = auto()
    TOGGLE = auto()
    ALL_ON = auto()
    ALL_OFF = auto()
    CYCLE_POLICY = auto()  # cycle the selected port's power-on policy
    CYCLE_SYSTEM = auto()  # cycle the system policy
    SWITCH = auto()  # leave for another strip
    QUIT = auto()


_KEYS = {
    b"\x1b[D": Action.LEFT,
    b"h": Action.LEFT,
    b"\x1b[C": Action.RIGHT,
    b"l": Action.RIGHT,
    b"\x1b[A": Action.ON,
    b"k": Action.ON,
    b"\x1b[B": Action.OFF,
    b"j": Action.OFF,
    b" ": Action.TOGGLE,
    b"\r": Action.TOGGLE,
    b"\n": Action.TOGGLE,
    b"a": Action.ALL_ON,
    b"o": Action.ALL_OFF,
    b"p": Action.CYCLE_POLICY,
    b"s": Action.CYCLE_SYSTEM,
    b"c": Action.SWITCH,
    b"q": Action.QUIT,
    b"\x1b": Action.QUIT,
    b"\x03": Action.QUIT,
}


# A port cycles through all four policies; the system policy can't itself be INHERIT.
_PORT_POLICY_CYCLE = (PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST, PortPowerOnPolicy.INHERIT)
_SYSTEM_POLICY_CYCLE = (PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST)


def decode_key(data: bytes) -> Action:
    return _KEYS.get(data, Action.NONE)


def _next_in(cycle: tuple[PortPowerOnPolicy, ...], current: PortPowerOnPolicy) -> PortPowerOnPolicy:
    return cycle[(cycle.index(current) + 1) % len(cycle)]


def next_port_policy(current: PortPowerOnPolicy) -> PortPowerOnPolicy:
    return _next_in(_PORT_POLICY_CYCLE, current)


def next_system_policy(current: PortPowerOnPolicy) -> PortPowerOnPolicy:
    return _next_in(_SYSTEM_POLICY_CYCLE, current)


def _port_policy_label(policy: PortPowerOnPolicy, system: PortPowerOnPolicy) -> str:
    if policy is PortPowerOnPolicy.INHERIT:
        return f"inherit → {system.name.lower()}"  # follows the system policy
    return policy.name.lower()


def render(serial: str, mask: int, policy: proto.PowerOnPolicy, selected: int, port_count: int) -> str:
    states = proto.port_states(mask, port_count)
    cells = []
    for i in range(port_count):
        cell = f"[{i}:{'ON ' if states[i] else 'off'}]"
        cells.append(f">{cell}<" if i == selected else f" {cell} ")
    return "\n".join(
        [
            f"{serial or 'art-ac-strip'}   {sum(states)}/{port_count} on",
            "".join(cells),
            f"port {selected} power-on: {_port_policy_label(policy.per_port[selected], policy.system)}"
            f"   (system policy: {policy.system.name.lower()})",
            "←/→ select  ↑/↓ on/off  space toggle  a/o all  p port-policy  s system-policy  c strip  q quit",
        ]
    )


async def run(strip: Strip) -> bool:  # pragma: no cover
    """Until quit or a dropped link; True when the user asked for another strip."""
    if not sys.stdin.isatty():
        raise RuntimeError("interactive mode needs a terminal")

    serial = ""
    try:
        serial = await strip.read_serial()
    except Exception:  # noqa: BLE001 — DIS optional
        serial = ""
    policy = await strip.read_policy()
    state = {"mask": await strip.read_status(), "selected": 0}

    loop = asyncio.get_running_loop()
    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    quit_evt = asyncio.Event()
    switch = False
    failure: list[BaseException] = []  # a write that fails ends the session, surfaced once

    def draw() -> None:
        sys.stdout.write(
            "\x1b[H\x1b[J" + render(serial, state["mask"], policy, state["selected"], strip.port_count) + "\n"
        )
        sys.stdout.flush()

    def on_status(mask: int) -> None:
        state["mask"] = mask
        draw()

    def on_policy(new: proto.PowerOnPolicy) -> None:
        policy.per_port[:] = new.per_port  # update in place so draw()/apply() keep the same object
        policy.system = new.system
        draw()

    async def apply(action: Action) -> None:
        sel = state["selected"]
        try:
            if action is Action.ON:
                await strip.set_port(sel, True)
            elif action is Action.OFF:
                await strip.set_port(sel, False)
            elif action is Action.TOGGLE:
                await strip.toggle(sel)
            elif action is Action.ALL_ON:
                await strip.all_on()
            elif action is Action.ALL_OFF:
                await strip.all_off()
            elif action is Action.CYCLE_POLICY:  # power-on policy only — doesn't switch the outlet
                policy.per_port[sel] = next_port_policy(policy.per_port[sel])
                await strip.write_policy(policy)
            elif action is Action.CYCLE_SYSTEM:
                policy.system = next_system_policy(policy.system)
                await strip.write_policy(policy)
            state["mask"] = await strip.read_status()  # notify also refreshes; this covers no-ops
            draw()
        except Exception as e:  # noqa: BLE001 — end the UI, cli prints the reason
            failure.append(e)
            quit_evt.set()

    def on_key() -> None:
        nonlocal switch
        action = decode_key(os.read(fd, 8))
        if action in (Action.QUIT, Action.SWITCH):
            switch = action is Action.SWITCH
            quit_evt.set()
        elif action is Action.LEFT:
            state["selected"] = (state["selected"] - 1) % strip.port_count
            draw()
        elif action is Action.RIGHT:
            state["selected"] = (state["selected"] + 1) % strip.port_count
            draw()
        elif action is not Action.NONE:
            asyncio.create_task(apply(action))

    await strip.subscribe_status(on_status)
    await strip.subscribe_policy(on_policy)  # reflect power-on-policy changes made from another client
    tty.setcbreak(fd)
    sys.stdout.write("\x1b[?25l")  # hide cursor
    loop.add_reader(fd, on_key)
    waiters = [asyncio.ensure_future(quit_evt.wait()), asyncio.ensure_future(strip.disconnected.wait())]
    try:
        draw()
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)  # quit key or link drop
    finally:
        for w in waiters:
            w.cancel()
        loop.remove_reader(fd)
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
        sys.stdout.write("\x1b[?25h\n")  # show cursor
        sys.stdout.flush()
    if failure:
        raise failure[0]
    if strip.disconnected.is_set() and not quit_evt.is_set():
        raise ConnectionError(f"connection lost: {strip.link_error}" if strip.link_error else "connection lost")
    return switch
