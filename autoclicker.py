#!/usr/bin/env python3
"""
Autoclicker - a small GUI autoclicker for Linux (works on Wayland and X11).

Uses the Linux kernel input layer directly (evdev / uinput):
  * reads /dev/input/event* to detect the start/stop hotkey (needs 'input' group)
  * creates virtual mouse + keyboard devices via /dev/uinput to send clicks/presses
"""

import glob
import json
import os
import queue
import selectors
import threading
import time
import tkinter as tk
from tkinter import messagebox

from evdev import InputDevice, UInput, ecodes as e, list_devices

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

VMOUSE_NAME = "Autoclicker virtual mouse"
VKBD_NAME = "Autoclicker virtual keyboard"

# All mouse buttons (BTN_LEFT .. BTN_TASK) and all normal keyboard keys
MOUSE_BUTTONS = list(range(e.BTN_LEFT, e.BTN_TASK + 1))
KEYBOARD_KEYS = [c for c in range(1, e.KEY_MAX + 1)
                 if c in e.KEY and not (e.BTN_MISC <= c < e.KEY_OK)]

DEFAULTS = {"hotkey": e.KEY_F6, "click_key": e.BTN_LEFT, "interval_ms": 100}

# Friendly names for mouse buttons
MOUSE_NAMES = {
    e.BTN_LEFT: "Left Click",
    e.BTN_RIGHT: "Right Click",
    e.BTN_MIDDLE: "Middle Click",
    e.BTN_SIDE: "Mouse Back (Side)",
    e.BTN_EXTRA: "Mouse Forward (Extra)",
    e.BTN_FORWARD: "Mouse Forward",
    e.BTN_BACK: "Mouse Back",
    e.BTN_TASK: "Mouse Task",
}

# Colors (terminal-like dark theme)
BG = "#0d1117"
PANEL = "#161b22"
FG = "#c9d1d9"
ACCENT = "#39d353"
RED = "#f85149"
YELLOW = "#e3b341"
FONT = ("DejaVu Sans Mono", 10)
FONT_BIG = ("DejaVu Sans Mono", 13, "bold")


def key_name(code):
    """Turn an evdev key code into a readable name."""
    if code in MOUSE_NAMES:
        return MOUSE_NAMES[code]
    name = e.KEY.get(code) or e.BTN.get(code) or f"code {code}"
    if isinstance(name, (list, tuple)):
        name = name[0]
    for prefix in ("KEY_", "BTN_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
    for side in ("LEFT", "RIGHT"):
        if name.startswith(side) and len(name) > len(side) and name[len(side)] != "_":
            name = side + "_" + name[len(side):]
    return name.replace("_", " ").title() if len(name) > 1 else name


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)
    except OSError:
        pass


