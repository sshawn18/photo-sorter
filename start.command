#!/bin/bash
# Photo Sorter launcher for macOS. Double-click this file (or run: bash start.command).
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

pause_exit() { echo; read -n 1 -s -r -p "Press any key to close..."; echo; exit "${1:-1}"; }

# Find Python 3.10 or newer
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)' >/dev/null 2>&1; then
    PY="$c"; break
  fi
done

if [ -z "$PY" ]; then
  echo "Python 3.10 or newer was not found."
  if command -v brew >/dev/null 2>&1; then
    echo "Installing Python with Homebrew..."
    brew install python@3.12 || pause_exit 1
    PY="python3.12"
  else
    echo "Opening the Python download page. Install Python, then double-click start.command again."
    open "https://www.python.org/downloads/macos/"
    pause_exit 1
  fi
fi

# Pick up the latest version if this was installed with git clone
if [ -d .git ] && git --version >/dev/null 2>&1; then
  echo "Checking for updates..."
  git pull --ff-only -q
fi

if [ ! -x venv/bin/python ]; then
  echo "First run: setting up. This takes a few minutes..."
  "$PY" -m venv venv || { echo "Could not create the Python environment."; pause_exit 1; }
fi
venv/bin/python -m pip install -q -r requirements.txt || { echo "Setup failed. Check your internet connection."; pause_exit 1; }

echo
echo "Photo Sorter is running. Keep this window open; close it to stop."
venv/bin/python app.py
pause_exit 0
