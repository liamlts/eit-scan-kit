#!/bin/bash
# Double-click to get the latest kit from GitHub. Your scans (data/) and setup (.venv) are kept.
cd "$(dirname "$0")" || exit 1
for py in .venv/bin/python /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
          "$(command -v python3)" /usr/bin/python3; do
  # exec: the updater may replace this file, so bash must not read any more of it
  [ -n "$py" ] && [ -x "$py" ] && exec "$py" app/update_kit.py --pause
done
echo "  No Python found. Install Python from python.org, then run 'Setup (run once)'."
read -r -p "  Press Enter to close. " _
