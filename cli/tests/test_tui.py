import pytest

from art_ac_strip_cli import protocol as proto, tui
from art_ac_strip_cli.protocol import PortPowerOnPolicy
from art_ac_strip_cli.tui import Action


@pytest.mark.parametrize(
    "data,action",
    [
        (b"\x1b[D", Action.LEFT),
        (b"h", Action.LEFT),
        (b"\x1b[C", Action.RIGHT),
        (b"l", Action.RIGHT),
        (b"\x1b[A", Action.ON),
        (b"k", Action.ON),
        (b"\x1b[B", Action.OFF),
        (b"j", Action.OFF),
        (b" ", Action.TOGGLE),
        (b"\r", Action.TOGGLE),
        (b"\n", Action.TOGGLE),
        (b"a", Action.ALL_ON),
        (b"o", Action.ALL_OFF),
        (b"p", Action.CYCLE_POLICY),
        (b"s", Action.CYCLE_SYSTEM),
        (b"c", Action.SWITCH),
        (b"q", Action.QUIT),
        (b"\x1b", Action.QUIT),
        (b"\x03", Action.QUIT),
    ],
)
def test_decode_key_known(data: bytes, action: Action) -> None:
    assert tui.decode_key(data) == action


def test_next_port_policy_cycles_through_all_four() -> None:
    seq = [PortPowerOnPolicy.OFF]
    for _ in range(4):
        seq.append(tui.next_port_policy(seq[-1]))
    assert seq == [
        PortPowerOnPolicy.OFF,
        PortPowerOnPolicy.ON,
        PortPowerOnPolicy.LAST,
        PortPowerOnPolicy.INHERIT,
        PortPowerOnPolicy.OFF,
    ]


def test_next_system_policy_cycles_and_skips_inherit() -> None:
    seq = [PortPowerOnPolicy.OFF]
    for _ in range(3):
        seq.append(tui.next_system_policy(seq[-1]))
    assert seq == [PortPowerOnPolicy.OFF, PortPowerOnPolicy.ON, PortPowerOnPolicy.LAST, PortPowerOnPolicy.OFF]
    assert PortPowerOnPolicy.INHERIT not in seq


@pytest.mark.parametrize("data", [b"x", b"\x1b[Z", b"", b"\t"])
def test_decode_key_unknown_is_none(data: bytes) -> None:
    assert tui.decode_key(data) == Action.NONE


def test_render_marks_selected_and_shows_states() -> None:
    out = tui.render(
        "art-ac-strip-aa", 0x05, proto.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.OFF), 2, 6
    )
    assert "art-ac-strip-aa   2/6 on" in out  # ports 0 and 2 on
    assert ">[2:ON ]<" in out  # selected + on
    assert " [1:off] " in out  # unselected + off
    assert "port 2 power-on: off" in out


def test_render_selected_policy_label() -> None:
    out = tui.render(
        "",
        0x00,
        proto.PowerOnPolicy(
            [PortPowerOnPolicy.OFF, PortPowerOnPolicy.LAST] + [PortPowerOnPolicy.OFF] * 4, PortPowerOnPolicy.OFF
        ),
        1,
        6,
    )
    assert out.startswith("art-ac-strip   0/6 on")
    assert "port 1 power-on: last" in out
    assert ">[1:off]<" in out


def test_render_inherit_port_shows_resolved_policy() -> None:
    out = tui.render(
        "",
        0x00,
        proto.PowerOnPolicy([PortPowerOnPolicy.INHERIT] + [PortPowerOnPolicy.OFF] * 5, PortPowerOnPolicy.ON),
        0,
        6,
    )
    assert "port 0 power-on: inherit → on" in out  # INHERIT resolves through the system policy


def test_render_shows_system_policy() -> None:
    out = tui.render("", 0x00, proto.PowerOnPolicy([PortPowerOnPolicy.OFF] * 6, PortPowerOnPolicy.LAST), 0, 6)
    assert "(system policy: last)" in out
