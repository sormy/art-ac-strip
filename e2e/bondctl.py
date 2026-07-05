"""Bond / unbond this host against the strip — the destructive bond ops as a one-shot CLI.

    STRIP_ADDR=<addr> uv run python bondctl.py bond      # pair: open the window + auto-accept the OS dialog
    STRIP_ADDR=<addr> uv run python bondctl.py unbond    # forget the host's bond
    STRIP_ADDR=<addr> uv run python bondctl.py check     # print bonded/unbonded (no BLE, no dialog)

macOS drives the OS pair/forget dialogs via System Events (Accessibility + Automation — see README.md);
Linux uses bluetoothctl + a Just-Works agent.
"""

from __future__ import annotations

import asyncio
import os
import sys

import hostbt
from harness import connect


async def _bond(addr: str) -> None:
    async with connect(addr) as s:
        await hostbt.pair_in_window(s)
        st = await s.debug.refresh()
        print(f"bonded — strip reports {st.bonds if st else '?'} bond(s)")


async def _unbond(addr: str) -> None:
    await hostbt.forget(addr)
    print("unbonded")


async def _check(addr: str) -> None:
    print("bonded" if await hostbt.has_bond(addr) else "unbonded")


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("bond", "unbond", "check"):
        sys.exit("usage: bondctl.py bond|unbond|check")
    addr = os.environ.get("STRIP_ADDR", "")
    # macOS unbond/check work by name (address unused); everything else needs the address
    if not addr and not (action in ("unbond", "check") and sys.platform == "darwin"):
        sys.exit("set STRIP_ADDR=<addr>")
    runner = {"bond": _bond, "unbond": _unbond, "check": _check}[action]
    asyncio.run(runner(addr))


if __name__ == "__main__":
    main()
