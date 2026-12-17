# TextMacro

A small text expander for Linux. Type a trigger such as `;email`, then
**Space** or **Tab**, and the trigger is replaced with its snippet.

- Snippets live in `snippets.json` and can span several lines.
- `{date}` inserts today's date.
- A tray icon offers Pause/Resume, Reload snippets, Open snippets.json and Quit.
- A trigger in the middle of a word is left alone: `abc;gg` does not expand.
- Works on X11 and, through a fallback, on Wayland (see [Wayland](#wayland)).

## Files

| File               | What it is                                                     |
| ------------------ | -------------------------------------------------------------- |
| `expander.py`      | The app. Start reading at the docstring at the top.            |
| `snippets.json`    | Your triggers and snippets.                                    |
| `run.sh`           | Starts the app; on first run it sets up `venv/` for you.       |
| `requirements.txt` | The pip dependencies (`run.sh` installs them).                 |

## Setup (Ubuntu)

1. Install the apt packages:

   ```bash
   sudo apt install python3-venv python3-gi gir1.2-ayatanaappindicator3-0.1 wl-clipboard
   ```

   | Package                           | Why                                                    |
   | --------------------------------- | ------------------------------------------------------ |
   | `python3-venv`                    | to create the virtual environment                      |
   | `python3-gi`                      | the tray icon talks to GNOME through it                |
   | `gir1.2-ayatanaappindicator3-0.1` | the tray icon itself (without it: no icon, app still runs) |
   | `wl-clipboard`                    | Wayland only: lets snippets be pasted (see below)      |

   `xdotool` is **not** needed: pynput types on X11 by itself.

2. Wayland only: your user must be in the `input` group, which lets the app
   read keyboards and create a virtual keyboard. Check with `groups`. If
   `input` is missing:

   ```bash
   sudo usermod -aG input $USER    # then log out and back in
   ```

3. Start it:

   ```bash
   ./run.sh
   ```

   The first run creates `venv/` (with `--system-site-packages`, so it can use
   `python3-gi` from apt) and installs the pip dependencies:

   | pip package | Why                                              |
   | ----------- | ------------------------------------------------ |
   | `pynput`    | global keyboard and mouse access on X11          |
   | `pystray`   | the tray icon                                    |
   | `Pillow`    | draws the tray icon                              |
   | `evdev`     | Wayland fallback (installed along with pynput)   |

   On GNOME the icon shows in the top bar through the *Ubuntu AppIndicators*
   extension, which Ubuntu enables by default.

### Start automatically at login

Create `~/.config/autostart/textmacro.desktop`, with your own path:

```ini
[Desktop Entry]
Type=Application
Name=TextMacro
Exec=/full/path/to/TextMacro/run.sh
X-GNOME-Autostart-enabled=true
```

## Snippets

`snippets.json` maps each trigger to its snippet:

```json
{
  ";email": "myemail@example.com",
  ";gg": "Good game, well played!",
  ";date": "{date}",
  ";datehr": "{date:%d.%m.%Y.}",
  ";sig": ["Best regards,", "Fran", "Sent on {date}"],
  ";addr": "Street 1\nCity 10000\nCountry"
}
```

- **Multi-line**: write `\n` inside the text, or give a list of lines (`;sig`).
- **Dates**: `{date}` gives `2026-12-17`. Add a
  [strftime format](https://strftime.org) for another style: `{date:%d.%m.%Y}`.
- Triggers cannot contain spaces. Starting them with a symbol such as `;`
  keeps them from firing by accident.
- After editing the file, choose **Reload snippets** in the tray menu. If the
  JSON is broken, the old snippets stay active and the error is printed in
  the terminal.

**Space or Tab?** After **Space** the snippet is followed by a space, as you'd
expect when typing. **Tab** expands with no trailing space. In a form, Tab
also moves to the next field before the app can react. Use Space there.

## How it works

```
keys ──► KeyListener ──► Expander ──► TypedBuffer (last 64 keys)
                            │   on Space/Tab: does the buffer end with a trigger?
                            ▼
                         Typer: Backspace × (trigger + 1), then insert the snippet
```

The buffer is cleared on Enter, arrow keys, mouse clicks and shortcuts such as
Ctrl+V, because the text cursor may have moved.

## Wayland

Wayland is built so that apps **cannot** see other apps' keystrokes or type
into other windows. That is a security feature, and it breaks pynput:

- On Wayland, pynput only sees and types into **XWayland** apps (older X11
  apps). Native Wayland apps, such as GNOME's own apps and most browsers on
  Ubuntu, get nothing.
- `xdotool` has the same limitation. `wtype` does not work on GNOME.

**The fallback** (chosen automatically when `XDG_SESSION_TYPE=wayland`) goes
below the display server, to the Linux kernel:

- **Reading keys**: the `evdev` library reads `/dev/input/event*` directly,
  for every app. This needs the `input` group.
- **Erasing the trigger**: Backspace is sent through a virtual keyboard
  created with `/dev/uinput`.
- **Inserting the snippet**: the snippet is copied to the clipboard with
  `wl-copy`, then the virtual keyboard presses **Ctrl+V**. Your previous
  clipboard text is put back afterwards (images on the clipboard are lost).

Things to know about the fallback:

- **Keyboard layouts.** The kernel reports physical keys, not characters, so
  the app has its own tables for `us` and `hr` and reads your GNOME layouts
  at start-up. A trigger matches if it fits **either** layout, so `;gg`
  expands whether `;` came from the US `;` key or Croatian Shift+`,`. To add
  a layout, add it to `Keymap.LAYOUTS` in `expander.py`, or pass
  `--layouts us,hr` yourself.
- **Terminals** paste with Ctrl+Shift+V, so Ctrl+V does nothing there. Start
  with `./run.sh --paste-keys ctrl+shift+v` if you mostly expand in a
  terminal. That works in browsers too, but not in every app.
- **Without wl-clipboard** the app types the snippet key by key instead
  (`--insert type`). That uses the *first* layout (`us`) and is wrong while
  `hr` is active. Characters such as `č` are skipped.
- **Security.** Being in the `input` group means any program you run can
  read your keystrokes, passwords included. That is the price of a
  system-wide expander on Wayland. If you don't want it, use the
  [X11 alternative](#x11-alternative) below.

### X11 alternative

On the Ubuntu login screen, click the gear icon and choose
**Ubuntu on Xorg**. There the app uses pynput, types any character directly
and needs neither the `input` group nor `wl-clipboard`.

## Options

```
./run.sh --help
  --backend {auto,x11,evdev}   force a backend (default: by session type)
  --layouts us,hr              evdev: layouts to recognise (default: from GNOME)
  --insert {auto,paste,type}   evdev: paste through the clipboard, or type keys
  --paste-keys ctrl+v          evdev: paste shortcut (ctrl+shift+v, shift+insert)
  --snippets PATH              another snippets file
  --no-tray                    no tray icon; Ctrl+C quits
```

## Troubleshooting

- **Nothing expands**: start from a terminal with `./run.sh` and watch the
  output. It lists the devices it listens on and prints `Expanded ';gg'` on
  each expansion.
- **No tray icon**: install `gir1.2-ayatanaappindicator3-0.1`, and check that
  the *Ubuntu AppIndicators* extension is on (Extensions app).
- **A letter stays behind or one too many is erased**: something typed
  during the expansion, or the app was slow. Type a little slower right
  after the trigger.
- **The buffer resets unexpectedly**: clicks from other virtual devices (such
  as an autoclicker) reset it too. That is by design.
