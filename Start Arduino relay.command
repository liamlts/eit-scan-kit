#!/bin/bash
# On the computer the Arduino is plugged into, when the scope is on a different computer.
# It prints an address (like 10.0.0.5:5050): type that into "Arduino on relay" in the scan window.
cd "$(dirname "$0")" || exit 1
CANDIDATES=()
# Apple's own Python first: the Mac firewall lets it accept the scope computer's connection
xcode-select -p >/dev/null 2>&1 && CANDIDATES+=(/usr/bin/python3)
CANDIDATES+=(.venv/bin/python /opt/miniconda3/bin/python "$(command -v python3)")
for py in "${CANDIDATES[@]}"; do
  [ -n "$py" ] && [ -x "$py" ] || continue
  echo "  Using $py. Leave this window open while scanning; Ctrl+C stops the relay."
  echo "  If the scope computer can't connect: System Settings > Network > Firewall > allow this Python."
  caffeinate -i "$py" -u app/mux_relay.py "$@"
  read -r -p "  Press Enter to close. " _
  exit 0
done
echo "  No Python found. Double-click 'Setup (run once).command' first."
read -r -p "  Press Enter to close. " _
