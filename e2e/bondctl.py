"""Bond / unbond this host against the strip — the destructive bond ops as a one-shot CLI.

    STRIP_ADDR=<addr> uv run python bondctl.py bond      # pair: open the window + auto-accept the OS dialog
    STRIP_ADDR=<addr> uv run python bondctl.py unbond    # forget the host's bond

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


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action not in ("bond", "unbond"):
        sys.exit("usage: bondctl.py bond|unbond")
    addr = os.environ.get("STRIP_ADDR", "")
    # macOS unbond forgets by name (address unused); everything else needs the address
    if not addr and not (action == "unbond" and sys.platform == "darwin"):
        sys.exit("set STRIP_ADDR=<addr>")
    asyncio.run(_bond(addr) if action == "bond" else _unbond(addr))


if __name__ == "__main__":
    main()
