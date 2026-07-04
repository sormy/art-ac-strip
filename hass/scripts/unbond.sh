#!/usr/bin/env bash
# Remove an art-ac-strip's BlueZ device entry (bond + trust + cache) from the local
# adapter. Run ON the Home Assistant host (`make unbond`). Use this when a stale bond
# or cached pairing state makes the strip drop mid-discovery ("failed to discover
# services, device disconnected") and you want to start clean — e.g. before reflashing
# open+hmac-cmd, or to re-bond from scratch.
#
# Like bond.sh, HA's scanner holds the adapter, so we stop HA core first, then remove.
#
# Usage: unbond.sh [MAC]   — MAC optional; auto-detected from known devices if omitted.
set -euo pipefail

MAC="${1:-}"

HA_STOPPED=0
cleanup() {
  if [ "$HA_STOPPED" = 1 ]; then
    echo "Starting Home Assistant again…"
    ha core start >/dev/null 2>&1 || echo "  (start HA manually: ha core start)" >&2
  fi
}
trap cleanup EXIT

if command -v ha >/dev/null 2>&1; then
  echo "Stopping Home Assistant to free the Bluetooth adapter…"
  if ha core stop >/dev/null 2>&1; then HA_STOPPED=1; sleep 3; fi
fi

if [ -z "$MAC" ]; then
  MAC=$(bluetoothctl devices 2>/dev/null | awk '/art-ac-strip-/{print $2; exit}')
fi
if [ -z "$MAC" ]; then
  echo "No art-ac-strip in the known-device list. Pass its MAC as an argument." >&2
  exit 1
fi

echo "Removing $MAC from BlueZ (bond, trust, cache)…"
bluetoothctl remove "$MAC" >/dev/null 2>&1 || true

if bluetoothctl info "$MAC" 2>/dev/null | grep -q "Device $MAC"; then
  echo "Still present — remove may have failed:" >&2
  bluetoothctl info "$MAC" >&2 || true
  exit 1
fi
echo "Removed $MAC ✓  (clean slate; re-bond with 'make bond' or reflash open+hmac-cmd)"
