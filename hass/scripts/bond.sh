#!/usr/bin/env bash
# Bond an art-ac-strip to the local BlueZ adapter so Home Assistant can use the
# encrypted link. Run ON the Home Assistant host (see `make bond`). Home Assistant
# cannot initiate BLE pairing itself, so this is a prerequisite for control.
#
# Usage: bond.sh [MAC]   — MAC optional; auto-detected from HA's scan if omitted.
set -euo pipefail

MAC="${1:-}"
if [ -z "$MAC" ]; then
  MAC=$(bluetoothctl devices 2>/dev/null | awk '/art-ac-strip-/{print $2; exit}')
fi
if [ -z "$MAC" ]; then
  echo "No art-ac-strip found. Pass its MAC as an argument, or open the app once so HA scans it." >&2
  exit 1
fi

echo "Bonding $MAC — hold the strip button ~2 s NOW so the LED breathes."
for i in $(seq 1 8); do
  bluetoothctl --agent=NoInputNoOutput >/dev/null 2>&1 <<EOF || true
power on
default-agent
pair $MAC
trust $MAC
EOF
  if bluetoothctl info "$MAC" 2>/dev/null | grep -q "Bonded: yes"; then
    echo "Bonded $MAC ✓  (trusted for auto-reconnect; survives reboots)"
    exit 0
  fi
  echo "  attempt $i/8: not bonded yet, retrying…"
  sleep 3
done

echo "Failed to bond $MAC. Make sure the pairing window is open (hold button ~2 s) and retry." >&2
exit 1
