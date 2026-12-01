"""
Nocturne FB4 Bridge - window.

grandMA2/MA3 (Art-Net / sACN) -> emulated Pangolin FB4 lasers (39-ch profile) -> Capture laser feeds.
"""
import argparse
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import engine as eng
from .engine import APP_NAME, APP_VERSION, CHANNELS, PER_UNIVERSE, Engine, data_dir, local_ipv4, make_patch

INSTANCE_PORT = 47391

BG, PANEL, TILE, TILE_SEL, SCREEN = "#111317", "#191c21", "#20242b", "#2b3340", "#08090b"
FG, DIM, ACCENT, LINE = "#e7e9ec", "#8b929c", "#22c3ae", "#2c313a"
MODE_COL = {"playback": "#2ecc71", "setup": "#f5a623", "entering-setup": "#f7dc6f", "blackout": "#5d6470",
            "no-data": "#c0392b", "timeout": "#e67e22"}
MODE_TXT = {"playback": "PLAY", "setup": "SETUP", "entering-setup": "SETUP...", "blackout": "BLACKOUT",
            "no-data": "NO DATA", "timeout": "TIMEOUT"}
TILE_W, TILE_H = 176, 178


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


# =============================================================================== single instance
def single_instance(on_show):
    """Returns a listening socket if we are the only copy, else None (after asking the first copy to show)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(4)
    except OSError:
        try:
            c = socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1)
            c.sendall(b"SHOW")
            c.close()
        except OSError:
            pass
        return None

    def serve():
        while True:
            try:
                c, _ = s.accept()
                if c.recv(16).startswith(b"SHOW"):
                    on_show()
                c.close()
            except OSError:
                return
    threading.Thread(target=serve, daemon=True).start()
    return s


# =============================================================================== Windows start-up
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def startup_command(minimized):
    if getattr(sys, "frozen", False):
        cmd = '"%s"' % sys.executable
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        cmd = '"%s" -m nocturne_fb4' % (pyw if os.path.exists(pyw) else sys.executable)
    return cmd + (" --minimized" if minimized else "")


def set_start_with_windows(enabled, minimized):
    if os.name != "nt":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, startup_command(minimized))
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


# =============================================================================== drawing
def _hex(r, g, b):
    m = max(r, g, b)
    if m <= 0:
        return None
    k = (m ** 0.45) / m                     # keep dim beams visible, keep hue
    return "#%02x%02x%02x" % (min(255, int(r * k * 255)) & 0xF0 | 0x0F, min(255, int(g * k * 255)) & 0xF0 | 0x0F,
                               min(255, int(b * k * 255)) & 0xF0 | 0x0F)


def draw_points(cv, pts, x0, y0, w, h, max_pts=300, width=1, tag="pv"):
    if not pts:
        return
    step = max(1, len(pts) // max_pts)
    seq = pts[::step]
    cur, col, prev = [], None, None

    def flush():
        if len(cur) >= 4:
            if all(abs(cur[i] - cur[0]) < 0.6 and abs(cur[i + 1] - cur[1]) < 0.6 for i in range(0, len(cur), 2)):
                cv.create_oval(cur[0] - 1.4, cur[1] - 1.4, cur[0] + 1.4, cur[1] + 1.4, fill=col, outline="", tags=tag)
            else:
                cv.create_line(*cur, fill=col, width=width, tags=tag)
        elif len(cur) == 2:
            cv.create_oval(cur[0] - 1.2, cur[1] - 1.2, cur[0] + 1.2, cur[1] + 1.2, fill=col, outline="", tags=tag)

    for x, y, r, g, b in seq:
        X = x0 + (x + 1.0) * 0.5 * w
        Y = y0 + (1.0 - (y + 1.0) * 0.5) * h
        c = _hex(r, g, b) if (r > 0.01 or g > 0.01 or b > 0.01) else None
        if c:
            if cur and c == col:
                cur += [X, Y]
            else:
                flush()
                cur = ([prev[0], prev[1]] if prev and prev[2] else []) + [X, Y]
                col = c
        else:
            flush()
            cur = []
        prev = (X, Y, c)
    flush()


# =============================================================================== log -> window
class QueueHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.q = queue.Queue()

    def emit(self, record):
        try:
            self.q.put_nowait((record.levelno, self.format(record)))
        except Exception:
            pass


# =============================================================================== laser tile
class Tile:
    def __init__(self, parent, app, index):
        self.app, self.index = app, index
        self.cv = tk.Canvas(parent, width=TILE_W, height=TILE_H, bg=TILE, highlightthickness=2,
                            highlightbackground=TILE, bd=0, cursor="hand2")
        self.cv.bind("<Button-1>", lambda e: app.select(index))
        c = self.cv
        self.t_name = c.create_text(8, 8, anchor="nw", fill=FG, font=("Segoe UI", 9, "bold"), text="")
        self.t_patch = c.create_text(TILE_W - 8, 8, anchor="ne", fill=DIM, font=("Segoe UI", 8), text="")
        self.r_badge = c.create_rectangle(8, 26, 78, 42, fill=MODE_COL["no-data"], outline="")
        self.t_badge = c.create_text(43, 34, fill="#0d0f12", font=("Segoe UI", 7, "bold"), text="")
        self.t_feed = c.create_text(TILE_W - 8, 34, anchor="e", fill=DIM, font=("Segoe UI", 7), text="")
        self.screen = (8, 48, TILE_W - 8, 140)
        c.create_rectangle(*self.screen, fill=SCREEN, outline=LINE)
        self.t_info = c.create_text(8, 146, anchor="nw", fill=FG, font=("Segoe UI", 8), text="")
        c.create_rectangle(8, 164, TILE_W - 8, 169, fill="#2a2f37", outline="")
        self.r_dim = c.create_rectangle(8, 164, 8, 169, fill=ACCENT, outline="")
        self.last = {}
        self.last_frame = None

    def set(self, d):
        c = self.cv
        vals = {"name": d["name"], "patch": "%d.%03d" % (d["universe"], d["address"]), "mode": d["mode"],
                "feed": "feed %d%s" % (d["index"] + 1, "" if d["requested"] else " (idle)")}
        if d["mode"] in ("setup", "entering-setup"):
            vals["info"] = "test frame %d" % (d["test"] or 0)
        elif d["page"] is not None:
            vals["info"] = ("P%d C%d  %s" % (d["page"], d["cue"], d["cue_name"]))[:34]
        else:
            vals["info"] = ""
        vals["dim"] = d["dimmer"] if d["dimmer"] is not None else (255 if d["mode"] == "setup" else 0)
        if vals["name"] != self.last.get("name"):
            c.itemconfigure(self.t_name, text=vals["name"][:22])
        if vals["patch"] != self.last.get("patch"):
            c.itemconfigure(self.t_patch, text=vals["patch"])
        if vals["mode"] != self.last.get("mode"):
            c.itemconfigure(self.r_badge, fill=MODE_COL.get(vals["mode"], "#555"))
            c.itemconfigure(self.t_badge, text=MODE_TXT.get(vals["mode"], vals["mode"].upper()))
        if vals["feed"] != self.last.get("feed"):
            c.itemconfigure(self.t_feed, text=vals["feed"])
        if vals["info"] != self.last.get("info"):
            c.itemconfigure(self.t_info, text=vals["info"])
        if vals["dim"] != self.last.get("dim"):
            c.coords(self.r_dim, 8, 164, 8 + (TILE_W - 16) * vals["dim"] / 255.0, 169)
        self.last = vals
        fr = d["frame"]
        if fr is not self.last_frame:
            self.last_frame = fr
            c.delete("pv")
            x0, y0, x1, y1 = self.screen
            side = min(x1 - x0, y1 - y0) - 4
            draw_points(c, fr, (x0 + x1 - side) / 2, (y0 + y1 - side) / 2, side, side, max_pts=220)

    def selected(self, on):
        self.cv.configure(highlightbackground=ACCENT if on else TILE, bg=TILE_SEL if on else TILE)


# =============================================================================== main window
class App:
    def __init__(self, root, engine):
        self.root, self.engine = root, engine
        self.sel = 0
        self.tiles = []
        root.title("%s %s" % (APP_NAME, APP_VERSION))
        root.geometry("1440x880")
        root.minsize(980, 640)
        root.configure(bg=BG)
        try:
            root.iconbitmap(resource("nocturne_fb4.ico"))
        except tk.TclError:
            pass
        self._style()
        self._build()
        self.log_q = None
        self._tick_status()
        self._tick_tiles()

    # ---------------------------------------------------------------- look
    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=LINE,
                     lightcolor=PANEL, darkcolor=PANEL, troughcolor=PANEL, font=("Segoe UI", 9))
        st.configure("TFrame", background=BG)
        st.configure("Panel.TFrame", background=PANEL)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Panel.TLabel", background=PANEL)
        st.configure("Dim.TLabel", background=PANEL, foreground=DIM)
        st.configure("Head.TLabel", background=PANEL, foreground=FG, font=("Segoe UI", 11, "bold"))
        st.configure("Status.TLabel", background=BG, foreground=DIM, font=("Segoe UI", 9))
        st.configure("TButton", background="#262b33", foreground=FG, padding=(10, 5), borderwidth=0)
        st.map("TButton", background=[("active", "#323945"), ("pressed", ACCENT)])
        st.configure("Accent.TButton", background=ACCENT, foreground="#071512")
        st.map("Accent.TButton", background=[("active", "#3bd8c3")])
        st.configure("TCheckbutton", background=PANEL, foreground=FG)
        st.map("TCheckbutton", background=[("active", PANEL)])
        st.configure("TRadiobutton", background=PANEL, foreground=FG)
        st.map("TRadiobutton", background=[("active", PANEL)])
        st.configure("TLabelframe", background=PANEL, bordercolor=LINE)
        st.configure("TLabelframe.Label", background=PANEL, foreground=DIM)
        st.configure("TNotebook", background=PANEL, borderwidth=0)
        st.configure("TNotebook.Tab", background="#232831", foreground=DIM, padding=(12, 5))
        st.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", FG)])
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=20,
                     bordercolor=LINE)
        st.configure("Treeview.Heading", background="#232831", foreground=DIM, relief="flat")
        st.map("Treeview", background=[("selected", "#2d4f57")])
        st.configure("TEntry", fieldbackground="#0f1114", foreground=FG, insertcolor=FG)
        st.configure("TSpinbox", fieldbackground="#0f1114", foreground=FG, arrowcolor=FG)
        st.configure("TCombobox", fieldbackground="#0f1114", foreground=FG, arrowcolor=FG)
        st.configure("Vertical.TScrollbar", background="#262b33", arrowcolor=DIM)
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        r = self.root
        bar = ttk.Frame(r)
        bar.pack(fill="x", padx=10, pady=(8, 4))
        ttk.Button(bar, text="Patch...", command=self.open_patch).pack(side="left")
        ttk.Button(bar, text="Content...", command=self.open_content).pack(side="left", padx=4)
        ttk.Button(bar, text="Settings...", command=self.open_settings).pack(side="left")
        ttk.Button(bar, text="Data folder", command=self.open_data_folder).pack(side="left", padx=4)
        self.pause_btn = ttk.Button(bar, text="Pause output", command=self.toggle_pause)
        self.pause_btn.pack(side="left")
        ttk.Button(bar, text="About", command=self.about).pack(side="left", padx=4)
        self.lbl_perf = ttk.Label(bar, style="Status.TLabel", text="")
        self.lbl_perf.pack(side="right", padx=(12, 0))
        self.lbl_dmx = ttk.Label(bar, style="Status.TLabel", text="")
        self.lbl_dmx.pack(side="right", padx=(12, 0))
        self.lbl_cap = ttk.Label(bar, style="Status.TLabel", text="")
        self.lbl_cap.pack(side="right")

        vpan = tk.PanedWindow(r, orient="vertical", bg=BG, sashwidth=6, bd=0)
        vpan.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        hpan = tk.PanedWindow(vpan, orient="horizontal", bg=BG, sashwidth=6, bd=0)
        vpan.add(hpan, stretch="always", minsize=300)

        # laser grid
        gridf = ttk.Frame(hpan, style="Panel.TFrame")
        self.grid_cv = tk.Canvas(gridf, bg=PANEL, highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(gridf, orient="vertical", command=self.grid_cv.yview)
        self.grid_cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.grid_cv.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.grid_cv, bg=PANEL)
        self.inner_id = self.grid_cv.create_window(0, 0, anchor="nw", window=self.inner)
        self.inner.bind("<Configure>", lambda e: self.grid_cv.configure(scrollregion=self.grid_cv.bbox("all")))
        self.grid_cv.bind("<Configure>", self._relayout)
        for w in (self.grid_cv, self.inner):
            w.bind("<MouseWheel>", self._wheel)
        hpan.add(gridf, stretch="always", minsize=420)

        # detail panel
        det = ttk.Frame(hpan, style="Panel.TFrame", padding=10)
        self.d_head = ttk.Label(det, style="Head.TLabel", text="")
        self.d_head.pack(anchor="w")
        self.d_sub = ttk.Label(det, style="Dim.TLabel", text="")
        self.d_sub.pack(anchor="w")
        self.d_desc = ttk.Label(det, style="Panel.TLabel", text="", wraplength=360, justify="left")
        self.d_desc.pack(anchor="w", pady=(6, 6))
        self.d_cv = tk.Canvas(det, width=360, height=300, bg=SCREEN, highlightthickness=1,
                              highlightbackground=LINE)
        self.d_cv.pack(anchor="w")
        cols = ("ch", "val", "meaning")
        self.d_tree = ttk.Treeview(det, columns=cols, show="headings", height=14)
        for c_, w_, t_ in zip(cols, (150, 70, 130), ("Channel", "DMX", "Meaning")):
            self.d_tree.heading(c_, text=t_)
            self.d_tree.column(c_, width=w_, anchor="w")
        self.d_tree.pack(fill="both", expand=True, pady=(8, 0))
        hpan.add(det, stretch="never", minsize=380)

        # log
        logf = ttk.Frame(vpan, style="Panel.TFrame")
        self.log_txt = tk.Text(logf, height=9, bg="#0c0d10", fg="#b9c0c9", insertbackground=FG, bd=0,
                               font=("Consolas", 9), wrap="none", state="disabled")
        lsb = ttk.Scrollbar(logf, orient="vertical", command=self.log_txt.yview)
        self.log_txt.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y")
        self.log_txt.pack(fill="both", expand=True)
        self.log_txt.tag_configure("warn", foreground="#f5a623")
        self.log_txt.tag_configure("err", foreground="#ff6b6b")
        vpan.add(logf, stretch="never", minsize=90)
        self.rebuild_tiles()

    def _wheel(self, e):
        self.grid_cv.yview_scroll(int(-e.delta / 120), "units")

    # ---------------------------------------------------------------- tiles
    def rebuild_tiles(self):
        for t in self.tiles:
            t.cv.destroy()
        self.tiles = [Tile(self.inner, self, i) for i in range(len(self.engine.lasers))]
        for t in self.tiles:
            t.cv.bind("<MouseWheel>", self._wheel)
        self.sel = min(self.sel, max(0, len(self.tiles) - 1))
        self._relayout()
        self.select(self.sel)

    def _relayout(self, _e=None):
        w = max(1, self.grid_cv.winfo_width())
        self.grid_cv.itemconfigure(self.inner_id, width=w)
        cols = max(1, (w - 8) // (TILE_W + 10))
        for i, t in enumerate(self.tiles):
            t.cv.grid(row=i // cols, column=i % cols, padx=5, pady=5)

    def select(self, i):
        if not self.tiles:
            return
        for t in self.tiles:
            t.selected(t.index == i)
        self.sel = i
        self._update_detail(force=True)

    def _tick_tiles(self):
        try:
            snap = self.engine.snapshot()
            if len(snap["lasers"]) != len(self.tiles):
                self.rebuild_tiles()
            for t, d in zip(self.tiles, snap["lasers"]):
                t.set(d)
            self._update_detail()
        except Exception as e:                       # never let the window die
            logging.getLogger("fb4").warning("Window update: %s", e)
        fps = max(1, int(self.engine.settings.get("preview_fps", 8)))
        self.root.after(int(1000 / fps), self._tick_tiles)

    def _update_detail(self, force=False):
        d = self.engine.laser_detail(self.sel)
        if not d:
            return
        self.d_head.configure(text=d["name"])
        self.d_sub.configure(text="MA patch %d.%03d  |  Art-Net universe %d  |  channels %d-%d  |  feed %d"
                             % (d["universe"], d["address"], d["art_universe"], d["address"],
                                d["address"] + CHANNELS - 1, self.sel + 1))
        self.d_desc.configure(text=d["describe"])
        if force or d["frame"] is not getattr(self, "_d_last", None):
            self._d_last = d["frame"]
            self.d_cv.delete("pv")
            draw_points(self.d_cv, d["frame"], 30, 0, 300, 300, max_pts=700, width=2)
        rows = d["channels"]
        sig = tuple((r[1], r[2]) for r in rows)
        if force or sig != getattr(self, "_d_sig", None):
            self._d_sig = sig
            self.d_tree.delete(*self.d_tree.get_children())
            for name, val, meaning in rows:
                self.d_tree.insert("", "end", values=(name, val, meaning))

    # ---------------------------------------------------------------- status / log
    def attach_log(self, q):
        self.log_q = q
        self._tick_log()

    def _tick_log(self):
        lines = []
        try:
            while len(lines) < 400:
                lines.append(self.log_q.get_nowait())
        except queue.Empty:
            pass
        if lines:
            t = self.log_txt
            t.configure(state="normal")
            for lvl, msg in lines:
                tag = "err" if lvl >= logging.ERROR else ("warn" if lvl >= logging.WARNING else "")
                t.insert("end", msg + "\n", tag)
            n = int(t.index("end-1c").split(".")[0])
            if n > 3000:
                t.delete("1.0", "%d.0" % (n - 3000))
            t.see("end")
            t.configure(state="disabled")
        self.root.after(250, self._tick_log)

    def _tick_status(self):
        s = self.engine.status
        cap = s.get("capture", "")
        if cap == "Connected":
            self.lbl_cap.configure(text="Capture: connected %s  |  %d feeds live" % (s.get("capture_host", ""),
                                                                                    s.get("feeds_requested", 0)),
                                   foreground=ACCENT)
        else:
            self.lbl_cap.configure(text="Capture: %s" % cap.lower(), foreground="#f5a623")
        srcs = s.get("sources") or []
        unis = s.get("universes") or []
        if unis:
            self.lbl_dmx.configure(text="DMX: %s  |  MA universes %s  |  %d pkt/s"
                                   % (", ".join(srcs[:2]) + (" +%d" % (len(srcs) - 2) if len(srcs) > 2 else ""),
                                      eng.ranges([u + 1 for u in unis]), s.get("dmx_pps", 0)),
                                   foreground=FG)
        else:
            self.lbl_dmx.configure(text="DMX: nothing received", foreground="#ff6b6b")
        self.lbl_perf.configure(text="%d lasers  |  %.0f fps  |  %.1f ms" % (len(self.engine.lasers),
                                                                           s.get("fps", 0), s.get("loop_ms", 0)))
        self.root.after(500, self._tick_status)

    # ---------------------------------------------------------------- actions
    def toggle_pause(self):
        self.engine.paused = not self.engine.paused
        self.pause_btn.configure(text="Resume output" if self.engine.paused else "Pause output",
                                 style="Accent.TButton" if self.engine.paused else "TButton")
        logging.getLogger("fb4").info("Output to Capture %s.", "paused" if self.engine.paused else "resumed")

    def open_data_folder(self):
        d = data_dir()
        if os.name == "nt":
            os.startfile(d)
        else:
            subprocess.Popen(["xdg-open", d])

    def about(self):
        messagebox.showinfo("About", "%s %s\n\ngrandMA (Art-Net / sACN) -> Pangolin FB4 39-ch emulation -> "
                                     "Capture laser feeds.\n\nNocturne Designs\n\nData folder:\n%s"
                            % (APP_NAME, APP_VERSION, data_dir()), parent=self.root)

    def open_patch(self):
        PatchDialog(self)

    def open_settings(self):
        SettingsDialog(self)

    def open_content(self):
        ContentDialog(self)

    def show(self):
        self.root.after(0, self._show)

    def _show(self):
        self.root.deiconify()
        self.root.state("normal")
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(300, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()


# =============================================================================== dialogs
class Dialog(tk.Toplevel):
    def __init__(self, app, title, size):
        super().__init__(app.root)
        self.app = app
        self.title(title)
        self.configure(bg=PANEL)
        self.geometry(size)
        self.transient(app.root)
        try:
            self.iconbitmap(resource("nocturne_fb4.ico"))
        except tk.TclError:
            pass
        self.body = ttk.Frame(self, style="Panel.TFrame", padding=12)
        self.body.pack(fill="both", expand=True)
        self.grab_set()


def _spin(parent, var, lo, hi, width=7, inc=1):
    return ttk.Spinbox(parent, textvariable=var, from_=lo, to=hi, increment=inc, width=width)


class PatchDialog(Dialog):
    COLS = ("n", "name", "patch", "art", "live")

    def __init__(self, app):
        super().__init__(app, "Patch", "980x600")
        self.lasers = [dict(L) for L in app.engine.patch]
        b = self.body
        left = ttk.Frame(b, style="Panel.TFrame")
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, style="Head.TLabel", text="Lasers (one FB4 = %d channels, %d per universe)"
                  % (CHANNELS, PER_UNIVERSE)).pack(anchor="w")
        ttk.Label(left, style="Dim.TLabel", text="Capture links feeds by number: laser 1 = feed 1. Keep the order "
                  "the same as your Capture fixtures.").pack(anchor="w", pady=(0, 6))
        tf = ttk.Frame(left, style="Panel.TFrame")
        tf.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(tf, columns=self.COLS, show="headings", selectmode="extended")
        for c, w, t in zip(self.COLS, (50, 200, 90, 90, 160), ("Feed", "Name", "MA patch", "Art-Net uni", "Now")):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.edit())
        btns = ttk.Frame(left, style="Panel.TFrame")
        btns.pack(fill="x", pady=6)
        for txt, cmd in (("Auto-detect from DMX", self.detect), ("Edit...", self.edit), ("Remove", self.remove),
                         ("Move up", lambda: self.move(-1)), ("Move down", lambda: self.move(1))):
            ttk.Button(btns, text=txt, command=cmd).pack(side="left", padx=(0, 4))

        right = ttk.Frame(b, style="Panel.TFrame", padding=(14, 0, 0, 0))
        right.pack(side="right", fill="y")
        gen = ttk.Labelframe(right, text="Generate", padding=10)
        gen.pack(fill="x")
        self.g_count = tk.IntVar(value=len(self.lasers) or 10)
        self.g_uni = tk.IntVar(value=1)
        self.g_addr = tk.IntVar(value=1)
        self.g_per = tk.IntVar(value=PER_UNIVERSE)
        self.g_prefix = tk.StringVar(value="FB4 Laser")
        rows = (("Number of lasers", _spin(gen, self.g_count, 1, 255)),
                ("Start MA universe", _spin(gen, self.g_uni, 1, 256)),
                ("Start address", _spin(gen, self.g_addr, 1, 474)),
                ("Lasers per universe", _spin(gen, self.g_per, 1, PER_UNIVERSE)),
                ("Name", ttk.Entry(gen, textvariable=self.g_prefix, width=16)))
        for i, (lbl, w) in enumerate(rows):
            ttk.Label(gen, style="Panel.TLabel", text=lbl).grid(row=i, column=0, sticky="w", pady=2)
            w.grid(row=i, column=1, sticky="w", padx=(8, 0), pady=2)
        gb = ttk.Frame(gen, style="Panel.TFrame")
        gb.grid(row=len(rows), column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(gb, text="Replace list", command=lambda: self.generate(False)).pack(side="left")
        ttk.Button(gb, text="Add to list", command=lambda: self.generate(True)).pack(side="left", padx=4)
        ttk.Label(right, style="Dim.TLabel", wraplength=300, justify="left",
                  text="grandMA: patch each laser as FB4 Setup (13 ch) at the address shown, and the "
                       "FB4 Player (26 ch) right after it (address + 13).\n\nAuto-detect: in MA, put every "
                       "Setup to Laser Mode Setup or Enabled first, so channel 1 is 240 or 251.").pack(anchor="w",
                                                                                                   pady=10)
        bottom = ttk.Frame(right, style="Panel.TFrame")
        bottom.pack(side="bottom", fill="x")
        self.msg = ttk.Label(right, style="Dim.TLabel", text="", wraplength=300, justify="left")
        self.msg.pack(side="bottom", anchor="w", pady=6)
        ttk.Button(bottom, text="Save and apply", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bottom, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        self.refresh()
        self._live()

    def refresh(self, keep=None):
        off = int(self.app.engine.settings.get("universe_offset", 1))
        self.tree.delete(*self.tree.get_children())
        for i, L in enumerate(self.lasers):
            self.tree.insert("", "end", iid=str(i), values=(i + 1, L["name"], "%d.%03d" % (L["universe"], L["address"]),
                                                             L["universe"] - off, ""))
        if keep:
            self.tree.selection_set([str(k) for k in keep if k < len(self.lasers)])
        self.msg.configure(text=self.problems() or "%d lasers, %d channels." % (len(self.lasers),
                                                                               len(self.lasers) * CHANNELS))

    def _live(self):
        if not self.winfo_exists():
            return
        snap = {(L["universe"], L["address"]): L["mode"] for L in self.app.engine.snapshot()["lasers"]}
        for i, L in enumerate(self.lasers):
            m = snap.get((L["universe"], L["address"]))
            self.tree.set(str(i), "live", MODE_TXT.get(m, "-") if m else "(save to see)")
        self.after(1000, self._live)

    def problems(self):
        if len(self.lasers) > 255:
            return "Too many lasers: Capture takes at most 255 feeds."
        seen = {}
        for i, L in enumerate(self.lasers):
            if not (1 <= L["address"] <= 512 - CHANNELS + 1):
                return "%s: address %d does not fit (max %d)." % (L["name"], L["address"], 512 - CHANNELS + 1)
            for j, (u, a) in seen.items():
                if u == L["universe"] and abs(a - L["address"]) < CHANNELS:
                    return "%s overlaps %s." % (L["name"], self.lasers[j]["name"])
            seen[i] = (L["universe"], L["address"])
        names = [L["name"] for L in self.lasers]
        if len(set(names)) != len(names):
            return "Two lasers have the same name. Names must be unique."
        return ""

    def generate(self, add):
        try:
            n, u, a, per = self.g_count.get(), self.g_uni.get(), self.g_addr.get(), self.g_per.get()
        except tk.TclError:
            return
        first = len(self.lasers) + 1 if add else 1
        if add and self.lasers:
            last = self.lasers[-1]
            u, a = last["universe"], last["address"] + CHANNELS
        new = make_patch(n, u, a, self.g_prefix.get().strip() or "FB4 Laser", per, first)
        self.lasers = (self.lasers + new) if add else new
        self.refresh()

    def detect(self):
        found = self.app.engine.detect_lasers()
        if not found:
            messagebox.showinfo("Auto-detect", "No FB4 data found.\n\nIn MA, set every FB4 Setup to Laser Mode "
                                "Setup or Enabled (channel 1 = 240 or 251), then try again.", parent=self)
            return
        if messagebox.askyesno("Auto-detect", "Found %d lasers. Replace the list with them?" % len(found),
                               parent=self):
            self.lasers = found
            self.refresh()

    def _sel(self):
        return sorted(int(i) for i in self.tree.selection())

    def edit(self):
        sel = self._sel()
        if not sel:
            return
        i = sel[0]
        L = self.lasers[i]
        d = Dialog(self.app, "Edit laser", "360x200")
        d.transient(self)
        name, uni, addr = tk.StringVar(value=L["name"]), tk.IntVar(value=L["universe"]), tk.IntVar(value=L["address"])
        for r, (lbl, w) in enumerate((("Name", ttk.Entry(d.body, textvariable=name, width=22)),
                                      ("MA universe", _spin(d.body, uni, 1, 256)),
                                      ("Address", _spin(d.body, addr, 1, 474)))):
            ttk.Label(d.body, style="Panel.TLabel", text=lbl).grid(row=r, column=0, sticky="w", pady=3)
            w.grid(row=r, column=1, sticky="w", padx=8, pady=3)

        def ok():
            try:
                self.lasers[i] = {"name": name.get().strip() or L["name"], "universe": uni.get(),
                                  "address": addr.get()}
            except tk.TclError:
                return
            d.destroy()
            self.grab_set()
            self.refresh([i])
        ttk.Button(d.body, text="OK", style="Accent.TButton", command=ok).grid(row=3, column=1, sticky="e", pady=10)

    def remove(self):
        sel = self._sel()
        self.lasers = [L for i, L in enumerate(self.lasers) if i not in sel]
        self.refresh()

    def move(self, step):
        sel = self._sel()
        if not sel:
            return
        order = sel if step < 0 else list(reversed(sel))
        for i in order:
            j = i + step
            if 0 <= j < len(self.lasers):
                self.lasers[i], self.lasers[j] = self.lasers[j], self.lasers[i]
        self.refresh([i + step for i in sel])

    def save(self):
        p = self.problems()
        if p:
            messagebox.showerror("Patch", p, parent=self)
            return
        if not self.lasers:
            messagebox.showerror("Patch", "Add at least one laser.", parent=self)
            return
        self.app.engine.apply_patch(self.lasers)
        self.app.rebuild_tiles()
        self.destroy()


class SettingsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Settings", "560x470")
        s = app.engine.settings
        nb = ttk.Notebook(self.body)
        nb.pack(fill="both", expand=True)

        def tab(title):
            f = ttk.Frame(nb, style="Panel.TFrame", padding=12)
            nb.add(f, text=title)
            return f

        # network
        t = tab("Network")
        self.proto = tk.StringVar(value=s.get("input_protocol", "both"))
        ttk.Label(t, style="Panel.TLabel", text="Listen for").grid(row=0, column=0, sticky="nw", pady=4)
        pf = ttk.Frame(t, style="Panel.TFrame")
        pf.grid(row=0, column=1, sticky="w")
        for v, txt in (("both", "Art-Net and sACN"), ("artnet", "Art-Net only"), ("sacn", "sACN only")):
            ttk.Radiobutton(pf, text=txt, value=v, variable=self.proto).pack(anchor="w")
        ttk.Label(t, style="Panel.TLabel", text="Network adapter").grid(row=1, column=0, sticky="w", pady=8)
        self.adapters = ["All adapters"] + local_ipv4()
        self.adapter = tk.StringVar(value=s.get("adapter") or "All adapters")
        ttk.Combobox(t, textvariable=self.adapter, values=self.adapters, width=22).grid(row=1, column=1, sticky="w")
        ttk.Label(t, style="Panel.TLabel", text="Universe offset").grid(row=2, column=0, sticky="w", pady=4)
        self.offset = tk.IntVar(value=int(s.get("universe_offset", 1)))
        _spin(t, self.offset, 0, 1).grid(row=2, column=1, sticky="w")
        ttk.Label(t, style="Dim.TLabel", wraplength=480, justify="left",
                  text="Art-Net universe = MA universe - offset. grandMA2 / MA3 send MA universe 1 as Art-Net "
                       "universe 0, so keep 1. sACN universes are always matched by number. The window's status "
                       "bar shows which consoles are sending.").grid(row=3, column=0, columnspan=2, sticky="w",
                                                                    pady=8)
        # capture
        t = tab("Capture")
        self.cmode = tk.StringVar(value=s.get("capture_mode", "auto"))
        ttk.Radiobutton(t, text="Find Capture automatically (recommended)", value="auto",
                        variable=self.cmode).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Radiobutton(t, text="Connect to this address", value="manual",
                        variable=self.cmode).grid(row=1, column=0, columnspan=2, sticky="w")
        self.chost = tk.StringVar(value=s.get("capture_host", ""))
        self.cport = tk.StringVar(value=str(s.get("capture_port") or ""))
        ttk.Label(t, style="Panel.TLabel", text="IP").grid(row=2, column=0, sticky="w", padx=(20, 0))
        ttk.Entry(t, textvariable=self.chost, width=18).grid(row=2, column=1, sticky="w", pady=2)
        ttk.Label(t, style="Panel.TLabel", text="CITP TCP port").grid(row=3, column=0, sticky="w", padx=(20, 0))
        ttk.Entry(t, textvariable=self.cport, width=8).grid(row=3, column=1, sticky="w", pady=2)
        ttk.Label(t, style="Panel.TLabel", text="Name shown in Capture").grid(row=4, column=0, sticky="w", pady=(12, 0))
        self.sname = tk.StringVar(value=s.get("source_name", APP_NAME))
        ttk.Entry(t, textvariable=self.sname, width=26).grid(row=4, column=1, sticky="w", pady=(12, 0))
        ttk.Label(t, style="Dim.TLabel", wraplength=480, justify="left",
                  text="Capture remembers feeds by this name and the feed number. If you rename it, re-pick "
                       "Media on your Capture fixtures.").grid(row=5, column=0, columnspan=2, sticky="w", pady=8)
        # performance
        t = tab("Performance")
        self.fps = tk.IntVar(value=int(s.get("max_fps", 30)))
        self.pts = tk.IntVar(value=int(s.get("max_points", 700)))
        self.pfps = tk.IntVar(value=int(s.get("preview_fps", 8)))
        for r, (lbl, var, lo, hi, inc, hint) in enumerate((
                ("Max frames per second to Capture", self.fps, 5, 60, 5, "Capture usually asks for 25."),
                ("Max points per frame", self.pts, 100, 2000, 100, "More = smoother curves, more CPU."),
                ("Window preview rate (fps)", self.pfps, 1, 30, 1, "Only the window. Lower if the PC is busy."))):
            ttk.Label(t, style="Panel.TLabel", text=lbl).grid(row=r * 2, column=0, sticky="w", pady=(6, 0))
            _spin(t, var, lo, hi, inc=inc).grid(row=r * 2, column=1, sticky="w", padx=8, pady=(6, 0))
            ttk.Label(t, style="Dim.TLabel", text=hint).grid(row=r * 2 + 1, column=0, columnspan=2, sticky="w")
        # windows
        t = tab("Windows")
        self.autostart = tk.BooleanVar(value=bool(s.get("start_with_windows")))
        self.minim = tk.BooleanVar(value=bool(s.get("start_minimized")))
        ttk.Checkbutton(t, text="Start with Windows", variable=self.autostart).pack(anchor="w", pady=4)
        ttk.Checkbutton(t, text="Start minimized", variable=self.minim).pack(anchor="w", pady=4)
        ttk.Label(t, style="Dim.TLabel", wraplength=480, justify="left",
                  text="Only one copy can run at a time. Opening it again brings this window to the front.\n\n"
                       "Settings, patch and setup values are stored in:\n" + data_dir()).pack(anchor="w", pady=10)

        bb = ttk.Frame(self.body, style="Panel.TFrame")
        bb.pack(fill="x", pady=(10, 0))
        ttk.Button(bb, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bb, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def save(self):
        try:
            port = int(self.cport.get() or 0)
            new = {"input_protocol": self.proto.get(),
                   "adapter": "" if self.adapter.get() in ("", "All adapters") else self.adapter.get().strip(),
                   "universe_offset": int(self.offset.get()),
                   "capture_mode": self.cmode.get(), "capture_host": self.chost.get().strip(), "capture_port": port,
                   "source_name": self.sname.get().strip() or APP_NAME,
                   "max_fps": int(self.fps.get()), "max_points": int(self.pts.get()),
                   "preview_fps": int(self.pfps.get()),
                   "start_with_windows": bool(self.autostart.get()), "start_minimized": bool(self.minim.get())}
        except (tk.TclError, ValueError):
            messagebox.showerror("Settings", "Check the numbers.", parent=self)
            return
        if new["capture_mode"] == "manual" and (not new["capture_host"] or not port):
            messagebox.showerror("Settings", "Manual Capture needs an IP and the CITP TCP port.", parent=self)
            return
        try:
            set_start_with_windows(new["start_with_windows"], new["start_minimized"])
        except OSError as e:
            messagebox.showwarning("Settings", "Could not change Windows start-up: %s" % e, parent=self)
        self.app.engine.apply_settings(new)
        self.app.rebuild_tiles()
        self.destroy()


class ContentDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Content", "900x600")
        s = app.engine.settings
        b = self.body
        top = ttk.Frame(b, style="Panel.TFrame")
        top.pack(fill="x")
        ttk.Label(top, style="Head.TLabel", text="ILDA content").pack(anchor="w")
        ttk.Label(top, style="Dim.TLabel", wraplength=860, justify="left",
                  text="Point this at your exported FB4 pack ILDA files to show the real cues. Files map by name "
                       "(P001C001.ild, p1_c23.ild, \"Page 1 Cue 23.ild\", 1-23.ild) or by page folder (\"Page 5\", "
                       "\"P005\") with the cue number in the file name. Cues without a file use the built-in "
                       "drawings.").pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(top, style="Panel.TFrame")
        row.pack(fill="x")
        self.folder = tk.StringVar(value=s.get("ilda_folder", ""))
        ttk.Entry(row, textvariable=self.folder).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Browse...", command=self.browse).pack(side="left", padx=4)
        ttk.Button(row, text="Scan", command=self.scan).pack(side="left")
        opt = ttk.Frame(top, style="Panel.TFrame")
        opt.pack(fill="x", pady=6)
        self.use = tk.BooleanVar(value=bool(s.get("use_ilda", True)))
        ttk.Checkbutton(opt, text="Use ILDA where a file exists", variable=self.use).pack(side="left")
        ttk.Label(opt, style="Panel.TLabel", text="   Animation rate at speed 100:").pack(side="left")
        self.ifps = tk.IntVar(value=int(s.get("ilda_fps", 30)))
        _spin(opt, self.ifps, 1, 120, width=5).pack(side="left", padx=4)
        ttk.Label(opt, style="Panel.TLabel", text="frames/s").pack(side="left")

        mid = ttk.Frame(b, style="Panel.TFrame")
        mid.pack(fill="both", expand=True, pady=6)
        self.info = tk.Text(mid, width=52, bg="#0c0d10", fg="#b9c0c9", bd=0, font=("Consolas", 9), wrap="word")
        self.info.pack(side="left", fill="both", expand=True)
        pv = ttk.Frame(mid, style="Panel.TFrame", padding=(12, 0, 0, 0))
        pv.pack(side="right", fill="y")
        pr = ttk.Frame(pv, style="Panel.TFrame")
        pr.pack(anchor="w")
        self.page, self.cue = tk.IntVar(value=1), tk.IntVar(value=1)
        ttk.Label(pr, style="Panel.TLabel", text="Preview page").pack(side="left")
        _spin(pr, self.page, 1, 255, width=4).pack(side="left", padx=4)
        ttk.Label(pr, style="Panel.TLabel", text="cue").pack(side="left")
        _spin(pr, self.cue, 1, 255, width=4).pack(side="left", padx=4)
        self.pv_name = ttk.Label(pv, style="Dim.TLabel", text="")
        self.pv_name.pack(anchor="w", pady=4)
        self.pv = tk.Canvas(pv, width=320, height=320, bg=SCREEN, highlightthickness=1, highlightbackground=LINE)
        self.pv.pack()
        bb = ttk.Frame(b, style="Panel.TFrame")
        bb.pack(fill="x")
        ttk.Button(bb, text="Apply", style="Accent.TButton", command=self.apply).pack(side="right")
        ttk.Button(bb, text="Close", command=self.destroy).pack(side="right", padx=6)
        self.t0 = time.time()
        self.show_summary(app.engine.lib.ilda.summary())
        self._preview()

    def browse(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.folder.get() or os.path.expanduser("~"),
                                    title="Folder with ILDA files")
        if d:
            self.folder.set(d)
            self.scan()

    def scan(self):
        s = self.app.engine.set_ilda_folder(self.folder.get().strip(), self.use.get(), self.ifps.get())
        self.show_summary(s)

    def apply(self):
        self.scan()

    def show_summary(self, s):
        t = self.info
        t.configure(state="normal")
        t.delete("1.0", "end")
        if not s["folder"]:
            t.insert("end", "No ILDA folder set. Using built-in drawings for every cue.\n")
        else:
            t.insert("end", "Folder: %s\nILDA files: %d\nMapped to page/cue: %d\n\n" % (s["folder"], s["files"],
                                                                                     s["mapped"]))
            for p, n in s["pages"].items():
                t.insert("end", "  Page %d: %d cue%s\n" % (p, n, "" if n == 1 else "s"))
            if s["unmapped"]:
                t.insert("end", "\nNot mapped (%d):\n" % len(s["unmapped"]))
                for u in s["unmapped"][:40]:
                    t.insert("end", "  %s\n" % os.path.relpath(u, s["folder"]))
            if s["errors"]:
                t.insert("end", "\nCould not read:\n")
                for _k, e in s["errors"].items():
                    t.insert("end", "  %s\n" % e)
        t.configure(state="disabled")

    def _preview(self):
        if not self.winfo_exists():
            return
        try:
            beat = (time.time() - self.t0) * 100 / 60.0
            pts, name = self.app.engine.preview_points(self.page.get(), self.cue.get(), beat)
            self.pv_name.configure(text=name)
            self.pv.delete("pv")
            draw_points(self.pv, pts, 10, 10, 300, 300, max_pts=800, width=2)
        except (tk.TclError, ValueError):
            pass
        self.after(66, self._preview)


# =============================================================================== entry point
def main():
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--minimized", action="store_true")
    ap.add_argument("--console", action="store_true", help="run without a window (log to console)")
    ap.add_argument("--udp-target", help=argparse.SUPPRESS)
    args = ap.parse_args()
    udp_t = None
    if args.udp_target:
        h, _, p = args.udp_target.partition(":")
        udp_t = (h, int(p))

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NocturneDesigns.FB4Bridge")
        except Exception:
            pass

    if args.console:
        holder = {}
        if single_instance(lambda: None) is None:
            print("%s is already running." % APP_NAME)
            return
        eng.setup_logging()
        e = Engine(udp_t)
        e.start()
        holder["e"] = e
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            e.stop()
        return

    root = tk.Tk()
    root.withdraw()
    box = {}
    lock = single_instance(lambda: box["app"].show() if "app" in box else None)
    if lock is None:
        root.destroy()
        return
    qh = QueueHandler()
    eng.setup_logging(qh)
    engine = Engine(udp_t)
    engine.start()
    app = App(root, engine)
    box["app"] = app
    app.attach_log(qh.q)

    def on_close():
        engine.stop()
        try:
            lock.close()
        except OSError:
            pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)
    if args.minimized or engine.settings.get("start_minimized"):
        root.iconify()
    else:
        root.deiconify()
    root.mainloop()


if __name__ == "__main__":
    main()
