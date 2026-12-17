#!/usr/bin/env bash
# Starts TextMacro using this folder's virtual environment.
# On the first run it creates the venv and installs the pip dependencies.
# Any arguments are passed on, e.g.:  ./run.sh --no-tray
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

# Only checks that the packages are installed (importing pystray would fail
# here if the tray icon's apt package is missing).
if ! venv/bin/python -c "import importlib.util as u, sys; sys.exit(not all(u.find_spec(m) for m in ('pynput', 'pystray', 'PIL')))" 2>/dev/null; then
    echo "Setting up the virtual environment (first run)..."
    # --system-site-packages lets the venv use apt's python3-gi (tray icon)
    # and python3-evdev, which would otherwise have to be compiled.
    python3 -m venv --system-site-packages venv
    venv/bin/pip install -r requirements.txt
fi

exec venv/bin/python expander.py "$@"
