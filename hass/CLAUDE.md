# art-ac-strip Home Assistant integration

HA custom integration (`custom_components/art_ac_strip/`, `uv`), tested with
`pytest-homeassistant-custom-component`. `make test` / `make coverage` (gate ≥95%).

## Shape

- **`device.py`** — the BLE connection + wire layer (mirrors `docs/BLE.md`). Holds one connection and
  reuses it across operations (the yalexs-ble / pySwitchbot pattern): connect once, drop after idle;
  `_operation_lock` serialises ops, `_connect_lock` serialises setup; retry transient drops.
- **`config_flow.py` / `__init__.py`** — discovery + setup. Never block setup on a live link: discover
  per-strip facts (outlet count) once during the flow and persist them on the entry; entities are built
  from the persisted count.

## Conventions

- Unknown stays unknown — no fabricated defaults (`port_count` is `None` until read; abort a flow rather
  than guess a value).
- Log to trace the logic: INFO = lifecycle / decisions taken, WARNING = recoverable or rejected, DEBUG
  = detail.
- Bonded strips gate every read — detect bonding passively from the advert (settings byte, bit 0) before
  connecting; an encrypted read on an unbonded link hangs BlueZ (#21). `# noqa: BLE001` is fine for
  best-effort BLE `except Exception` (heal the link, move on).
- Keep `strings.json` and `translations/en.json` in step.
