import pytest

from art_ac_strip_cli import protocol as proto, tui
from art_ac_strip_cli.protocol import PortDefault
from art_ac_strip_cli.tui import Action


@pytest.mark.parametrize("data,action", [
    (b"\x1b[D", Action.LEFT),  (b"h", Action.LEFT),
    (b"\x1b[C", Action.RIGHT), (b"l", Action.RIGHT),
    (b"\x1b[A", Action.ON),    (b"k", Action.ON),
    (b"\x1b[B", Action.OFF),   (b"j", Action.OFF),
    (b" ", Action.TOGGLE),     (b"\r", Action.TOGGLE), (b"\n", Action.TOGGLE),
    (b"a", Action.ALL_ON),
    (b"o", Action.ALL_OFF),
    (b"d", Action.CYCLE_DEFAULT),
    (b"s", Action.CYCLE_SYSTEM),
    (b"q", Action.QUIT),       (b"\x1b", Action.QUIT), (b"\x03", Action.QUIT),
])
def test_decode_key_known(data: bytes, action: Action) -> None:
    assert tui.decode_key(data) == action


def test_next_port_policy_cycles_through_all_four() -> None:
    seq = [PortDefault.OFF]
    for _ in range(4):
        seq.append(tui.next_port_policy(seq[-1]))
    assert seq == [PortDefault.OFF, PortDefault.ON, PortDefault.LAST,
                   PortDefault.SYSTEM, PortDefault.OFF]


def test_next_system_policy_cycles_and_skips_system() -> None:
    seq = [PortDefault.OFF]
    for _ in range(3):
        seq.append(tui.next_system_policy(seq[-1]))
    assert seq == [PortDefault.OFF, PortDefault.ON, PortDefault.LAST, PortDefault.OFF]
    assert PortDefault.SYSTEM not in seq


@pytest.mark.parametrize("data", [b"x", b"\x1b[Z", b"", b"\t"])
def test_decode_key_unknown_is_none(data: bytes) -> None:
    assert tui.decode_key(data) == Action.NONE


def test_render_marks_selected_and_shows_states() -> None:
    out = tui.render("art-ac-strip-aa", 0x05,
                     proto.Defaults([PortDefault.OFF] * 6, PortDefault.OFF), 2)
    assert "art-ac-strip-aa   2/6 on" in out         # ports 0 and 2 on
    assert ">[2:ON ]<" in out                        # selected + on
    assert " [1:off] " in out                        # unselected + off
    assert "port 2 power-on: off" in out


def test_render_selected_default_label() -> None:
    out = tui.render("", 0x00, proto.Defaults(
        [PortDefault.OFF, PortDefault.LAST] + [PortDefault.OFF] * 4, PortDefault.OFF), 1)
    assert out.startswith("art-ac-strip   0/6 on")
    assert "port 1 power-on: last" in out
    assert ">[1:off]<" in out


def test_render_system_port_shows_resolved_policy() -> None:
    out = tui.render("", 0x00, proto.Defaults(
        [PortDefault.SYSTEM] + [PortDefault.OFF] * 5, PortDefault.ON), 0)
    assert "port 0 power-on: default → on" in out   # SYSTEM resolves through the system policy


def test_render_shows_system_default() -> None:
    out = tui.render("", 0x00, proto.Defaults([PortDefault.OFF] * 6, PortDefault.LAST), 0)
    assert "(system default: last)" in out
