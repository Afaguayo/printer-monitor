"""Printer Monitor: a lightweight real-time dashboard for network printers."""
import json
import queue
import threading
import time
import tkinter as tk
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from poller import Poller

CONFIG = Path(__file__).with_name("printers.json")

BG, CARD, FG, MUTED, TRACK = "#15171c", "#1f232b", "#e8eaed", "#8b929c", "#2c313a"
STATE_COLOR = {"ok": "#34c759", "info": "#4f8cff", "warn": "#ffb020",
               "error": "#ff453a", "offline": "#6b7280"}
INK = [("black", "#b0b4ba"), ("cyan", "#00b7eb"), ("magenta", "#e0218a"),
       ("yellow", "#f5d300"), ("drum", "#9b7bff")]
BAR_W, BAR_H = 150, 8


def load_config():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    cfg.setdefault("interval_seconds", 10)
    cfg.setdefault("community", "public")
    cfg.setdefault("low_supply_pct", 10)
    return cfg


def ink_color(desc):
    d = desc.lower()
    return next((c for k, c in INK if k in d), "#4f8cff")


class Card(tk.Frame):
    def __init__(self, master, printer):
        super().__init__(master, bg=CARD, padx=14, pady=12)
        self.strip = tk.Frame(self, bg=STATE_COLOR["offline"], height=4)
        self.strip.pack(fill="x", pady=(0, 10))
        tk.Label(self, text=printer["name"], bg=CARD, fg=FG,
                 font=("Segoe UI Semibold", 13), anchor="w").pack(fill="x")
        link = tk.Label(self, text=printer["ip"], bg=CARD, fg="#4f8cff", cursor="hand2",
                        font=("Segoe UI", 9, "underline"), anchor="w")
        link.pack(fill="x")
        link.bind("<Button-1>", lambda _e: webbrowser.open(f"http://{printer['ip']}"))
        self.model = self._label(MUTED, 8)
        self.headline = tk.Label(self, bg=CARD, fg=FG, font=("Segoe UI Semibold", 11), anchor="w")
        self.headline.pack(fill="x", pady=(8, 0))
        self.issues = self._label(STATE_COLOR["warn"], 9)
        self.display = self._label(MUTED, 9)
        self.supplies = tk.Frame(self, bg=CARD)
        self.supplies.pack(fill="x", pady=(8, 4))
        self.rows = []
        self.footer = self._label(MUTED, 8)
        self._last = None

    def _label(self, fg, size):
        lbl = tk.Label(self, bg=CARD, fg=fg, font=("Segoe UI", size), anchor="w",
                       justify="left", wraplength=280)
        lbl.pack(fill="x")
        return lbl

    def _build_rows(self, n):
        for w in self.supplies.winfo_children():
            w.destroy()
        self.rows = []
        for r in range(n):
            name = tk.Label(self.supplies, bg=CARD, fg=FG, font=("Segoe UI", 8), anchor="w")
            name.grid(row=r * 2, column=0, columnspan=2, sticky="w")
            bar = tk.Canvas(self.supplies, width=BAR_W, height=BAR_H, bg=TRACK,
                            highlightthickness=0)
            bar.grid(row=r * 2 + 1, column=0, sticky="w", pady=(0, 4))
            fill = bar.create_rectangle(0, 0, 0, BAR_H, width=0)
            pct = tk.Label(self.supplies, bg=CARD, fg=MUTED, font=("Segoe UI", 8), width=6, anchor="e")
            pct.grid(row=r * 2 + 1, column=1, sticky="e", padx=(6, 0))
            self.rows.append((name, bar, fill, pct))

    def update_status(self, st):
        key = (st.state, st.headline, st.model, tuple(st.errors), tuple(st.supplies), st.display)
        color = STATE_COLOR[st.state]
        stamp = time.strftime("%H:%M:%S", time.localtime(st.updated))
        up = f"up {st.uptime} · " if st.uptime else ""
        self.footer.config(text=f"{up}{st.latency_ms} ms · updated {stamp}")
        if key == self._last:
            return
        self._last = key
        self.strip.config(bg=color)
        self.headline.config(text=st.headline, fg=color if st.state != "ok" else FG)
        self.model.config(text=st.model)
        self.issues.config(text="\n".join("• " + e for e in st.errors),
                           fg=STATE_COLOR["error" if st.state == "error" else "warn"])
        self.display.config(text=f"Panel: {st.display}" if st.display else "")
        if len(self.rows) != len(st.supplies):
            self._build_rows(len(st.supplies))
        for (name, bar, fill, pct_lbl), (desc, pct) in zip(self.rows, st.supplies):
            name.config(text=desc)
            if pct == -3:
                width, text, c = BAR_W, "OK", MUTED
            elif pct is None:
                width, text, c = 0, "?", MUTED
            else:
                width, text = BAR_W * pct // 100, f"{pct}%"
                c = STATE_COLOR["warn"] if pct < 10 else ink_color(desc)
            bar.coords(fill, 0, 0, width, BAR_H)
            bar.itemconfig(fill, fill=c)
            pct_lbl.config(text=text)


