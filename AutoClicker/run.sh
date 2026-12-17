#!/usr/bin/env bash
# Starts the Autoclicker window using this folder's virtual environment.
cd "$(dirname "$(readlink -f "$0")")"
exec ./venv/bin/python autoclicker.py "$@"
