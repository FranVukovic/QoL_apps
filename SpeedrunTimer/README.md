# Speedrun Timer

A small always-on-top timer window. It goes see-through when you hover over it.

## Run it
```bash
python3 speedrun_timer.py
```

## Using it
- **Drag** the window to move it. **Right-click** it (or click ≡) to open the menu.
- Menu: Split / Pause / Undo / Finish / Reset, switch game, **Games, splits & history…**, **Settings…**, move to a corner.
- Each split shows under the timer as `name  ±difference  mm:ss`. Green = ahead of your PB, red = behind, gold time = your best ever for that split.
- With split names set, the last split finishes the run automatically. Without names, use Finish.
- Every run (finished or reset) is saved per game in `data.json`.

## Global hotkeys (work while you're in the game)
```bash
python3 install.py
```
Adds GNOME shortcuts (default Ctrl+Alt+S split, P pause, Z undo, F finish, R reset) and an app-menu entry.
Edit `KEYS` at the top of `install.py` to change them, then run it again. `python3 install.py --uninstall` removes them.

You can also control a running timer from any script: `python3 speedrun_timer.py split` (or pause, undo, finish, reset, show, quit).

`web/` holds the older browser version.