class InputBackend:
    """Talks to the kernel: listens for key presses and sends clicks."""

    def __init__(self, events: queue.Queue):
        self.events = events  # messages to the GUI thread
        self.lock = threading.Lock()
        self.running = False
        self.capturing = None  # None, "hotkey" or "click_key"
        self.hotkey = DEFAULTS["hotkey"]
        self.click_key = DEFAULTS["click_key"]
        self.interval = DEFAULTS["interval_ms"] / 1000.0
        self.stop_event = threading.Event()

        # Separate virtual devices so the desktop treats them as a real mouse / keyboard
        self.vmouse = UInput(
            {e.EV_KEY: MOUSE_BUTTONS, e.EV_REL: [e.REL_X, e.REL_Y]},
            name=VMOUSE_NAME,
        )
        self.vkbd = UInput({e.EV_KEY: KEYBOARD_KEYS}, name=VKBD_NAME)

    # ---------- sending ----------
    def press(self, code):
        dev = self.vmouse if code in MOUSE_BUTTONS else self.vkbd
        hold = min(0.01, self.interval / 2)  # short hold so apps register it
        dev.write(e.EV_KEY, code, 1)
        dev.syn()
        time.sleep(hold)
        dev.write(e.EV_KEY, code, 0)
        dev.syn()
        return hold

    def click_loop(self):
        next_time = time.perf_counter()
        while not self.stop_event.is_set():
            with self.lock:
                active = self.running
                code = self.click_key
                interval = self.interval
            if not active:
                time.sleep(0.02)
                next_time = time.perf_counter()
                continue
            self.press(code)
            next_time += interval
            delay = next_time - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                next_time = time.perf_counter()  # can't keep up; don't burst

    # ---------- listening ----------
    def open_input_devices(self):
        devices = {}
        # list_devices() silently skips unreadable devices, so count them here
        denied = sum(1 for p in glob.glob("/dev/input/event*")
                     if not os.access(p, os.R_OK))
        for path in list_devices():
            try:
                dev = InputDevice(path)
            except OSError:
                continue
            if dev.name in (VMOUSE_NAME, VKBD_NAME):
                dev.close()
                continue  # never react to our own clicks
            if e.EV_KEY in dev.capabilities():
                devices[path] = dev
            else:
                dev.close()
        return devices, denied

    def listen_loop(self):
        sel = selectors.DefaultSelector()
        devices = {}
        last_scan = 0.0
        while not self.stop_event.is_set():
            # rescan every few seconds to pick up newly plugged devices
            if time.monotonic() - last_scan > 3:
                last_scan = time.monotonic()
                fresh, denied = self.open_input_devices()
                for path in list(devices):
                    if path not in fresh:
                        try:
                            sel.unregister(devices[path])
                        except (KeyError, ValueError):
                            pass
                        devices.pop(path).close()
                for path, dev in fresh.items():
                    if path in devices:
                        dev.close()
                    else:
                        devices[path] = dev
                        sel.register(dev, selectors.EVENT_READ)
                self.events.put(("devices", len(devices), denied))

            if not devices:
                time.sleep(0.5)
                continue

            for sk, _ in sel.select(timeout=0.5):
                dev = sk.fileobj
                try:
                    for ev in dev.read():
                        if ev.type == e.EV_KEY and ev.value == 1:
                            self.handle_press(ev.code)
                except OSError:  # device unplugged
                    sel.unregister(dev)
                    devices.pop(dev.path, None)
                    dev.close()

    def handle_press(self, code):
        with self.lock:
            if self.capturing:
                target = self.capturing
                self.capturing = None
                self.events.put(("captured", target, code))
                return
            if code == self.hotkey:
                self.running = not self.running
                self.events.put(("running", self.running))

    # ---------- control ----------
    def start(self):
        threading.Thread(target=self.click_loop, daemon=True).start()
        threading.Thread(target=self.listen_loop, daemon=True).start()

    def close(self):
        self.stop_event.set()
        with self.lock:
            self.running = False
        time.sleep(0.05)
        self.vmouse.close()
        self.vkbd.close()


