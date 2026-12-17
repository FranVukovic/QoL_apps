#!/usr/bin/env python3
"""
TextMacro - a small text expander for Linux.

Type a trigger such as ";email" followed by Space or Tab and it is replaced
with the snippet stored for it in snippets.json.

How the pieces fit together
---------------------------
    SnippetStore      loads snippets.json and fills in placeholders like {date}
    TypedBuffer       remembers the last keys you typed, so triggers can be spotted
    Expander          the brain: receives key events, finds triggers, runs expansions

  Reading keys ("listeners") - one of these is used, depending on the backend:
    X11KeyListener    X11 sessions, through pynput
    EvdevKeyListener  Wayland fallback: reads the keyboard devices directly

  Writing text ("typers") - erase the trigger, insert the snippet:
    X11Typer          X11 sessions, through pynput
    UinputTyper       Wayland fallback: a virtual keyboard plus the clipboard

    Keymap            evdev only: which character each physical key types
    TrayApp           the system tray icon and its menu

Run with --help to see the command-line options.
"""

import argparse
import ast
import collections
import datetime
import json
import os
import queue
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time

APP_NAME = "TextMacro"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SNIPPETS = os.path.join(HERE, "snippets.json")

# The name of the virtual keyboard UinputTyper creates. EvdevKeyListener skips
# the device with this name, so it never reads back the keys we type ourselves.
VIRTUAL_KEYBOARD_NAME = "TextMacro virtual keyboard"


def log(message):
    """Print a timestamped message (visible when started from a terminal)."""
    print(f"[{datetime.datetime.now():%H:%M:%S}] {message}", flush=True)


# --------------------------------------------------------------------------- #
#  Snippets                                                                    #
# --------------------------------------------------------------------------- #

