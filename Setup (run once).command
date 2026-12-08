#!/bin/bash
# One-time setup on a Mac: a private Python environment (.venv) with what the scan window needs.
# Double-click in Finder. (The first time, macOS may ask: right-click > Open.)
cd "$(dirname "$0")" || exit 1
echo
echo "  EIT scan kit: one-time setup"
echo "  ============================"
echo "  Makes a private Python environment in .venv and installs numpy, scipy, matplotlib,"
echo "  pyvisa, pyserial and the USB driver for the scope into it. It needs the internet, this once."
echo
find_python() {  # first Python 3.9+ that has tkinter (Homebrew's python3 often has none)
  for c in "$@"; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    if "$c" -c "import sys, tkinter; sys.exit(sys.version_info < (3, 9))" 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}
CANDIDATES=(
  "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"
  "/opt/miniconda3/bin/python" "$HOME/miniconda3/bin/python" "$HOME/anaconda3/bin/python"
  "/opt/homebrew/bin/python3" "/usr/local/bin/python3" "$(command -v python3)"
)

PY=$(find_python "${CANDIDATES[@]}")
if [ -z "$PY" ]; then
  echo "  No Python 3.9+ with tkinter found. Install Python from https://www.python.org/downloads/"
  echo "  (the macOS installer includes tkinter), then double-click this file again."
  read -r -p "  Press Enter to close. " _; exit 1
fi
echo "  Python: $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"
if [ -e .venv ] && ! .venv/bin/python -c "import sys" 2>/dev/null; then
  echo "  The .venv folder is from another computer or an old Python: making it again ..."
  rm -rf .venv
fi
if [ ! -x .venv/bin/python ]; then
  echo "  Making .venv ..."
  "$PY" -m venv .venv || { echo "  Could not make .venv."; read -r -p "  Press Enter to close. " _; exit 1; }
fi
echo "  Installing packages (a few minutes the first time) ..."
.venv/bin/python -m pip install --upgrade pip >/dev/null 2>&1
if ! .venv/bin/python -m pip install -r app/requirements.txt; then
  echo "  pip could not install the packages (see above). Is the computer online?"
  read -r -p "  Press Enter to close. " _; exit 1
fi
echo
.venv/bin/python app/check_setup.py
echo
echo "  Setup finished. Start the scan window with 'Start EIT scan.command'."
read -r -p "  Press Enter to close. " _