class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.cfg = load_config()

        try:
            self.backend = InputBackend(self.events)
        except (PermissionError, OSError) as exc:
            messagebox.showerror(
                "Autoclicker",
                f"Can't open /dev/uinput to send clicks:\n{exc}\n\n"
                "See README.md -> Setup (add yourself to the 'input' group).",
            )
            root.destroy()
            raise SystemExit(1)

        b = self.backend
        b.hotkey = self.cfg["hotkey"]
        b.click_key = self.cfg["click_key"]
        b.interval = max(1, int(self.cfg["interval_ms"])) / 1000.0

        self.build_ui()
        b.start()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(30, self.poll_events)

    # ---------- UI ----------
    def build_ui(self):
        r = self.root
        r.title("Autoclicker")
        r.configure(bg=BG)
        r.resizable(False, False)

        tk.Label(r, text="> AUTOCLICKER", font=FONT_BIG, bg=BG, fg=ACCENT,
                 anchor="w").pack(fill="x", padx=12, pady=(10, 4))

        self.status = tk.Label(r, text="[ STOPPED ]", font=FONT_BIG, bg=PANEL,
                               fg=RED, pady=6)
        self.status.pack(fill="x", padx=12, pady=4)

        grid = tk.Frame(r, bg=BG)
        grid.pack(fill="x", padx=12, pady=6)

        def row(i, label):
            tk.Label(grid, text=label, font=FONT, bg=BG, fg=FG, anchor="w",
                     width=16).grid(row=i, column=0, sticky="w", pady=3)

        def button(text, cmd):
            return tk.Button(grid, text=text, command=cmd, font=FONT, bg=PANEL,
                             fg=FG, activebackground="#21262d",
                             activeforeground=ACCENT, relief="flat", bd=0,
                             highlightthickness=1, highlightbackground="#30363d",
                             width=22)

        row(0, "Start/Stop key:")
        self.hotkey_btn = button("", lambda: self.begin_capture("hotkey"))
        self.hotkey_btn.grid(row=0, column=1, pady=3)

        row(1, "Key to click:")
        self.click_btn = button("", lambda: self.begin_capture("click_key"))
        self.click_btn.grid(row=1, column=1, pady=3)

        row(2, "Interval (ms):")
        self.interval_var = tk.StringVar(value=str(self.cfg["interval_ms"]))
        entry = tk.Entry(grid, textvariable=self.interval_var, font=FONT,
                         bg=PANEL, fg=ACCENT, insertbackground=ACCENT,
                         relief="flat", highlightthickness=1,
                         highlightbackground="#30363d", highlightcolor=ACCENT,
                         width=23, justify="center")
        entry.grid(row=2, column=1, pady=3)
        entry.bind("<Return>", lambda _e: self.apply_interval())
        entry.bind("<FocusOut>", lambda _e: self.apply_interval())

        self.cps_label = tk.Label(grid, text="", font=FONT, bg=BG, fg="#8b949e")
        self.cps_label.grid(row=3, column=1, sticky="e")

        self.info = tk.Label(r, text="", font=FONT, bg=BG, fg="#8b949e",
                             anchor="w", justify="left", wraplength=330)
        self.info.pack(fill="x", padx=12, pady=(2, 10))

        self.refresh_labels()

    def refresh_labels(self):
        b = self.backend
        self.hotkey_btn.config(text=key_name(b.hotkey), fg=FG)
        self.click_btn.config(text=key_name(b.click_key), fg=FG)
        ms = int(self.cfg["interval_ms"])
        self.cps_label.config(text=f"= {1000 / ms:.1f} clicks/sec")

    def set_info(self, text, color="#8b949e"):
        self.info.config(text=text, fg=color)

    def begin_capture(self, target):
        b = self.backend
        with b.lock:
            b.running = False
            b.capturing = target
        self.show_running(False)
        btn = self.hotkey_btn if target == "hotkey" else self.click_btn
        btn.config(text="press any key/button...", fg=YELLOW)
        self.set_info("Press the key or mouse button you want to use.", YELLOW)

    def finish_capture(self, target, code):
        b = self.backend
        other = b.click_key if target == "hotkey" else b.hotkey
        if code == other:
            self.set_info("Start/Stop key and click key must be different.", RED)
        else:
            if target == "hotkey":
                b.hotkey = code
            else:
                with b.lock:
                    b.click_key = code
            self.cfg[target] = code
            save_config(self.cfg)
            self.set_info(f"Set to {key_name(code)}.", ACCENT)
        self.refresh_labels()

    def apply_interval(self):
        text = self.interval_var.get().strip()
        try:
            ms = int(float(text))
            if ms < 1:
                raise ValueError
        except ValueError:
            self.set_info("Interval must be a whole number of ms (1 or more).", RED)
            self.interval_var.set(str(self.cfg["interval_ms"]))
            return
        self.interval_var.set(str(ms))
        with self.backend.lock:
            self.backend.interval = ms / 1000.0
        if ms != self.cfg["interval_ms"]:
            self.cfg["interval_ms"] = ms
            save_config(self.cfg)
            self.set_info(f"Interval set to {ms} ms.", ACCENT)
        self.refresh_labels()

    def show_running(self, running):
        if running:
            self.status.config(text="[ CLICKING ]", fg=ACCENT)
        else:
            self.status.config(text="[ STOPPED ]", fg=RED)

    def poll_events(self):
        try:
            while True:
                msg = self.events.get_nowait()
                if msg[0] == "running":
                    self.show_running(msg[1])
                elif msg[0] == "captured":
                    self.finish_capture(msg[1], msg[2])
                elif msg[0] == "devices":
                    _, count, denied = msg
                    if count == 0 and denied:
                        self.set_info(
                            "No permission to read keyboard/mouse, so the "
                            "Start/Stop key won't work. Run: sudo usermod -aG "
                            "input $USER  then log out and back in.", RED)
                    elif not self.info.cget("text") or "permission" in self.info.cget("text"):
                        self.set_info(
                            f"Press {key_name(self.backend.hotkey)} to start/stop.")
        except queue.Empty:
            pass
        self.root.after(30, self.poll_events)

    def on_close(self):
        self.backend.close()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
