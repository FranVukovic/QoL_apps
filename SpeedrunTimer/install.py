#!/usr/bin/env python3
"""
Adds Speedrun Timer to your app menu and sets up GLOBAL keyboard shortcuts in GNOME,
so Split / Pause / Undo / Reset work while your game window is focused.

    python3 install.py              install (run again after editing KEYS to update)
    python3 install.py --uninstall  remove the menu entry and the shortcuts

Change the keys below if you like. GNOME key names: <Ctrl>, <Alt>, <Shift>, <Super>,
letters, F1..F12, KP_1..KP_9 (numpad), KP_Add, KP_Subtract, etc.
"""
import ast
import os
import subprocess
import sys

KEYS = {
    "split":  "<Ctrl><Alt>s",
    "pause":  "<Ctrl><Alt>p",
    "undo":   "<Ctrl><Alt>z",
    "finish": "<Ctrl><Alt>f",
    "reset":  "<Ctrl><Alt>r",
}

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speedrun_timer.py")
DESKTOP_FILE = os.path.expanduser("~/.local/share/applications/speedrun-timer.desktop")
SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
OUR_PATHS = [f"{BASE}speedrun-{cmd}/" for cmd in KEYS]


def gs(*args):
    return subprocess.run(["gsettings", *args], check=True, capture_output=True, text=True).stdout.strip()


def current_paths():
    out = gs("get", SCHEMA, "custom-keybindings")
    out = out.removeprefix("@as ")
    return list(ast.literal_eval(out))


def set_paths(paths):
    gs("set", SCHEMA, "custom-keybindings", str(paths))


def install():
    os.makedirs(os.path.dirname(DESKTOP_FILE), exist_ok=True)
    with open(DESKTOP_FILE, "w") as f:
        f.write(f"""[Desktop Entry]
Type=Application
Name=Speedrun Timer
Comment=Always-on-top speedrun timer
Exec=python3 "{APP}"
Icon=alarm-symbolic
Terminal=false
Categories=Game;
""")
    print(f"App menu entry: {DESKTOP_FILE}")

    paths = [p for p in current_paths() if p not in OUR_PATHS] + OUR_PATHS
    for cmd, key in KEYS.items():
        rel = f"{SCHEMA}.custom-keybinding:{BASE}speedrun-{cmd}/"
        gs("set", rel, "name", f"Speedrun Timer: {cmd}")
        gs("set", rel, "command", f'python3 "{APP}" {cmd}')
        gs("set", rel, "binding", key)
        print(f"  {cmd:<7} -> {key}")
    set_paths(paths)
    print("Global shortcuts installed. (Settings > Keyboard > Custom Shortcuts to view/change them.)")


def uninstall():
    if os.path.exists(DESKTOP_FILE):
        os.remove(DESKTOP_FILE)
    for p in OUR_PATHS:
        subprocess.run(["gsettings", "reset-recursively", f"{SCHEMA}.custom-keybinding:{p}"], capture_output=True)
    set_paths([p for p in current_paths() if p not in OUR_PATHS])
    print("Removed menu entry and shortcuts.")


if __name__ == "__main__":
    uninstall() if "--uninstall" in sys.argv else install()
