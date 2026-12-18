#!/usr/bin/env python3
"""
Speedrun Timer - a small always-on-top desktop timer.

Run the app:        python3 speedrun_timer.py
Control it from anywhere (e.g. from a keyboard shortcut):
                    python3 speedrun_timer.py split|pause|undo|finish|reset|show|quit

Mouse:  drag to move, right-click (or the ≡ icon) for the menu.
"""
import copy
import datetime
import json
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
from tkinter import colorchooser, messagebox, simpledialog, ttk
import tkinter.font as tkfont

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(APP_DIR, "data.json")
PORT = 47811
COMMANDS = ("split", "pause", "undo", "finish", "reset", "show", "quit")
MAX_HISTORY = 300

COLOR_FIELDS = [
    ("bg", "Background"), ("border", "Border"), ("text", "Text"), ("dim", "Dim text"),
    ("timer_idle", "Timer (idle)"), ("timer_running", "Timer (running)"),
    ("timer_paused", "Timer (paused)"), ("timer_finished", "Timer (finished)"),
    ("ahead", "Ahead of PB"), ("behind", "Behind PB"), ("gold", "Best segment"),
]

THEMES = {
    "Midnight": {"bg": "#101218", "border": "#2a2e3a", "text": "#e6e6e6", "dim": "#7a7f8c",
                 "timer_idle": "#e6e6e6", "timer_running": "#3ddc84", "timer_paused": "#f5c542",
                 "timer_finished": "#4fc3f7", "ahead": "#3ddc84", "behind": "#ff5c5c", "gold": "#ffd700"},
    "Neon": {"bg": "#07000f", "border": "#ff2bd6", "text": "#f0e6ff", "dim": "#8a6fa8",
             "timer_idle": "#f0e6ff", "timer_running": "#00f5ff", "timer_paused": "#ff2bd6",
             "timer_finished": "#b6ff00", "ahead": "#00f5ff", "behind": "#ff3366", "gold": "#fff200"},
    "Light": {"bg": "#f4f5f8", "border": "#c9ccd6", "text": "#1d1f27", "dim": "#80848f",
              "timer_idle": "#1d1f27", "timer_running": "#14a44d", "timer_paused": "#d08a00",
              "timer_finished": "#1976d2", "ahead": "#14a44d", "behind": "#d32f2f", "gold": "#c99700"},
    "Retro": {"bg": "#0a140a", "border": "#33cc33", "text": "#9cff9c", "dim": "#4f8f4f",
              "timer_idle": "#9cff9c", "timer_running": "#33ff33", "timer_paused": "#ffcc00",
              "timer_finished": "#66ffff", "ahead": "#33ff33", "behind": "#ff4444", "gold": "#ffee55"},
    "Ocean": {"bg": "#0b1d2a", "border": "#20b2aa", "text": "#dff3ff", "dim": "#6b8fa3",
              "timer_idle": "#dff3ff", "timer_running": "#4dd0e1", "timer_paused": "#ffb74d",
              "timer_finished": "#81c784", "ahead": "#4dd0e1", "behind": "#ef5350", "gold": "#ffe082"},
    "Blood": {"bg": "#120000", "border": "#d10000", "text": "#ffdede", "dim": "#a06060",
              "timer_idle": "#ffdede", "timer_running": "#ff3b3b", "timer_paused": "#ffa000",
              "timer_finished": "#ffffff", "ahead": "#66ff66", "behind": "#ff3b3b", "gold": "#ffd700"},
}

DEFAULT_SETTINGS = {
    **THEMES["Midnight"],
    "font": "DejaVu Sans Mono",
    "timer_size": 34,
    "text_size": 11,
    "width": 270,
    "opacity": 1.0,
    "hover_opacity": 0.25,
    "corner": "top-right",   # top-left | top-right | custom
    "x": 0, "y": 0,
    "margin": 12,
    "show_buttons": True,
}


def new_game(names=None):
    return {"splits": names or [], "pb": None, "best_segments": [], "attempts": 0, "runs": []}


