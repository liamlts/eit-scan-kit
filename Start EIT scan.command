#!/bin/bash
# Double-click in Finder to open the EIT scan window. (The first time, macOS may ask: right-click > Open.)
cd "$(dirname "$0")" || exit 1
for py in .venv/bin/python /opt/miniconda3/bin/python "$HOME/miniconda3/bin/python" \
          /Library/Frameworks/Python.framework/Versions/Current/bin/python3 "$(command -v python3)"; do
  [ -n "$py" ] && [ -x "$py" ] || continue
  if "$py" -c "import tkinter, numpy, scipy, matplotlib" 2>/dev/null; then
    exec "$py" app/eit_scan_gui.py "$@"
  fi
done
echo "  No Python here has tkinter, numpy, scipy and matplotlib."
echo "  Double-click 'Setup (run once).command' first."
read -r -p "  Press Enter to close. " _
exit 1