class App:
    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg
        self.printers = cfg["printers"]
        self.poller = Poller(cfg["community"], cfg["low_supply_pct"])
        self.results = queue.Queue()
        self.wake = threading.Event()
        self.stop = threading.Event()

        root.title("Printer Monitor")
        root.configure(bg=BG)
        header = tk.Frame(root, bg=BG, padx=16, pady=12)
        header.pack(fill="x")
        tk.Label(header, text="Printer Monitor", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 15)).pack(side="left")
        tk.Button(header, text="Refresh now", command=self.wake.set, relief="flat",
                  bg=TRACK, fg=FG, activebackground="#3a404b", activeforeground=FG,
                  font=("Segoe UI", 9), padx=10, cursor="hand2").pack(side="right")
        self.summary = tk.Label(header, bg=BG, fg=MUTED, font=("Segoe UI", 9))
        self.summary.pack(side="right", padx=12)

        grid = tk.Frame(root, bg=BG, padx=16)
        grid.pack(fill="both", expand=True, pady=(0, 16))
        cols = min(3, len(self.printers))
        self.cards = []
        for i, p in enumerate(self.printers):
            card = Card(grid, p)
            card.grid(row=i // cols, column=i % cols, sticky="nsew", padx=6, pady=6)
            grid.columnconfigure(i % cols, weight=1, uniform="c")
            self.cards.append(card)

        root.protocol("WM_DELETE_WINDOW", self.close)
        threading.Thread(target=self._worker, daemon=True).start()
        self._drain()

    def _worker(self):
        with ThreadPoolExecutor(max_workers=max(1, len(self.printers))) as pool:
            while not self.stop.is_set():
                self.results.put(list(pool.map(self.poller.poll, self.printers)))
                self.wake.wait(self.cfg["interval_seconds"])
                self.wake.clear()

    def _drain(self):
        try:
            while True:
                statuses = self.results.get_nowait()
                for card, st in zip(self.cards, statuses):
                    card.update_status(st)
                issues = sum(st.state in ("warn", "error", "offline") for st in statuses)
                text = f"{issues} need attention" if issues else "All printers OK"
                self.summary.config(text=f"{text} · every {self.cfg['interval_seconds']}s")
                self.root.title(f"Printer Monitor ({issues} issue{'s' * (issues != 1)})"
                                if issues else "Printer Monitor")
        except queue.Empty:
            pass
        if not self.stop.is_set():
            self.root.after(500, self._drain)

    def close(self):
        self.stop.set()
        self.wake.set()
        self.root.destroy()


def main():
    try:  # crisp text on high-DPI Windows displays
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    root = tk.Tk()
    App(root, load_config())
    root.minsize(640, 300)
    # Windows may hand a "start minimized" flag to the first window (e.g. when launched
    # from a shortcut or script); always open restored and in front.
    root.after(50, lambda: (root.state("normal"), root.lift(), root.focus_force()))
    root.mainloop()


if __name__ == "__main__":
    main()
