# Autoclicker

A small autoclicker for Linux with a dark, terminal-style window, written in Python.

```
> AUTOCLICKER
┌──────────────────────────────────┐
│           [ STOPPED ]            │
└──────────────────────────────────┘
Start/Stop key:   [ F6              ]
Key to click:     [ Left Click      ]
Interval (ms):    [ 100             ]
                     = 10.0 clicks/sec
Press F6 to start/stop.
```

## Features

1. **Pick any key or mouse button.** Click one of the two buttons in the window, then press the key or mouse button you want:
   - **Start/Stop key**: the hotkey that turns clicking on and off. It works even when the window isn't focused. The default is `F6`.
   - **Key to click**: what the autoclicker presses over and over. This can be any mouse button (left, right, middle, side buttons) or any keyboard key. The default is `Left Click`.
   - The two can't be the same key.
2. **Click speed in milliseconds.** Type the delay between clicks in the *Interval (ms)* box and press Enter (or click somewhere else). The window shows the matching clicks per second. The minimum is 1 ms.

Your settings are saved in `config.json` and loaded the next time the app starts.

## Setup (one time)

```bash
# 1. The window uses tkinter, which Ubuntu ships as a separate package
sudo apt install python3-tk

# 2. Let your user read the keyboard/mouse so the Start/Stop hotkey works
sudo usermod -aG input $USER
#    then LOG OUT and log back in (or reboot)

# 3. Optional: add "Autoclicker" to your app menu
./install_launcher.sh
```

The `venv/` folder already has the `evdev` library installed. If you ever need to recreate it:

```bash
python3 -m venv venv && venv/bin/pip install evdev
```

## Running

- From the app menu: search for **Autoclicker** (after running `install_launcher.sh`).
- From a terminal: `./run.sh`

Close the window to stop the app. Clicking stops as soon as the window closes.

## How it works / what I did

- **Why not `pynput` or `pyautogui`?** This PC runs Ubuntu with **Wayland**. For security, Wayland blocks programs from watching global keyboard input or faking clicks through the display server, so those libraries don't work here. This app works one level lower, through the **Linux kernel input system**, using the `evdev` library:
  - **Sending clicks:** the app creates two virtual devices through `/dev/uinput`, a *virtual mouse* and a *virtual keyboard*. To the desktop, the clicks look like they come from real hardware, so they work in any app or game on both Wayland and X11.
  - **Detecting the hotkey:** a background thread reads every keyboard/mouse in `/dev/input/event*`. That's why your user needs to be in the `input` group. It rescans every few seconds, so devices you plug in later are picked up. It ignores its own virtual devices so it never reacts to its own clicks.
  - **Choosing a key:** "press any key/button..." uses the same listener, so it can capture keys the window itself never sees, such as mouse side buttons or keys pressed while another window has focus.
- **Click timing:** a separate thread presses the key, holds it for a very short moment (up to 10 ms, so games register it), releases it, and then waits until the next scheduled time. It schedules against a fixed timeline instead of just sleeping, so the speed stays accurate over time.
- **GUI:** built with `tkinter` and styled like a dark terminal (monospace font, green and red status). The background threads send messages to the window through a queue, so the GUI stays thread-safe.
- The older `../autoclicker.py` (a command-line F6 clicker) was left untouched. This app is a new, separate version of it.

## Files

| File | Purpose |
|---|---|
| `autoclicker.py` | The app (GUI + input backend) |
| `run.sh` | Starts the app using the local `venv` |
| `install_launcher.sh` | Adds an "Autoclicker" entry to your app menu |
| `config.json` | Your saved settings (created automatically) |
| `venv/` | Python virtual environment with `evdev` |

## Troubleshooting

- **"No module named tkinter"**: run `sudo apt install python3-tk`.
- **Red message "No permission to read keyboard/mouse"**: you're not in the `input` group yet, or you haven't logged out and back in since adding yourself.
- **"Can't open /dev/uinput"**: same fix: join the `input` group and log in again.
- **Clicking too fast for an app/game**: raise the interval. Many apps ignore clicks faster than about 10–20 ms.
