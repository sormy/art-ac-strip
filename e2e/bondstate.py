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

import asyncio
from contextlib import asynccontextmanager, suppress

from bleak.exc import BleakError

import hostbt
from harness import connect, factory_reset

BOND_VERIFY_S = 6.0   # a bond-gated read on a dead bond HANGS on macOS (it re-pairs) — bound it, don't wait 20s

# Cached host-bond state so we don't re-open System Settings (the only dialog-free check) every test.
# None = unknown (check live once); ensure_paired/ensure_unpaired keep it current, and a test that
# mutates bonds directly invalidates it via invalidate() (wired to the `destructive` marker in conftest).
_bonded: bool | None = None


def invalidate() -> None:
    """Drop the cached bond state — call after a test that may have changed it (factory reset / pair)."""
    global _bonded
    _bonded = None


def note_clean() -> None:
    """Record that the strip was just wiped to unbonded (clean slate) — the next ensure_paired pairs
    directly instead of the has_bond (System Settings) check."""
    global _bonded
    _bonded = False


def _stale_bond(exc: BaseException) -> bool:
    # The host lists a bond the strip no longer honours (a destructive test wiped the strip's half). The
    # System Settings bond list can't tell — only a bond-gated op does, via one of these signatures.
    m = str(exc).lower()
    return ("peer removed pairing information" in m
            or "insufficient authentication" in m
            or "insufficient encryption" in m)


async def _pair(address: str) -> None:
    async with connect(address) as s:
        await hostbt.pair_in_window(s)   # retries the open-window + accept cycle internally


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
            # A bond-gated read proves the bond actually encrypts — the System Settings bond list can be stale.
            # A dead bond either errors (insufficient-auth) or, worse, hangs while macOS silently re-pairs; bound it.
            await asyncio.wait_for(s.read_status(), BOND_VERIFY_S)
        except (BleakError, asyncio.TimeoutError):
            with suppress(Exception):
                await cm.__aexit__(None, None, None)
            if attempt == 1:
                await hostbt.forget(address)   # the bond doesn't encrypt → clear + re-pair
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
            if attempt == 1 and _stale_bond(e):
                await hostbt.forget(address)   # host lists a bond the strip already dropped → clear, retry
                continue
            raise
    if _bonded:   # only touch System Settings if a host bond might exist — open/hmac never bond
        await hostbt.forget(address)
    _bonded = False
