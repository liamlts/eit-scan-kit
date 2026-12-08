#!/bin/bash
# On the computer the Arduino is plugged into, when the scope is on a different computer.
# Opens the relay window: it shows an address (like 10.0.0.5:5050) to type into "Arduino on relay"
# in the scan window. Leave it open while scanning.
cd "$(dirname "$0")" || exit 1
# The window needs Tk 8.6 (Apple's own /usr/bin/python3 has 8.5, which draws badly on new macOS)
for py in .venv/bin/python /opt/miniconda3/bin/python "$HOME/miniconda3/bin/python" \
          /Library/Frameworks/Python.framework/Versions/Current/bin/python3 "$(command -v python3)"; do
  [ -n "$py" ] && [ -x "$py" ] || continue
  if "$py" -c "import sys, tkinter; sys.exit(tkinter.TkVersion < 8.6)" 2>/dev/null; then
    echo "  If the scan computer can't connect: System Settings > Network > Firewall > allow Python."
    exec "$py" app/relay_gui.py "$@"
  fi
done
# No Python with a working Tk: the same relay as text in this Terminal window
CANDIDATES=()
xcode-select -p >/dev/null 2>&1 && CANDIDATES+=(/usr/bin/python3)
CANDIDATES+=("$(command -v python3)")
for py in "${CANDIDATES[@]}"; do
  [ -n "$py" ] && [ -x "$py" ] || continue
  echo "  Using $py. Leave this window open while scanning; Ctrl+C stops the relay."
  echo "  If the scan computer can't connect: System Settings > Network > Firewall > allow this Python."
  caffeinate -i "$py" -u app/mux_relay.py "$@"
  read -r -p "  Press Enter to close. " _
  exit 0
done
echo "  No Python found. Double-click 'Setup (run once).command' first."
read -r -p "  Press Enter to close. " _
