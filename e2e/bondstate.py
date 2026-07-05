"""Bring the strip to the bond state a test needs, reusing whatever is already there.

ensure_paired    — a connected, authenticated strip. Checks the host bond WITHOUT touching BLE
                   (`hostbt.has_bond`, since any bond-gated read would raise the OS pair dialog) and
                   pairs only if there's none — so a bond is reused across the whole run and the dialog
                   appears at most once. If the strip has dropped a bond the host still lists (post
                   factory-reset), forget it and re-pair.
ensure_unpaired  — a genuine stranger: factory-reset the strip (its bonds wiped) + forget the host's.

Tests declare their need via these instead of hard-coding forget/pair, so the suite pairs the minimum
number of times and survives running in any order.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from bleak.exc import BleakError

import hostbt
from harness import connect, factory_reset

# Cached host-bond state so we don't re-open System Settings (the only dialog-free check) every test.
# None = unknown (check live once); ensure_paired/ensure_unpaired keep it current, and a test that
# mutates bonds directly invalidates it via invalidate() (wired to the `destructive` marker in conftest).
_bonded: bool | None = None


def invalidate() -> None:
    """Drop the cached bond state — call after a test that may have changed it (factory reset / pair)."""
    global _bonded
    _bonded = None


def _stale_host_bond(exc: BaseException) -> bool:
    # macOS: the strip factory-reset and dropped its half, but the host still holds the LTK.
    return "peer removed pairing information" in str(exc).lower()


async def _pair(address: str) -> None:
    async with connect(address) as s:
        await hostbt.pair_in_window(s)


@asynccontextmanager
async def ensure_paired(address: str):
    """Yield a connected strip with a working bond, pairing at most once per run."""
    global _bonded
    if _bonded is None:
        _bonded = await hostbt.has_bond(address)   # one live check; thereafter tracked in-process
    if not _bonded:
        await _pair(address)
        _bonded = True
    for attempt in (1, 2):
        cm = connect(address)
        try:
            s = await cm.__aenter__()
        except BleakError as e:
            if attempt == 1 and _stale_host_bond(e):
                await hostbt.forget(address)   # host lists a bond the strip dropped → clear + re-pair
                await _pair(address)
                _bonded = True
                continue
            raise
        try:
            yield s
        finally:
            await cm.__aexit__(None, None, None)
        return


async def ensure_unpaired(address: str) -> None:
    """Leave the strip a stranger to this host: factory-reset (wipe its bonds) then forget the host's.

    Keeps the two halves in sync — a factory-reset strip the host still lists would otherwise fail the
    next connect with "Peer removed pairing information", so if that's already the state, forget first.
    """
    global _bonded
    for attempt in (1, 2):
        try:
            async with connect(address) as s:
                await factory_reset(s)
            break
        except BleakError as e:
            if attempt == 1 and _stale_host_bond(e):
                await hostbt.forget(address)   # host lists a bond the strip already dropped → clear, retry
                continue
            raise
    await hostbt.forget(address)
    _bonded = False
