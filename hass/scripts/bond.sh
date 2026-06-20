#!/usr/bin/env bash
# Bond an art-ac-strip to the local BlueZ adapter so Home Assistant can use the
# encrypted link (bonding_required firmware). Run ON the Home Assistant host (`make bond`).
#
# Home Assistant's passive scanner keeps the controller busy, so an LE connect from
# bluetoothctl fails with EBUSY (kernel: "LE Create Connection ... failed: -16"). We stop
# HA core to release the adapter, bond, then start HA again. HA cannot initiate BLE pairing
# itself, so this remains a prerequisite for control.
#
# Usage: bond.sh [MAC]   — MAC optional; auto-detected from a scan if omitted.
set -euo pipefail

MAC="${1:-}"

HA_STOPPED=0
SCAN_PID=""
cleanup() {
  [ -n "$SCAN_PID" ] && kill "$SCAN_PID" 2>/dev/null || true
  if [ "$HA_STOPPED" = 1 ]; then
    echo "Starting Home Assistant again…"
    ha core start >/dev/null 2>&1 || echo "  (start HA manually: ha core start)" >&2
  fi
}
trap cleanup EXIT

# Free the adapter from HA's scanner (the EBUSY cause).
if command -v ha >/dev/null 2>&1; then
  echo "Stopping Home Assistant to free the Bluetooth adapter…"
  if ha core stop >/dev/null 2>&1; then HA_STOPPED=1; sleep 3; fi
fi

if [ -z "$MAC" ]; then
  MAC=$(bluetoothctl --timeout 6 scan on 2>/dev/null | awk '/art-ac-strip-/{print $4; exit}')
  MAC=${MAC:-$(bluetoothctl devices 2>/dev/null | awk '/art-ac-strip-/{print $2; exit}')}
fi
if [ -z "$MAC" ]; then
  echo "No art-ac-strip found. Pass its MAC as an argument." >&2
  exit 1
fi

echo "Bonding $MAC — hold the strip button ~2 s NOW so the LED breathes."
bluetoothctl scan on >/dev/null 2>&1 &   # keep an active scan so BlueZ can reach the LE device
SCAN_PID=$!
sleep 3

for i in $(seq 1 8); do
  # Keep bluetoothctl alive (sleeps in the input stream) so the async connect+pair can
  # finish before stdin closes — otherwise it exits mid-pairing and never bonds.
  {
    echo "power on"
    echo "default-agent"
    echo "connect $MAC"; sleep 5
    echo "pair $MAC";    sleep 10
    echo "trust $MAC";   sleep 2
  } | bluetoothctl --agent=NoInputNoOutput >/dev/null 2>&1 || true
  if bluetoothctl info "$MAC" 2>/dev/null | grep -q "Bonded: yes"; then
    echo "Bonded $MAC ✓  (trusted for auto-reconnect; survives reboots)"
    exit 0
  fi
  echo "  attempt $i/8: not bonded yet, retrying…"
  sleep 3
done

echo "Failed to bond $MAC. Make sure the pairing window is open (hold button ~2 s) and retry." >&2
exit 1