def fmt(ms, signed=False):
    """Format milliseconds as mm:ss (minutes keep counting past 60)."""
    if ms is None:
        return "--:--"
    sign = "-" if ms < 0 else ("+" if signed else "")
    secs = int(abs(ms) // 1000)
    return f"{sign}{secs // 60:02d}:{secs % 60:02d}"


def now_ms():
    return time.monotonic() * 1000


# --------------------------------------------------------------------------- data
def load_data():
    data = {}
    try:
        with open(DATA_FILE) as f:
            data = json.load(f)
    except (OSError, ValueError):
        pass
    data.setdefault("games", {})
    if not data["games"]:
        data["games"]["My Game"] = new_game()
    if data.get("current_game") not in data["games"]:
        data["current_game"] = next(iter(data["games"]))
    data["settings"] = {**DEFAULT_SETTINGS, **data.get("settings", {})}
    return data


def save_data(data):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, DATA_FILE)


# --------------------------------------------------------------------------- remote control
def send_command(cmd):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto(cmd.encode(), ("127.0.0.1", PORT))
    s.close()


def start_listener(q):
    """Bind the control socket. Returns False if another instance already has it."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("127.0.0.1", PORT))
    except OSError:
        return False

    def loop():
        while True:
            msg, _ = sock.recvfrom(64)
            q.put(msg.decode(errors="ignore").strip())

    threading.Thread(target=loop, daemon=True).start()
    return True


# --------------------------------------------------------------------------- app
class App:
    def __init__(self, cmd_queue):
        self.q = cmd_queue
        self.data = load_data()
        self.s = self.data["settings"]
        self.reset_state()

        self.root = tk.Tk()
        self.root.title("Speedrun Timer")
        self.root.overrideredirect(True)          # no title bar
        self.root.attributes("-topmost", True)    # always on top
        self.hovered = False
        self.hover_gen = 0
        self.closed = False
        self.drag = None
        self.editor = None
        self.settings_win = None

        self.root.bind_all("<Button-3>", self.on_right_click)
        for key, fn in (("<space>", self.split), ("p", self.pause), ("<BackSpace>", self.undo),
                        ("f", self.finish), ("r", self.reset)):
            self.root.bind(key, lambda e, fn=fn: fn())

        self.build_ui()
        self.tick()
        self.keep_on_top()

    # ----- state -----
    def reset_state(self):
        self.status = "idle"     # idle | running | paused | finished
        self.start = 0.0
        self.paused_at = 0.0
        self.splits = []         # dicts: name, total, seg, gold, prev_best
        self.new_pb = False
        self.prev_pb = None
        self.saved_run = False

    @property
    def game_name(self):
        return self.data["current_game"]

    @property
    def game(self):
        return self.data["games"][self.game_name]

    def elapsed(self):
        if self.status == "running":
            return now_ms() - self.start
        if self.status == "paused":
            return self.paused_at - self.start
        if self.status == "finished":
            return self.splits[-1]["total"]
        return 0

    def save(self):
        save_data(self.data)

    # ----- actions -----
    def split(self):
        g = self.game
        if self.status == "idle":
            self.status = "running"
            self.start = now_ms()
            g["attempts"] = g.get("attempts", 0) + 1
            self.save()
        elif self.status == "paused":
            self.pause()
            return
        elif self.status == "running":
            self.record_split(now_ms())
            if g["splits"] and len(self.splits) >= len(g["splits"]):
                self.end_run()
        self.refresh()

    def record_split(self, t):
        g = self.game
        total = t - self.start
        prev = self.splits[-1]["total"] if self.splits else 0
        seg = total - prev
        i = len(self.splits)
        best_list = g["best_segments"]
        while len(best_list) <= i:
            best_list.append(None)
        best = best_list[i]
        gold = best is None or seg < best
        if gold:
            best_list[i] = seg
        name = g["splits"][i] if i < len(g["splits"]) else f"Split {i + 1}"
        self.splits.append({"name": name, "total": total, "seg": seg, "gold": gold, "prev_best": best})

    def end_run(self):
        g = self.game
        self.status = "finished"
        totals = [s["total"] for s in self.splits]
        complete = not g["splits"] or len(self.splits) == len(g["splits"])
        if complete and (not g["pb"] or totals[-1] < g["pb"][-1]):
            self.prev_pb = g["pb"]
            g["pb"] = totals
            self.new_pb = True
        self.store_run(finished=True)
        self.save()

    def store_run(self, finished):
        if not self.splits:
            return
        self.game["runs"].append({
            "date": datetime.datetime.now().isoformat(timespec="seconds"),
            "finished": finished,
            "total": self.splits[-1]["total"],
            "splits": [{"name": s["name"], "time": s["total"]} for s in self.splits],
        })
        del self.game["runs"][:-MAX_HISTORY]
        self.saved_run = True

    def pause(self):
        if self.status == "running":
            self.status = "paused"
            self.paused_at = now_ms()
        elif self.status == "paused":
            self.start += now_ms() - self.paused_at
            self.status = "running"
        self.refresh()

    def undo(self):
        if not self.splits or self.status == "idle":
            return
        g = self.game
        if self.status == "finished":
            if self.saved_run and g["runs"]:
                g["runs"].pop()
            self.saved_run = False
            if self.new_pb:
                g["pb"] = self.prev_pb
                self.new_pb = False
            self.status = "paused"
            self.paused_at = self.start + self.splits[-1]["total"]
        removed = self.splits.pop()
        if removed["gold"]:
            g["best_segments"][len(self.splits)] = removed["prev_best"]
        self.save()
        self.refresh()

    def finish(self):
        if self.status == "running":
            self.record_split(now_ms())
        elif self.status == "paused":
            self.record_split(self.paused_at)
        else:
            return
        self.end_run()
        self.refresh()

    def reset(self):
        if self.status in ("running", "paused"):
            self.store_run(finished=False)   # unfinished runs are kept in history too
        self.save()
        self.reset_state()
        self.refresh()

    def switch_game(self, name):
        if name == self.game_name:
            return
        if self.status in ("running", "paused"):
            if not messagebox.askyesno("Switch game", "A run is in progress. Reset it and switch?"):
                return
        self.reset()
        self.data["current_game"] = name
        self.save()
        self.refresh()

    # ----- UI -----
    def font(self, size, bold=False):
        return (self.s["font"], size, "bold" if bold else "normal")

    def build_ui(self):
        s = self.s
        if hasattr(self, "frame"):
            self.frame.destroy()
        self.root.configure(bg=s["border"])
        self.frame = f = tk.Frame(self.root, bg=s["bg"], padx=10, pady=6)
        f.pack(fill="both", expand=True, padx=1, pady=1)

        head = tk.Frame(f, bg=s["bg"])
        head.pack(fill="x")
        self.title_lbl = tk.Label(head, bg=s["bg"], fg=s["dim"], font=self.font(s["text_size"] - 1, True), anchor="w")
        self.title_lbl.pack(side="left", fill="x", expand=True)
        menu_btn = tk.Label(head, text="≡", bg=s["bg"], fg=s["dim"], font=self.font(s["text_size"] + 3), cursor="hand2")
        menu_btn.pack(side="right")
        menu_btn.bind("<Button-1>", lambda e: self.show_menu(e.x_root, e.y_root))
        edit_btn = tk.Label(head, text="✎ Splits", bg=s["bg"], fg=s["dim"], font=self.font(s["text_size"] - 1),
                            cursor="hand2", padx=6)
        edit_btn.pack(side="right")
        edit_btn.bind("<Button-1>", lambda e: self.open_editor())
        self.title_lbl.bind("<Double-Button-1>", lambda e: self.open_editor())

        self.timer_lbl = tk.Label(f, text="00:00", bg=s["bg"], font=self.font(s["timer_size"], True))
        self.timer_lbl.pack(fill="x")

        self.rows = tk.Frame(f, bg=s["bg"])
        self.rows.pack(fill="x")
        self.rows.columnconfigure(0, weight=1)

        self.footer = tk.Label(f, bg=s["bg"], fg=s["dim"], font=self.font(s["text_size"] - 2), anchor="w")
        self.footer.pack(fill="x", pady=(4, 0))

        if s["show_buttons"]:
            bar = tk.Frame(f, bg=s["bg"])
            bar.pack(fill="x", pady=(4, 0))
            for text, fn, tip in (("▶", self.split, "Start/Split"), ("⏸", self.pause, "Pause"),
                                  ("↶", self.undo, "Undo"), ("⏹", self.finish, "Finish"),
                                  ("⟲", self.reset, "Reset")):
                b = tk.Label(bar, text=text, bg=s["border"], fg=s["text"], font=self.font(s["text_size"]),
                             width=3, cursor="hand2")
                b.pack(side="left", expand=True, fill="x", padx=1)
                b.bind("<Button-1>", lambda e, fn=fn: fn())

        for w in (f, head, self.title_lbl, self.timer_lbl, self.rows, self.footer):
            self.make_draggable(w)
        self.root.bind("<Enter>", self.on_enter)
        self.root.bind("<Leave>", self.on_leave)
        self.root.after(100, self.apply_alpha)   # alpha only sticks once the window is shown
        self.refresh()

    def make_draggable(self, w):
        w.bind("<ButtonPress-1>", self.drag_start)
        w.bind("<B1-Motion>", self.drag_move)
        w.bind("<ButtonRelease-1>", self.drag_end)

    def drag_start(self, e):
        self.drag = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def drag_move(self, e):
        if self.drag:
            self.root.geometry(f"+{e.x_root - self.drag[0]}+{e.y_root - self.drag[1]}")

    def drag_end(self, e):
        if self.drag:
            self.drag = None
            self.s.update(corner="custom", x=self.root.winfo_x(), y=self.root.winfo_y())
            self.save()

    def apply_alpha(self):
        self.root.attributes("-alpha", self.s["hover_opacity"] if self.hovered else self.s["opacity"])

    def keep_on_top(self):
        self.root.lift()
        self.root.after(1500, self.keep_on_top)

    def on_enter(self, e):
        self.hover_gen += 1
        if not self.hovered:
            self.hovered = True
            self.apply_alpha()

    def on_leave(self, e):
        # Moving between widgets inside the window fires Leave then Enter right away,
        # so only go back to full opacity if no Enter follows shortly.
        # (Pointer coordinates can't be trusted here: on Wayland they go stale at the edge.)
        gen = self.hover_gen
        self.root.after(60, lambda: self.end_hover(gen))

    def end_hover(self, gen):
        if gen == self.hover_gen and self.hovered:
            self.hovered = False
            self.apply_alpha()

    def refresh(self):
        """Rebuild split rows and resize/position the window."""
        s, g = self.s, self.game
        self.title_lbl.config(text=self.game_name)
        for w in self.rows.winfo_children():
            w.destroy()

        pb = g["pb"] or []
        for i, sp in enumerate(self.splits):
            delta_txt, delta_col = "", s["dim"]
            if i < len(pb) and not (self.new_pb and self.status == "finished"):
                d = sp["total"] - pb[i]
                delta_txt, delta_col = fmt(d, signed=True), (s["ahead"] if d < 0 else s["behind"])
            if self.new_pb and i == len(self.splits) - 1:
                delta_txt, delta_col = "PB!", s["gold"]
            self.add_row(i, sp["name"], delta_txt, delta_col, fmt(sp["total"]),
                         s["gold"] if sp["gold"] else s["text"], s["text"])

        # Show the next named split (dimmed) while a run is going
        n = len(self.splits)
        if self.status in ("idle", "running", "paused") and n < len(g["splits"]):
            self.add_row(n, g["splits"][n], "", s["dim"], fmt(pb[n]) if n < len(pb) else "", s["dim"], s["dim"])

        pb_txt = fmt(pb[-1]) if pb else "--:--"
        self.footer.config(text=f"PB {pb_txt}   ·   Attempts {g.get('attempts', 0)}")
        self.place_window()

    def add_row(self, r, name, delta, delta_col, time_txt, time_col, name_col):
        s = self.s
        fnt = self.font(s["text_size"])
        max_chars = max(6, int(s["width"] / (s["text_size"] * 0.75)) - 14)
        if len(name) > max_chars:
            name = name[:max_chars - 1] + "…"
        for col, (txt, colr, anchor) in enumerate(((name, name_col, "w"), (delta, delta_col, "e"),
                                                   (time_txt, time_col, "e"))):
            l = tk.Label(self.rows, text=txt, bg=s["bg"], fg=colr, font=fnt, anchor=anchor)
            l.grid(row=r, column=col, sticky="we", padx=(0 if col == 0 else 6, 0))
            self.make_draggable(l)

    def place_window(self):
        s = self.s
        self.root.update_idletasks()
        w = s["width"]
        h = self.frame.winfo_reqheight() + 2
        sw, m = self.root.winfo_screenwidth(), s["margin"]
        if s["corner"] == "top-left":
            x, y = m, m
        elif s["corner"] == "top-right":
            x, y = sw - w - m, m
        else:
            x, y = s["x"], s["y"]
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def tick(self):
        while not self.q.empty():
            self.handle_command(self.q.get())
            if self.closed:
                return
        s = self.s
        color = s["timer_" + ("idle" if self.status == "idle" else self.status)]
        self.timer_lbl.config(text=fmt(self.elapsed()), fg=color)
        self.root.after(50, self.tick)

    def handle_command(self, cmd):
        actions = {"split": self.split, "pause": self.pause, "undo": self.undo, "finish": self.finish,
                   "reset": self.reset, "quit": self.quit,
                   "show": lambda: (self.root.deiconify(), self.root.lift())}
        if cmd in actions:
            actions[cmd]()

    def quit(self):
        if self.status in ("running", "paused"):
            self.store_run(finished=False)
        self.save()
        self.closed = True
        self.root.destroy()

    # ----- menu -----
    def on_right_click(self, e):
        if e.widget.winfo_toplevel() is self.root:
            self.show_menu(e.x_root, e.y_root)

    def show_menu(self, x, y):
        m = tk.Menu(self.root, tearoff=0)
        st = self.status
        m.add_command(label={"idle": "Start", "paused": "Resume"}.get(st, "Split") + "   (Space)", command=self.split,
                      state="disabled" if st == "finished" else "normal")
        m.add_command(label=("Resume" if st == "paused" else "Pause") + "   (P)", command=self.pause,
                      state="normal" if st in ("running", "paused") else "disabled")
        m.add_command(label="Undo split   (Backspace)", command=self.undo,
                      state="normal" if self.splits else "disabled")
        m.add_command(label="Finish   (F)", command=self.finish,
                      state="normal" if st in ("running", "paused") else "disabled")
        m.add_command(label="Reset   (R)", command=self.reset)
        m.add_separator()
        games = tk.Menu(m, tearoff=0)
        var = tk.StringVar(value=self.game_name)
        for name in sorted(self.data["games"]):
            games.add_radiobutton(label=name, variable=var, value=name, command=lambda n=name: self.switch_game(n))
        m.add_cascade(label="Game", menu=games)
        m.add_command(label="Games, splits & history…", command=self.open_editor)
        m.add_command(label="Settings…", command=self.open_settings)
        pos = tk.Menu(m, tearoff=0)
        for c in ("top-left", "top-right"):
            pos.add_command(label=c.replace("-", " ").title(), command=lambda c=c: self.set_corner(c))
        m.add_cascade(label="Move to corner", menu=pos)
        m.add_separator()
        m.add_command(label="Quit", command=self.quit)
        m.tk_popup(x, y)

    def set_corner(self, c):
        self.s["corner"] = c
        self.save()
        self.place_window()

    # ----- games / splits editor -----
    def open_editor(self):
        if self.editor and self.editor.winfo_exists():
            self.editor.lift()
            return
        self.editor = win = tk.Toplevel(self.root)
        win.title("Games, splits & history")
        win.geometry("560x520")
        win.attributes("-topmost", True)

        top = ttk.Frame(win, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="Game:").pack(side="left")
        game_var = tk.StringVar(value=self.game_name)
        combo = ttk.Combobox(top, textvariable=game_var, state="readonly", width=24)
        combo.pack(side="left", padx=6)

        body = ttk.Frame(win, padding=(10, 0))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text="Split names (one per line):").pack(anchor="w")
        names_txt = tk.Text(left, width=24, height=16, undo=True)
        names_txt.pack(fill="both", expand=True, pady=4)
        ttk.Label(left, text="Leave empty for unnamed splits\n(then use Finish to end a run).",
                  foreground="#888").pack(anchor="w")

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(10, 0))
        ttk.Label(right, text="Run history (newest first):").pack(anchor="w")
        hist = tk.Text(right, width=30, height=16, state="disabled")
        hist.pack(fill="both", expand=True, pady=4)

        def load_game(*_):
            g = self.data["games"][game_var.get()]
            names_txt.delete("1.0", "end")
            names_txt.insert("1.0", "\n".join(g["splits"]))
            hist.config(state="normal")
            hist.delete("1.0", "end")
            pb = g["pb"]
            hist.insert("end", f"PB: {fmt(pb[-1]) if pb else '--:--'}   Attempts: {g.get('attempts', 0)}\n\n")
            for run in reversed(g["runs"]):
                date = run["date"].replace("T", " ")[:16]
                mark = "✓" if run["finished"] else "✗ reset"
                hist.insert("end", f"{date}   {fmt(run['total'])}   {mark}\n")
                for sp in run["splits"]:
                    hist.insert("end", f"    {fmt(sp['time'])}  {sp['name']}\n")
                hist.insert("end", "\n")
            hist.config(state="disabled")

        def refresh_combo(select=None):
            combo["values"] = sorted(self.data["games"])
            game_var.set(select or game_var.get())
            load_game()

        def save_splits():
            name = game_var.get()
            g = self.data["games"][name]
            names = [n.strip() for n in names_txt.get("1.0", "end").splitlines() if n.strip()]
            if names != g["splits"] and g["pb"] and len(names) != len(g["splits"]):
                if messagebox.askyesno("Splits changed", "The number of splits changed.\n"
                                       "Clear this game's PB and best segments so comparisons stay correct?",
                                       parent=win):
                    g["pb"], g["best_segments"] = None, []
            g["splits"] = names
            self.save()
            self.refresh()
            load_game()

        def add_game():
            name = simpledialog.askstring("New game", "Game / category name:", parent=win)
            if name and name.strip():
                name = name.strip()
                self.data["games"].setdefault(name, new_game())
                self.save()
                refresh_combo(name)

        def rename_game():
            old = game_var.get()
            name = simpledialog.askstring("Rename game", "New name:", initialvalue=old, parent=win)
            if name and name.strip() and name.strip() not in self.data["games"]:
                self.data["games"][name.strip()] = self.data["games"].pop(old)
                if self.data["current_game"] == old:
                    self.data["current_game"] = name.strip()
                self.save()
                self.refresh()
                refresh_combo(name.strip())

        def delete_game():
            name = game_var.get()
            if len(self.data["games"]) == 1:
                messagebox.showinfo("Delete game", "You need at least one game.", parent=win)
                return
            if messagebox.askyesno("Delete game", f"Delete '{name}' with its PB and history?", parent=win):
                if self.data["current_game"] == name:
                    self.reset()
                del self.data["games"][name]
                if self.data["current_game"] not in self.data["games"]:
                    self.data["current_game"] = next(iter(self.data["games"]))
                self.save()
                self.refresh()
                refresh_combo(self.data["current_game"])

        def clear_pb():
            g = self.data["games"][game_var.get()]
            if messagebox.askyesno("Clear PB", "Clear PB and best segments for this game?", parent=win):
                g["pb"], g["best_segments"] = None, []
                self.save()
                self.refresh()
                load_game()

        def clear_history():
            g = self.data["games"][game_var.get()]
            if messagebox.askyesno("Clear history", "Delete all saved runs for this game?", parent=win):
                g["runs"] = []
                self.save()
                load_game()

        for text, fn in (("New", add_game), ("Rename", rename_game), ("Delete", delete_game)):
            ttk.Button(top, text=text, command=fn).pack(side="left", padx=2)

        bottom = ttk.Frame(win, padding=10)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Save splits", command=save_splits).pack(side="left")
        ttk.Button(bottom, text="Use this game",
                   command=lambda: (self.switch_game(game_var.get()), load_game())).pack(side="left", padx=6)
        ttk.Button(bottom, text="Clear PB", command=clear_pb).pack(side="right")
        ttk.Button(bottom, text="Clear history", command=clear_history).pack(side="right", padx=6)

        combo.bind("<<ComboboxSelected>>", load_game)
        refresh_combo(self.game_name)

    # ----- settings -----
    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        self.settings_win = win = tk.Toplevel(self.root)
        win.title("Timer settings")
        win.attributes("-topmost", True)
        s = self.s
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)

        def apply():
            self.save()
            self.build_ui()
            draw_swatches()

        ttk.Label(frm, text="Themes", font=("TkDefaultFont", 10, "bold")).grid(row=0, column=0, sticky="w")
        themes = tk.Frame(frm)
        themes.grid(row=1, column=0, columnspan=4, sticky="w", pady=(2, 10))
        for i, (name, colors) in enumerate(THEMES.items()):
            b = tk.Label(themes, text=name, bg=colors["bg"], fg=colors["timer_running"], padx=8, pady=4,
                         highlightthickness=2, highlightbackground=colors["border"], cursor="hand2")
            b.grid(row=0, column=i, padx=2)
            b.bind("<Button-1>", lambda e, c=colors: (s.update(c), apply()))

        ttk.Label(frm, text="Colors (click to change)", font=("TkDefaultFont", 10, "bold")).grid(row=2, column=0, sticky="w")
        swatches = {}
        for i, (key, label) in enumerate(COLOR_FIELDS):
            r, c = 3 + i // 2, (i % 2) * 2
            ttk.Label(frm, text=label).grid(row=r, column=c, sticky="w", pady=2)
            sw = tk.Label(frm, width=5, relief="solid", bd=1, cursor="hand2")
            sw.grid(row=r, column=c + 1, sticky="w", padx=(4, 16))
            swatches[key] = sw

            def pick(e, key=key):
                col = colorchooser.askcolor(s[key], parent=win, title=COLOR_FIELDS[[k for k, _ in COLOR_FIELDS].index(key)][1])[1]
                if col:
                    s[key] = col
                    apply()
            sw.bind("<Button-1>", pick)

        def draw_swatches():
            for k, w in swatches.items():
                w.config(bg=s[k])

        row = 4 + len(COLOR_FIELDS) // 2
        ttk.Label(frm, text="Display", font=("TkDefaultFont", 10, "bold")).grid(row=row, column=0, sticky="w", pady=(10, 2))
        row += 1

        families = sorted(f for f in set(tkfont.families()) if not f.startswith("@"))
        font_var = tk.StringVar(value=s["font"])
        ttk.Label(frm, text="Font").grid(row=row, column=0, sticky="w")
        fc = ttk.Combobox(frm, textvariable=font_var, values=families, width=22)
        fc.grid(row=row, column=1, columnspan=3, sticky="w")
        fc.bind("<<ComboboxSelected>>", lambda e: (s.update(font=font_var.get()), apply()))
        row += 1

        def scale(label, key, lo, hi, res=1, cast=int):
            nonlocal row
            ttk.Label(frm, text=label).grid(row=row, column=0, sticky="w")
            var = tk.DoubleVar(value=s[key])
            val_lbl = ttk.Label(frm, text=str(s[key]), width=5)
            val_lbl.grid(row=row, column=3, sticky="w")

            def changed(v):
                v = round(float(v) / res) * res
                s[key] = cast(v) if cast is int else round(v, 2)
                val_lbl.config(text=str(s[key]))
                if key in ("opacity", "hover_opacity"):
                    self.apply_alpha()
                    self.save()
                else:
                    apply()
            ttk.Scale(frm, from_=lo, to=hi, variable=var, command=changed, length=180).grid(
                row=row, column=1, columnspan=2, sticky="w")
            row += 1

        scale("Timer size", "timer_size", 16, 90)
        scale("Text size", "text_size", 8, 24)
        scale("Width", "width", 160, 600, 10)
        scale("Opacity", "opacity", 0.3, 1.0, 0.05, float)
        scale("Opacity on hover", "hover_opacity", 0.05, 1.0, 0.05, float)

        btn_var = tk.BooleanVar(value=s["show_buttons"])
        ttk.Checkbutton(frm, text="Show control buttons", variable=btn_var,
                        command=lambda: (s.update(show_buttons=btn_var.get()), apply())).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(6, 0))
        row += 1

        def reset_settings():
            if messagebox.askyesno("Reset settings", "Restore default look?", parent=win):
                s.clear()
                s.update(copy.deepcopy(DEFAULT_SETTINGS))
                win.destroy()
                self.build_ui()

        ttk.Button(frm, text="Reset to defaults", command=reset_settings).grid(row=row, column=0, sticky="w", pady=(12, 0))
        ttk.Button(frm, text="Close", command=win.destroy).grid(row=row, column=3, sticky="e", pady=(12, 0))
        draw_swatches()

    def run(self):
        self.root.mainloop()


def main():
    if len(sys.argv) > 1:
        cmd = sys.argv[1].lower()
        if cmd not in COMMANDS:
            print(f"Unknown command '{cmd}'. Use one of: {', '.join(COMMANDS)}")
            sys.exit(1)
        send_command(cmd)
        return
    q = queue.Queue()
    if not start_listener(q):
        send_command("show")   # already running
        return
    App(q).run()


if __name__ == "__main__":
    main()