class SnippetStore:
    """Loads triggers and their snippets from a JSON file.

    The file is a JSON object: {"trigger": "snippet text", ...}.
    A snippet can also be a list of strings; the items become separate lines.
    """

    # Matches {date} and {date:FORMAT}, e.g. {date:%d.%m.%Y}
    DATE_PLACEHOLDER = re.compile(r"\{date(?::([^}]*))?\}")
    DEFAULT_DATE_FORMAT = "%Y-%m-%d"

    def __init__(self, path):
        self.path = path
        self._snippets = {}
        self._lock = threading.Lock()  # reload() may run while keys arrive
        self.reload()

    def reload(self):
        """(Re)read the file. On error the old snippets are kept. Returns True on success."""
        try:
            with open(self.path, encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError:
            log(f"Snippets file not found: {self.path}")
            return False
        except json.JSONDecodeError as err:
            log(f"snippets.json is not valid JSON (line {err.lineno}, column {err.colno}): {err.msg}")
            return False

        if not isinstance(data, dict):
            log("snippets.json must contain a JSON object: {\"trigger\": \"text\", ...}")
            return False

        snippets = {}
        for trigger, text in data.items():
            if isinstance(text, list):  # ["line 1", "line 2"] -> multi-line snippet
                text = "\n".join(str(line) for line in text)
            if not isinstance(text, str):
                log(f"Skipping {trigger!r}: the snippet must be text or a list of lines")
            elif not trigger or any(ch.isspace() for ch in trigger):
                # Space and Tab end a trigger, so a trigger cannot contain them.
                log(f"Skipping {trigger!r}: triggers cannot be empty or contain spaces")
            else:
                snippets[trigger] = text

        with self._lock:
            self._snippets = snippets
        log(f"Loaded {len(snippets)} snippets from {self.path}")
        return True

    def triggers(self):
        """All triggers, longest first (so ';gg2' wins over ';gg' and 'gg')."""
        with self._lock:
            return sorted(self._snippets, key=len, reverse=True)

    def expand(self, trigger):
        """The snippet for a trigger with its placeholders filled in, or None."""
        with self._lock:
            text = self._snippets.get(trigger)
        if text is None:
            return None
        today = datetime.date.today()
        return self.DATE_PLACEHOLDER.sub(
            lambda match: today.strftime(match.group(1) or self.DEFAULT_DATE_FORMAT), text)


# --------------------------------------------------------------------------- #
#  Remembering what was typed                                                  #
# --------------------------------------------------------------------------- #

class TypedBuffer:
    """The last few keys typed, as text.

    Each key is stored as a tuple of "variants": the character it produced
    under each keyboard layout we consider. On X11 pynput already knows the
    real character, so there is one variant. With evdev we only see physical
    keys, so with layouts us+hr the key left of "M" is stored as (",", ",")
    and Shift+that key as ("<", ";").
    """

    MAX_KEYS = 64  # longer than any sensible trigger

    def __init__(self, variants=1):
        self.variants = variants
        self._keys = collections.deque(maxlen=self.MAX_KEYS)

    def add(self, chars):
        self._keys.append(chars)

    def backspace(self):
        if self._keys:
            self._keys.pop()

    def clear(self):
        self._keys.clear()

    def texts(self):
        """The typed text once per layout variant."""
        return ["".join(key[i] for key in self._keys) for i in range(self.variants)]


# --------------------------------------------------------------------------- #
#  The expander                                                                #
# --------------------------------------------------------------------------- #

class Expander:
    """Receives key events from a listener and expands triggers with a typer.

    Listeners call on_text / on_backspace / on_delimiter / on_reset. Those run
    on the listener's thread and must return quickly, so the actual typing is
    handed to a worker thread through a queue.
    """

    def __init__(self, store, typer, variants=1):
        self.store = store
        self.typer = typer
        self.buffer = TypedBuffer(variants)
        self.paused = False
        # Set while we type. The X11 listener ignores keys meanwhile, because
        # the keys we type ourselves would otherwise land in the buffer.
        self.busy = threading.Event()
        self._lock = threading.Lock()
        self._jobs = queue.Queue()
        threading.Thread(target=self._worker, name="expander", daemon=True).start()

    # ----- events from the listener -----

    def on_text(self, chars):
        """A printable key was typed. chars: one character per layout variant."""
        with self._lock:
            self.buffer.add(chars)

    def on_backspace(self):
        with self._lock:
            self.buffer.backspace()

    def on_reset(self):
        """The cursor may have moved (Enter, arrows, a click, a shortcut...): forget the buffer."""
        with self._lock:
            self.buffer.clear()

    def on_delimiter(self, delimiter):
        """Space or Tab was typed: expand if the text before it ends with a trigger."""
        with self._lock:
            trigger = None if self.paused else self.find_trigger()
            if trigger:
                self.buffer.clear()
            else:
                self.buffer.add((delimiter,) * self.buffer.variants)
        if trigger:
            self._jobs.put((trigger, delimiter))

    def toggle_pause(self):
        with self._lock:
            self.paused = not self.paused
            self.buffer.clear()
        log("Paused" if self.paused else "Resumed")
        return self.paused

    # ----- matching -----

    def find_trigger(self):
        """The longest trigger the buffer ends with, at the start of a word, or None."""
        texts = self.buffer.texts()
        for trigger in self.store.triggers():
            for text in texts:
                start = len(text) - len(trigger)
                if text.endswith(trigger) and self.starts_word(text, start):
                    return trigger
        return None

    @staticmethod
    def starts_word(text, index):
        """True if text[index] is not in the middle of a word.

        "hi ;gg" and ";gg" match the trigger ";gg"; "abc;gg" does not.
        The start of the buffer counts as a word start.
        """
        if index == 0:
            return True
        before = text[index - 1]
        return not (before.isalnum() or before == "_")

    # ----- typing (worker thread) -----

    def _worker(self):
        while True:
            trigger, delimiter = self._jobs.get()
            text = self.store.expand(trigger)
            if text is None:  # snippets were reloaded and the trigger is gone
                continue
            # Space is kept after the snippet, as you would expect when typing.
            # Tab is used up: it means "expand, no trailing space".
            if delimiter == " ":
                text += " "
            self.busy.set()
            try:
                time.sleep(0.02)  # let the Space/Tab reach the app first
                self.typer.delete(len(trigger) + 1)  # the trigger and the Space/Tab
                self.typer.insert(text)
                time.sleep(0.1)   # let our own key events drain before listening again
                log(f"Expanded {trigger!r}")
            except Exception as err:  # never let one failure stop the worker
                log(f"Could not expand {trigger!r}: {err}")
            finally:
                self.busy.clear()


# --------------------------------------------------------------------------- #
#  X11 backend (pynput)                                                        #
# --------------------------------------------------------------------------- #

class X11KeyListener:
    """Listens to global keystrokes and mouse clicks on X11, through pynput."""

    def __init__(self, expander):
        from pynput import keyboard, mouse  # imported here: only needed on X11
        self._keyboard, self._mouse = keyboard, mouse
        self.expander = expander
        Key = keyboard.Key
        # Holding one of these makes a key a shortcut (Ctrl+V...), not typing.
        # Right Alt is left out: on many layouts it is AltGr, used for @, { and so on.
        self.shortcut_mods = {Key.ctrl, Key.ctrl_l, Key.ctrl_r, Key.alt, Key.alt_l,
                              Key.cmd, Key.cmd_l, Key.cmd_r}
        # Keys that change the next character but do not move the cursor.
        self.ignored = {Key.shift, Key.shift_l, Key.shift_r, Key.caps_lock, Key.alt_gr, Key.alt_r}
        self._held = set()
        self._listeners = []

    def start(self):
        self._listeners = [
            self._keyboard.Listener(on_press=self._on_press, on_release=self._on_release),
            self._mouse.Listener(on_click=self._on_click),
        ]
        for listener in self._listeners:
            listener.start()
        log("Listening for keys (X11 / pynput)")

    def stop(self):
        for listener in self._listeners:
            listener.stop()

    # Newer pynput versions pass injected=True for synthetic keys (ours).
    def _on_press(self, key, injected=False):
        if injected or self.expander.busy.is_set():
            return
        Key = self._keyboard.Key
        if key in self.shortcut_mods:
            self._held.add(key)
        elif self._held:                       # Ctrl+something: a shortcut
            self.expander.on_reset()
        elif key == Key.space:
            self.expander.on_delimiter(" ")
        elif key == Key.tab:
            self.expander.on_delimiter("\t")
        elif key == Key.backspace:
            self.expander.on_backspace()
        elif key in self.ignored:
            pass
        elif isinstance(key, self._keyboard.KeyCode) and key.char and key.char.isprintable():
            self.expander.on_text((key.char,))
        else:                                  # Enter, arrows, Home, Esc...
            self.expander.on_reset()

    def _on_release(self, key, injected=False):
        self._held.discard(key)

    def _on_click(self, x, y, button, pressed, injected=False):
        if pressed:  # a click probably moved the text cursor
            self.expander.on_reset()


class X11Typer:
    """Erases and types text on X11, through pynput."""

    def __init__(self):
        from pynput.keyboard import Controller, Key
        self._keyboard = Controller()
        self._backspace = Key.backspace

    def delete(self, count):
        for _ in range(count):
            self._keyboard.tap(self._backspace)
            time.sleep(0.005)

    def insert(self, text):
        # pynput types "\n" as Enter and "\t" as Tab, so multi-line snippets work.
        self._keyboard.type(text)


# --------------------------------------------------------------------------- #
#  Wayland fallback (evdev + uinput)                                           #
# --------------------------------------------------------------------------- #

class Keymap:
    """Which character each physical key types on one keyboard layout.

    evdev reports physical keys ("the key right of L"), not characters, so we
    translate them ourselves. Only US and Croatian tables are included; to
    add a layout, add an entry to LAYOUTS.
    """

    # The four rows of a standard keyboard as evdev key names, left to right.
    ROWS = [
        "GRAVE 1 2 3 4 5 6 7 8 9 0 MINUS EQUAL",
        "Q W E R T Y U I O P LEFTBRACE RIGHTBRACE BACKSLASH",
        "A S D F G H J K L SEMICOLON APOSTROPHE",
        "102ND Z X C V B N M COMMA DOT SLASH",
    ]

    # For each layout: per row (characters without Shift, characters with Shift),
    # then the AltGr (right Alt) characters as {key name: character}.
    LAYOUTS = {
        "us": (
            [("`1234567890-=", "~!@#$%^&*()_+"),
             ("qwertyuiop[]\\", "QWERTYUIOP{}|"),
             ("asdfghjkl;'", "ASDFGHJKL:\""),
             ("\\zxcvbnm,./", "|ZXCVBNM<>?")],
            {},
        ),
        "hr": (
            [("¸1234567890'+", "¨!\"#$%&/()=?*"),
             ("qwertzuiopšđž", "QWERTZUIOPŠĐŽ"),
             ("asdfghjklčć", "ASDFGHJKLČĆ"),
             ("<yxcvbnm,.-", ">YXCVBNM;:_")],
            {"1": "~", "Q": "\\", "W": "|", "E": "€", "F": "[", "G": "]",
             "V": "@", "B": "{", "N": "}", "M": "§"},
        ),
    }

    def __init__(self, name):
        from evdev import ecodes
        self.name = name
        rows, altgr = self.LAYOUTS[name]
        self.keys = {}  # evdev key code -> (normal char, shifted char)
        for key_names, (normal, shifted) in zip(self.ROWS, rows):
            for key_name, low, high in zip(key_names.split(), normal, shifted):
                self.keys[ecodes.ecodes["KEY_" + key_name]] = (low, high)
        self.altgr = {ecodes.ecodes["KEY_" + k]: ch for k, ch in altgr.items()}

    def char(self, code, shift=False, altgr=False, caps=False):
        """The character a key types, or "" if it does not type one."""
        if altgr:
            return self.altgr.get(code, "")
        pair = self.keys.get(code)
        if pair is None:
            return ""
        if caps and pair[0].isalpha():  # Caps Lock only affects letters
            shift = not shift
        return pair[1] if shift else pair[0]

    def keystroke(self, char):
        """The reverse: (code, shift, altgr) that types char, or None."""
        for code, (low, high) in self.keys.items():
            if char == low:
                return code, False, False
            if char == high:
                return code, True, False
        for code, ch in self.altgr.items():
            if char == ch:
                return code, False, True
        return None

    @classmethod
    def detect_layouts(cls):
        """The GNOME input sources we have tables for, e.g. ['us', 'hr']."""
        try:
            out = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.input-sources", "sources"],
                capture_output=True, text=True, timeout=2).stdout
            # out looks like: [('xkb', 'us'), ('xkb', 'hr')]
            names = [layout.split("+")[0] for _kind, layout in ast.literal_eval(out.strip())]
        except Exception:
            names = []
        found = [name for name in dict.fromkeys(names) if name in cls.LAYOUTS]
        return found or ["us"]


