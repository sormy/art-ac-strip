"""Per-strip open+hmac-cmd secrets, stashed in ~/.config/art-ac-strip/secrets.json.

The strip's bouncer wants a secret; this is where the CLI keeps its copy so you
don't retype 64 hex chars every time you flip a light.
"""
from __future__ import annotations

import json
import os
import secrets as _secrets
import sys
from pathlib import Path

from . import protocol as proto

_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "art-ac-strip" / "secrets.json"


def generate() -> bytes:
    return _secrets.token_bytes(proto.AUTH_SECRET_LEN)


def _load_all() -> dict[str, str]:
    try:
        return json.loads(_PATH.read_text())
    except FileNotFoundError:
        return {}                                    # first run — no keystore yet
    except ValueError:
        print(f"error: ignoring unreadable keystore {_PATH}", file=sys.stderr)
        return {}


def load(address: str) -> bytes | None:
    """The secret enrolled for this strip, or None if we've never met it."""
    hexed = _load_all().get(address.upper())
    return bytes.fromhex(hexed) if hexed else None


def save(address: str, secret: bytes) -> None:
    data = _load_all()
    data[address.upper()] = secret.hex()
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    _PATH.write_text(json.dumps(data, indent=2))
    _PATH.chmod(0o600)   # it's a key; don't leave it world-readable
