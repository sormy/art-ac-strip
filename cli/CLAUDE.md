# art-ac-strip CLI

Python CLI over BLE (`uv`, package `art_ac_strip_cli`). `make test` / `make coverage` (gate ≥95% on the
pure modules).

## Layers — keep them apart

- **`protocol.py`** — pure wire format, a faithful mirror of `firmware/main/ble_proto.{h,c}`. No bleak,
  no IO. The firmware is the spec: if a layout or constant diverges, protocol.py is wrong. Tested directly.
- **`ble_client.py`** — thin bleak wrapper (UUIDs in, decoded values out); all wire logic stays in
  `protocol`. Tested with bleak faked.
- **`cli.py` / `tui.py`** — argparse + interactive; no wire knowledge of their own.

## Wire

Little-endian, sized to the outlet count N — read from the `info` char at connect and threaded in
(decoders length-driven, encoders take `port_count`). Never hardcode a count or a field width; size off
N. See `docs/BLE.md`.