class EvdevKeyListener:
    """Reads keystrokes straight from /dev/input (works on Wayland and X11).

    Needs read access to /dev/input/event*: be in the "input" group.
    Runs one thread that waits on all keyboards and mice with select().
    """

    def __init__(self, expander, keymaps):
        import evdev
        from evdev import ecodes
        self._evdev, self.ec = evdev, ecodes
        self.expander = expander
        self.keymaps = keymaps
        ec = ecodes
        self.shift_keys = {ec.KEY_LEFTSHIFT, ec.KEY_RIGHTSHIFT}
        self.shortcut_keys = {ec.KEY_LEFTCTRL, ec.KEY_RIGHTCTRL, ec.KEY_LEFTALT,
                              ec.KEY_LEFTMETA, ec.KEY_RIGHTMETA}
        # Mouse buttons, and touching a touchpad: the cursor may move.
        self.pointer_keys = {ec.BTN_LEFT, ec.BTN_RIGHT, ec.BTN_MIDDLE, ec.BTN_TOUCH}
        self._shift = set()
        self._shortcut = set()
        self._altgr = False
        self._caps = False
        self._stop = threading.Event()

    def start(self):
        devices = self._open_devices()
        threading.Thread(target=self._run, args=(devices,), name="evdev", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _open_devices(self):
        ec = self.ec
        devices = []
        for path in self._evdev.list_devices():
            try:
                device = self._evdev.InputDevice(path)
            except OSError:
                continue
            keys = device.capabilities().get(ec.EV_KEY, [])
            is_keyboard = ec.KEY_A in keys and ec.KEY_SPACE in keys
            is_pointer = ec.BTN_LEFT in keys or ec.BTN_TOUCH in keys
            if device.name != VIRTUAL_KEYBOARD_NAME and (is_keyboard or is_pointer):
                devices.append(device)
            else:
                device.close()
        names = ", ".join(sorted({d.name for d in devices})) or "none"
        log(f"Listening for keys (evdev, layouts: {', '.join(k.name for k in self.keymaps)}) "
            f"on: {names}")
        if not devices:
            log("No input devices readable. Add yourself to the 'input' group "
                "(sudo usermod -aG input $USER) and log out and back in.")
        return devices

    def _run(self, devices):
        by_fd = {device.fd: device for device in devices}
        while by_fd and not self._stop.is_set():
            ready, _, _ = select.select(list(by_fd), [], [], 0.5)
            for fd in ready:
                device = by_fd[fd]
                try:
                    for event in device.read():
                        if event.type == self.ec.EV_KEY:
                            self._handle(event.code, event.value)
                except OSError:  # unplugged
                    log(f"Device gone: {device.name}")
                    del by_fd[fd]

    def _handle(self, code, value):
        """value: 1 = pressed, 2 = held (auto-repeat), 0 = released."""
        ec, expander = self.ec, self.expander
        pressed = value != 0

        # First keep track of modifier keys, pressed or released.
        if code in self.shift_keys:
            (self._shift.add if pressed else self._shift.discard)(code)
            return
        if code == ec.KEY_RIGHTALT:  # AltGr
            self._altgr = pressed
            return
        if code in self.shortcut_keys:
            (self._shortcut.add if pressed else self._shortcut.discard)(code)
            return
        if not pressed:
            return
        if code in self.pointer_keys:
            expander.on_reset()
            return
        if expander.busy.is_set():  # you typed while we were typing; ignore
            return
        if self._shortcut:          # Ctrl+V, Alt+Tab...
            expander.on_reset()
            return

        if code == ec.KEY_CAPSLOCK:
            if value == 1:
                self._caps = not self._caps
        elif code == ec.KEY_SPACE:
            expander.on_delimiter(" ")
        elif code == ec.KEY_TAB:
            expander.on_delimiter("\t")
        elif code == ec.KEY_BACKSPACE:
            expander.on_backspace()
        else:
            shift = bool(self._shift)
            chars = [km.char(code, shift, self._altgr, self._caps) for km in self.keymaps]
            if any(chars):
                # "\0" where a layout has no character: never part of a trigger
                expander.on_text(tuple(ch or "\0" for ch in chars))
            else:                   # Enter, arrows, Home, Esc...
                expander.on_reset()


class UinputTyper:
    """Erases and inserts text on Wayland through a virtual keyboard (/dev/uinput).

    Backspace works on every layout. Inserting text has two modes:
      paste - put the snippet on the clipboard (wl-copy), press the paste
              shortcut, then put your old clipboard text back. Works with any
              layout and any character. Needs the wl-clipboard package.
      type  - press the keys one by one using the first layout's table. Only
              right if that layout is active, and only for characters in it.
    """

    KEY_DELAY = 0.004  # seconds between synthetic key events

    def __init__(self, keymap, insert_mode="paste", paste_keys="ctrl+v"):
        from evdev import UInput, ecodes
        self.ec = ecodes
        self.keymap = keymap
        self.insert_mode = insert_mode
        self.paste_codes = self._parse_keys(paste_keys)
        try:
            self._device = UInput(name=VIRTUAL_KEYBOARD_NAME)
        except OSError as err:
            raise SystemExit(
                f"Cannot create a virtual keyboard ({err}).\n"
                "/dev/uinput must be writable by you; see README.md, 'Wayland'.")
        time.sleep(0.5)  # give the compositor a moment to notice the new keyboard

    def _parse_keys(self, combo):
        """'ctrl+shift+v' -> [KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_V]"""
        aliases = {"ctrl": "LEFTCTRL", "shift": "LEFTSHIFT", "alt": "LEFTALT", "super": "LEFTMETA"}
        codes = []
        for part in combo.lower().split("+"):
            name = "KEY_" + aliases.get(part.strip(), part.strip().upper())
            if name not in self.ec.ecodes:
                raise SystemExit(f"Unknown key {part!r} in --paste-keys {combo!r}")
            codes.append(self.ec.ecodes[name])
        return codes

    def _tap(self, *codes):
        """Press the keys in order, then release them in reverse order."""
        for code in codes:
            self._device.write(self.ec.EV_KEY, code, 1)
            self._device.syn()
            time.sleep(self.KEY_DELAY)
        for code in reversed(codes):
            self._device.write(self.ec.EV_KEY, code, 0)
            self._device.syn()
            time.sleep(self.KEY_DELAY)

    def delete(self, count):
        for _ in range(count):
            self._tap(self.ec.KEY_BACKSPACE)

    def insert(self, text):
        if self.insert_mode == "paste":
            self._paste(text)
        else:
            self._type(text)

    def _type(self, text):
        ec = self.ec
        for char in text:
            if char == " ":
                self._tap(ec.KEY_SPACE)
            elif char == "\n":
                self._tap(ec.KEY_ENTER)
            elif char == "\t":
                self._tap(ec.KEY_TAB)
            else:
                stroke = self.keymap.keystroke(char)
                if stroke is None:
                    log(f"Cannot type {char!r} on layout {self.keymap.name}; skipped (use --insert paste)")
                    continue
                code, shift, altgr = stroke
                mods = ([ec.KEY_LEFTSHIFT] if shift else []) + ([ec.KEY_RIGHTALT] if altgr else [])
                self._tap(*mods, code)

    def _paste(self, text):
        old = self._read_clipboard()
        self._write_clipboard(text)
        time.sleep(0.15)
        self._tap(*self.paste_codes)
        time.sleep(0.3)  # the app reads the clipboard after the shortcut; wait before restoring
        if old is not None:
            self._write_clipboard(old)

    @staticmethod
    def _read_clipboard():
        """The clipboard's text, or None if it is empty or holds no text."""
        try:
            result = subprocess.run(["wl-paste", "--no-newline", "--type", "text"],
                                    capture_output=True, timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None

    @staticmethod
    def _write_clipboard(text):
        # wl-copy keeps running in the background to serve the clipboard, so
        # its output goes to /dev/null: a pipe would make run() wait for it.
        subprocess.run(["wl-copy", "--type", "text/plain"], input=text.encode("utf-8"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=2, check=True)


# --------------------------------------------------------------------------- #
#  Tray icon                                                                   #
# --------------------------------------------------------------------------- #

class TrayApp:
    """System tray icon with Pause/Resume, Reload, Open snippets.json and Quit.

    On GNOME the icon needs the AppIndicator extension (enabled by default on
    Ubuntu) and the gir1.2-ayatanaappindicator3-0.1 package.
    """

    def __init__(self, expander, store, listener):
        import pystray
        self._pystray = pystray
        self.expander, self.store, self.listener = expander, store, listener
        menu = pystray.Menu(
            pystray.MenuItem(lambda item: "Resume" if expander.paused else "Pause",
                             self._toggle_pause),
            pystray.MenuItem("Reload snippets", self._reload),
            pystray.MenuItem("Open snippets.json", self._open_snippets),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )
        self.icon = pystray.Icon(APP_NAME, self.make_image(active=True), APP_NAME, menu)

    def run(self):
        """Blocks until Quit is chosen."""
        self.icon.run()

    @staticmethod
    def make_image(active):
        """Draw the icon: a blue rounded square with a "T" (grey when paused)."""
        from PIL import Image, ImageDraw, ImageFont
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((2, 2, 62, 62), radius=14,
                               fill=(47, 123, 246) if active else (130, 130, 130))
        font = ImageFont.load_default(size=44)
        draw.text((32, 33), "T", fill="white", font=font, anchor="mm")
        return image

    def _toggle_pause(self, icon, item):
        paused = self.expander.toggle_pause()
        icon.icon = self.make_image(active=not paused)
        icon.title = f"{APP_NAME} (paused)" if paused else APP_NAME
        icon.update_menu()

    def _reload(self, icon, item):
        self.store.reload()

    def _open_snippets(self, icon, item):
        subprocess.Popen(["xdg-open", self.store.path])

    def _quit(self, icon, item):
        self.listener.stop()
        icon.stop()


# --------------------------------------------------------------------------- #
#  Start-up                                                                    #
# --------------------------------------------------------------------------- #

def parse_args():
    parser = argparse.ArgumentParser(description=f"{APP_NAME}: a text expander for Linux.")
    parser.add_argument("--snippets", default=DEFAULT_SNIPPETS,
                        help="path to the snippets JSON file (default: snippets.json here)")
    parser.add_argument("--backend", choices=["auto", "x11", "evdev"], default="auto",
                        help="how keys are read and typed. auto: x11 on X11, evdev on Wayland")
    parser.add_argument("--layouts", default="auto",
                        help="evdev only: keyboard layouts to recognise triggers in, "
                             "e.g. us,hr. auto: read them from GNOME settings")
    parser.add_argument("--insert", choices=["auto", "paste", "type"], default="auto",
                        help="evdev only: how snippets are inserted. auto: paste if "
                             "wl-copy is installed, otherwise type")
    parser.add_argument("--paste-keys", default="ctrl+v",
                        help="evdev paste mode: the paste shortcut (e.g. ctrl+shift+v, shift+insert)")
    parser.add_argument("--no-tray", action="store_true", help="run without the tray icon")
    return parser.parse_args()


def choose_backend(requested):
    if requested != "auto":
        return requested
    session = os.environ.get("XDG_SESSION_TYPE", "").lower()
    return "evdev" if session == "wayland" else "x11"


def main():
    args = parse_args()
    # Ctrl+C in the terminal quits at once (the tray's GTK loop would swallow it).
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    store = SnippetStore(args.snippets)
    backend = choose_backend(args.backend)

    if backend == "x11":
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            log("Warning: the x11 backend on Wayland only works in XWayland apps.")
        expander = Expander(store, X11Typer())
        listener = X11KeyListener(expander)
    else:
        names = Keymap.detect_layouts() if args.layouts == "auto" else args.layouts.split(",")
        unknown = [n for n in names if n not in Keymap.LAYOUTS]
        if unknown:
            sys.exit(f"No keymap for {', '.join(unknown)}. Known: {', '.join(Keymap.LAYOUTS)}")
        keymaps = [Keymap(name.strip()) for name in names]
        insert = args.insert
        if insert == "auto":
            insert = "paste" if shutil.which("wl-copy") else "type"
        if insert == "paste" and not shutil.which("wl-copy"):
            sys.exit("--insert paste needs wl-copy: sudo apt install wl-clipboard")
        log(f"Inserting snippets by: {insert}")
        typer = UinputTyper(keymaps[0], insert, args.paste_keys)
        expander = Expander(store, typer, variants=len(keymaps))
        listener = EvdevKeyListener(expander, keymaps)

    listener.start()

    if not args.no_tray:
        try:
            TrayApp(expander, store, listener).run()
            return
        except Exception as err:
            log(f"Tray icon unavailable ({err}); running without it. Ctrl+C quits.")
    log("Running. Press Ctrl+C to quit.")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
