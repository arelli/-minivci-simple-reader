#!/usr/bin/env python3
"""MiniVCI Simple Reader - read-only OBD-II dashboard with recording/playback.
Works with J2534 cables (incl. Mini-VCI via a bundled open driver) and ELM327 adapters (USB/Bluetooth/Wi-Fi).
Needs obdread.py, pidinfo.py and audio.py beside it."""
import bisect
import csv
import json
import os
import queue
import struct
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import ttk, filedialog, messagebox, font as tkfont
from tkinter.scrolledtext import ScrolledText

import audio
import obdread as o
import pidinfo

HERE = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.path.join(os.path.expanduser("~"), "Documents", o.APP_NAME, "recordings")
LABELS_FILE = os.path.join(o.data_dir(), "labels.json")
if not os.path.exists(LABELS_FILE) and os.path.exists(os.path.join(HERE, "labels.json")):
    import shutil  # carry over names/notes from an older portable copy
    shutil.copy(os.path.join(HERE, "labels.json"), LABELS_FILE)
FONT_SCALE = 1.10
BASE_FONT = 11          # base point size (before FONT_SCALE)

DTC_TEXT = {
    "P0100": "MAF circuit", "P0105": "MAP circuit", "P0106": "MAP range/performance",
    "P0107": "MAP circuit low", "P0108": "MAP circuit high", "P0110": "Intake air temp circuit",
    "P0112": "Intake air temp circuit low", "P0113": "Intake air temp circuit high",
    "P0115": "Coolant temp circuit", "P0116": "Coolant temp range/performance",
    "P0117": "Coolant temp circuit low", "P0118": "Coolant temp circuit high",
    "P0120": "Throttle position sensor circuit", "P0121": "Throttle position range/performance",
    "P0122": "Throttle position circuit low", "P0123": "Throttle position circuit high",
    "P0125": "Insufficient coolant temp for closed loop", "P0128": "Coolant below thermostat temp (thermostat)",
    "P0130": "O2 sensor B1S1 circuit", "P0133": "O2 sensor B1S1 slow response", "P0134": "O2 sensor B1S1 no activity",
    "P0135": "O2 sensor B1S1 heater", "P0136": "O2 sensor B1S2 circuit", "P0137": "O2 sensor B1S2 low voltage",
    "P0138": "O2 sensor B1S2 high voltage", "P0141": "O2 sensor B1S2 heater",
    "P0171": "System too lean (bank 1)", "P0172": "System too rich (bank 1)",
    "P0300": "Random/multiple cylinder misfire", "P0301": "Cylinder 1 misfire",
    "P0302": "Cylinder 2 misfire", "P0303": "Cylinder 3 misfire",
    "P0325": "Knock sensor circuit", "P0335": "Crankshaft position sensor circuit",
    "P0340": "Camshaft position sensor circuit", "P0351": "Ignition coil A circuit",
    "P0352": "Ignition coil B circuit", "P0353": "Ignition coil C circuit",
    "P0420": "Catalyst efficiency below threshold (B1)",
    "P0441": "EVAP incorrect purge flow", "P0443": "EVAP purge valve circuit",
    "P0500": "Vehicle speed sensor", "P0505": "Idle control system", "P0506": "Idle rpm lower than expected",
    "P0507": "Idle rpm higher than expected", "P0560": "System voltage", "P0606": "ECM processor",
    "P0010": "VVT oil control valve circuit (B1)", "P0011": "Cam timing over-advanced (B1)",
    "P0012": "Cam timing over-retarded (B1)", "P0016": "Crank/cam position correlation",
}

BG, PANEL, PANEL2, FG, MUTED, ACC, SEL, GRID = ("#17181b", "#202226", "#2a2d32", "#e8e8e8", "#8b9098",
                                                "#4ea1ff", "#284a75", "#33363c")
GREEN, ORANGE, RED = "#3fb950", "#d29922", "#f85149"
LANE_COLORS = ["#4ea1ff", "#3fb950", "#d29922", "#f778ba", "#a371f7", "#39c5cf"]
FAST_PIDS = {0x04, 0x06, 0x0B, 0x0C, 0x0D, 0x0E, 0x10, 0x11, 0x14, 0x15, 0x43, 0x44, 0x45, 0x47, 0x49, 0x4C}
STATIC_PIDS = {0x13, 0x1C}  # never change: read once per connection
GAUGES = [("Engine speed", "rpm", "%.0f"), ("Vehicle speed", "km/h", "%.0f"), ("Throttle pos", "%", "%.1f"),
          ("MAP", "kPa", "%.0f"), ("Calc load", "%", "%.1f"), ("Coolant temp", "°C", "%.0f")]
SPANS = [("10 s", 10), ("30 s", 30), ("1 min", 60), ("2 min", 120), ("5 min", 300), ("15 min", 900),
         ("30 min", 1800), ("1 h", 3600)]
HIST_MAX = 40000


def fmt_val(v):
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e9:
        return str(int(v))
    if isinstance(v, float):
        return ("%.3f" % v).rstrip("0").rstrip(".") if abs(v) < 1000 else "%.1f" % v
    return str(v)


def fmt_t(sec):
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return ("%d:%02d:%04.1f" % (h, m, s)) if h else ("%d:%04.1f" % (m, s))


def parse_t(text):
    parts = [float(p) for p in text.strip().split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


# --------------------------------------------------------------------------- theme
def apply_dark_theme(root):
    st = ttk.Style(root)
    st.theme_use("clam")
    root.configure(background=BG)
    base = ("Segoe UI", BASE_FONT)
    st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=GRID,
                 lightcolor=PANEL, darkcolor=PANEL, troughcolor=PANEL, focuscolor=ACC,
                 selectbackground=SEL, selectforeground=FG, insertcolor=FG, font=base)
    st.configure("TButton", background=PANEL2, padding=(12, 6), relief="flat")
    st.configure("TMenubutton", background=PANEL2, foreground=FG, padding=(12, 6), relief="flat", arrowcolor=FG)
    st.map("TMenubutton", background=[("active", "#3a3e45")])
    st.map("TButton", background=[("disabled", PANEL), ("pressed", SEL), ("active", "#3a3e45")],
           foreground=[("disabled", "#5c6068")])
    st.configure("Accent.TButton", background="#1f6feb", foreground="white")
    st.map("Accent.TButton", background=[("disabled", PANEL), ("active", "#388bfd")])
    st.configure("Rec.TButton", background="#8b1d1d", foreground="white")
    st.map("Rec.TButton", background=[("active", "#a52a2a")])
    st.configure("TCheckbutton", background=BG, foreground=FG)
    st.map("TCheckbutton", background=[("active", BG)], indicatorcolor=[("selected", ACC), ("!selected", PANEL2)])
    st.configure("TEntry", fieldbackground=PANEL2, foreground=FG, insertcolor=FG)
    st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=FG, arrowcolor=FG)
    st.map("TCombobox", fieldbackground=[("readonly", PANEL2)], foreground=[("readonly", FG)],
           selectbackground=[("readonly", PANEL2)], selectforeground=[("readonly", FG)])
    root.option_add("*TCombobox*Listbox.background", PANEL2)
    root.option_add("*TCombobox*Listbox.foreground", FG)
    root.option_add("*TCombobox*Listbox.selectBackground", SEL)
    root.option_add("*Menu.background", PANEL2)
    root.option_add("*Menu.foreground", FG)
    root.option_add("*Menu.activeBackground", SEL)
    st.configure("TNotebook", background=BG, borderwidth=0)
    st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(18, 8), borderwidth=0)
    st.map("TNotebook.Tab", background=[("selected", PANEL2)], foreground=[("selected", FG)])
    rowh = int(tkfont.Font(root, family=base[0], size=base[1]).metrics("linespace") * 1.8)
    st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=rowh, borderwidth=0)
    st.map("Treeview", background=[("selected", SEL)], foreground=[("selected", FG)])
    st.configure("Treeview.Heading", background=PANEL2, foreground=MUTED, relief="flat", font=("Segoe UI", BASE_FONT - 1))
    st.map("Treeview.Heading", background=[("active", "#3a3e45")])
    st.configure("Muted.TLabel", foreground=MUTED)
    st.configure("Title.TLabel", font=("Segoe UI Semibold", BASE_FONT + 3))
    st.configure("Card.TFrame", background=PANEL)
    st.configure("Card.TLabel", background=PANEL)
    st.configure("GaugeVal.TLabel", background=PANEL, foreground=FG, font=("Segoe UI Semibold", 26))
    st.configure("GaugeName.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", BASE_FONT - 1))
    st.configure("TPanedwindow", background=BG)
    st.configure("Horizontal.TScale", background=PANEL2, troughcolor=PANEL)
    st.configure("Vertical.TScrollbar", background=PANEL2, troughcolor=PANEL, arrowcolor=MUTED)
    try:  # dark Windows title bar
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1)
        for attr in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0:
                break
    except Exception:
        pass


def dark_text(w):
    w.configure(background=PANEL, foreground=FG, insertbackground=FG, selectbackground=SEL,
                relief="flat", borderwidth=0, highlightthickness=0)


# --------------------------------------------------------------------------- persistence
class Labels:
    """User renames and notes per reading, saved to labels.json next to the app."""
    def __init__(self):
        self.d = {}
        try:
            with open(LABELS_FILE, encoding="utf-8") as f:
                self.d = json.load(f)
        except (OSError, ValueError):
            pass
        self.listeners = []

    def alias(self, name):
        return self.d.get(name, {}).get("alias") or name

    def note(self, name):
        return self.d.get(name, {}).get("note", "")

    def _save(self):
        try:
            with open(LABELS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.d, f, indent=1, ensure_ascii=False)
        except OSError:
            pass

    def set(self, name, alias=None, note=None):
        e = self.d.setdefault(name, {})
        if alias is not None:
            e["alias"] = alias.strip()
        if note is not None:
            e["note"] = note.strip()
        self._save()
        for cb in self.listeners:
            cb(name)

    # row order (drag & drop) and readings switched off (not polled / not recorded)
    def order(self):
        return self.d.get("_order", [])

    def set_order(self, names):
        self.d["_order"] = list(names)
        self._save()

    def is_off(self, name):
        return name in self.d.get("_off", [])

    def set_off(self, name, off):
        cur = set(self.d.get("_off", []))
        (cur.add if off else cur.discard)(name)
        self.d["_off"] = sorted(cur)
        self._save()


class Recorder:
    """Appends every reading to recordings/obd_YYYYmmdd_HHMMSS.csv (long format). No size limit."""
    def __init__(self, meta):
        os.makedirs(REC_DIR, exist_ok=True)
        self.path = os.path.join(REC_DIR, datetime.now().strftime("obd_%Y%m%d_%H%M%S.csv"))
        self.fh = open(self.path, "w", newline="", encoding="utf-8")
        self.t0 = time.time()
        self.fh.write("# obdread recording v1\n# started: %s\n" % datetime.now().isoformat(timespec="seconds"))
        for k, v in meta.items():
            self.fh.write("# %s: %s\n" % (k, v))
        self.w = csv.writer(self.fh)
        self.w.writerow(["t", "name", "value", "unit"])
        self.rows = 0
        self.last_flush = time.time()
        self.lock = threading.Lock()
        self.mic = None
        self.wav_path = self.path[:-4] + ".wav"

    def write(self, name, val, unit, t=None):
        with self.lock:
            if self.fh.closed:
                return
            self.w.writerow(["%.3f" % ((t or time.time()) - self.t0), name, val, unit])
            self.rows += 1
            if time.time() - self.last_flush > 1:
                self.fh.flush()
                self.last_flush = time.time()

    def start_mic(self, on_level):
        self.mic = audio.MicRecorder(self.wav_path, on_level)
        self.write("_audio", os.path.basename(self.wav_path), "", self.mic.t_start)

    def close(self):
        if self.mic:
            try:
                self.mic.stop()
            except Exception:
                pass
        with self.lock:
            try:
                self.fh.close()
            except Exception:
                pass


def load_recording(path):
    meta, series, texts, units = {}, {}, {}, {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                k, _, v = line[1:].partition(":")
                meta[k.strip()] = v.strip()
                continue
            break
        rd = csv.reader([line] + list(f) if not line.startswith("t,") else f)
        for row in rd:
            if len(row) < 3 or row[0] == "t":
                continue
            try:
                t = float(row[0])
            except ValueError:
                continue
            name, val = row[1], row[2]
            units[name] = row[3] if len(row) > 3 else ""
            try:
                v = float(val)
                ts, vs = series.setdefault(name, ([], []))
            except ValueError:
                v = val
                ts, vs = texts.setdefault(name, ([], []))
            ts.append(t)
            vs.append(v)
    audio_file, audio_off = None, 0.0
    if "_audio" in texts:
        ts, vs = texts.pop("_audio")
        cand = os.path.join(os.path.dirname(path), vs[0])
        if os.path.exists(cand):
            audio_file, audio_off = cand, ts[0]
    dur = max([s[0][-1] for s in list(series.values()) + list(texts.values()) if s[0]] or [0])
    return {"path": path, "meta": meta, "series": series, "texts": texts, "units": units, "dur": dur,
            "audio": audio_file, "audio_off": audio_off}


# --------------------------------------------------------------------------- widgets
class Worker(threading.Thread):
    """All cable I/O runs on this one thread; results come back to the GUI thread via a queue."""
    def __init__(self, out):
        super().__init__(daemon=True)
        self.q, self.out = queue.Queue(), out
        self.start()

    def run(self):
        while True:
            fn, cb = self.q.get()
            try:
                res, err = fn(), None
            except Exception as e:
                res, err = None, e
            self.out.put((cb, res, err))

    def submit(self, fn, cb=None):
        self.q.put((fn, cb))


class Tooltip:
    def __init__(self, root):
        self.root, self.tw = root, None

    def show(self, x, y, text):
        self.hide()
        self.tw = tw = tk.Toplevel(self.root)
        tw.wm_overrideredirect(True)
        tw.configure(background=GRID)
        tk.Label(tw, text=text, justify="left", background=PANEL2, foreground=FG, wraplength=420,
                 font=("Segoe UI", BASE_FONT - 1), padx=10, pady=8).pack(padx=1, pady=1)
        tw.wm_geometry("+%d+%d" % (x + 14, y + 12))

    def hide(self):
        if self.tw:
            self.tw.destroy()
            self.tw = None


class ReadingTable(ttk.Frame):
    """Readings table: ⓘ info, Poll on/off, drag rows to reorder, double-click to rename / add notes."""

    def __init__(self, master, app, on_select=None, with_poll=True):
        super().__init__(master)
        self.app, self.labels = app, app.labels
        self.with_poll = with_poll
        spec = [("grip", 26, "", "center", False), ("info", 34, "", "center", False)]
        if with_poll:
            spec.append(("poll", 52, "Poll", "center", False))
        spec += [("name", 240, "Reading", "w", False), ("val", 110, "Value", "e", False),
                 ("unit", 64, "Unit", "center", False), ("min", 90, "Min", "e", False),
                 ("max", 90, "Max", "e", False), ("note", 220, "Notes", "w", True)]
        self.cols = [c[0] for c in spec]
        self.tree = t = ttk.Treeview(self, columns=self.cols, show="headings", selectmode="extended")
        for c, w, txt, anchor, stretch in spec:
            t.heading(c, text=txt)
            t.column(c, width=w, minwidth=w if c in ("grip", "info", "poll") else 40, anchor=anchor, stretch=stretch)
        t.tag_configure("odd", background=PANEL2)
        t.tag_configure("even", background=PANEL)
        t.tag_configure("off", foreground="#5c6068")
        sb = ttk.Scrollbar(self, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.units, self.raw = {}, {}
        self.tip = Tooltip(self)
        self._tip_row = None
        self._drag = None
        self.on_poll_change = None
        t.bind("<ButtonPress-1>", self._press, add="+")
        t.bind("<B1-Motion>", self._drag_motion)
        t.bind("<ButtonRelease-1>", self._release)
        t.bind("<Double-1>", self._dclick)
        t.bind("<Button-3>", self._menu)
        t.bind("<Motion>", self._motion)
        t.bind("<Leave>", lambda e: self.tip.hide())
        if on_select:
            t.bind("<<TreeviewSelect>>", lambda e: on_select())
        self.labels.listeners.append(self._relabel)

    # -- helpers
    def _col(self, e):
        c = self.tree.identify_column(e.x)
        try:
            return self.cols[int(c[1:]) - 1]
        except (ValueError, IndexError):
            return None

    def _values(self, name):
        val, unit, mn, mx = self.raw.get(name, ("", "", "", ""))
        v = ["⋮⋮", "ⓘ"]
        if self.with_poll:
            v.append("☐" if self.labels.is_off(name) else "☑")
        return v + [self.labels.alias(name), fmt_val(val), unit, fmt_val(mn), fmt_val(mx), self.labels.note(name)]

    def _restripe(self):
        for i, iid in enumerate(self.tree.get_children()):
            tags = ["odd" if i % 2 else "even"]
            if self.with_poll and self.labels.is_off(iid):
                tags.append("off")
            self.tree.item(iid, tags=tags)

    def _relabel(self, name):
        if self.tree.exists(name):
            self.tree.item(name, values=self._values(name))

    def set_row(self, name, val, unit, mn="", mx=""):
        self.units[name] = unit
        self.raw[name] = (val, unit, mn, mx)
        if self.tree.exists(name):
            self.tree.item(name, values=self._values(name))
            return
        order = self.labels.order()
        idx = "end"
        if name in order:
            pos = order.index(name)
            for i, iid in enumerate(self.tree.get_children()):
                if iid not in order or order.index(iid) > pos:
                    idx = i
                    break
        self.tree.insert("", idx, iid=name, values=self._values(name))
        self._restripe()

    def clear(self):
        self.tree.delete(*self.tree.get_children())
        self.raw.clear()

    def selection(self):
        return list(self.tree.selection())

    # -- mouse
    def _press(self, e):
        row, col = self.tree.identify_row(e.y), self._col(e)
        self._drag = None
        if not row:
            return
        if col == "info":
            self.after(10, lambda: InfoDialog(self.app, row))
            return "break"
        if col == "poll":
            off = not self.labels.is_off(row)
            self.labels.set_off(row, off)
            self._relabel(row)
            self._restripe()
            if self.on_poll_change:
                self.on_poll_change()
            return "break"
        self._drag = {"row": row, "y": e.y, "moved": False}
        if col == "grip":
            return "break"  # grip: drag without changing the selection

    def _drag_motion(self, e):
        d = self._drag
        if not d:
            return
        if not d["moved"] and abs(e.y - d["y"]) < 6:
            return
        d["moved"] = True
        self.tree.configure(cursor="fleur")
        target = self.tree.identify_row(e.y)
        if target and target != d["row"]:
            self.tree.move(d["row"], "", self.tree.index(target))
        return "break"

    def _release(self, e):
        d, self._drag = self._drag, None
        self.tree.configure(cursor="")
        if d and d["moved"]:
            self._restripe()
            order = list(self.tree.get_children())
            rest = [n for n in self.labels.order() if n not in order]
            self.labels.set_order(order + rest)
            self.app.apply_order(self)
            return "break"

    def apply_order(self):
        order = self.labels.order()
        rows = list(self.tree.get_children())
        ranked = sorted(rows, key=lambda n: (order.index(n) if n in order else len(order) + rows.index(n)))
        for i, n in enumerate(ranked):
            self.tree.move(n, "", i)
        self._restripe()

    def _dclick(self, e):
        row, col = self.tree.identify_row(e.y), self._col(e)
        if not row:
            return "break"
        if col == "name":
            self.edit_cell(row, "name")
        elif col == "note":
            self.edit_cell(row, "note")
        return "break"

    def _motion(self, e):
        row, col = self.tree.identify_row(e.y), self._col(e)
        if self._drag:
            return
        tip = None
        if row and col == "info":
            full, what, typ = pidinfo.describe(row)
            tip = "%s\n\n%s%s" % (full, what, ("\n\nTypical: " + typ) if typ else "")
        elif row and col == "poll":
            tip = "Poll: untick readings you don't need. They are not read and not recorded,\n" \
                  "so the ticked ones update faster."
        elif row and col == "grip":
            tip = "Drag to move this row"
        if tip:
            if self._tip_row != (row, col):
                self.tip.show(e.x_root, e.y_root, tip)
                self._tip_row = (row, col)
        else:
            self.tip.hide()
            self._tip_row = None

    def _menu(self, e):
        row = self.tree.identify_row(e.y)
        if not row:
            return
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="What is this?  (ⓘ)", command=lambda: InfoDialog(self.app, row))
        m.add_command(label="Rename…", command=lambda: self.edit_cell(row, "name"))
        m.add_command(label="Edit note…", command=lambda: self.edit_cell(row, "note"))
        m.add_command(label="Reset name to '%s'" % row, command=lambda: self.labels.set(row, alias=""))
        if self.with_poll:
            m.add_separator()
            m.add_command(label="Poll only the selected rows", command=self.app.poll_only_selected)
            m.add_command(label="Poll all rows", command=self.app.poll_all)
        m.tk_popup(e.x_root, e.y_root)

    def edit_cell(self, row, col):
        bbox = self.tree.bbox(row, col)
        if not bbox:
            return
        x, y, w, h = bbox
        cur = self.labels.alias(row) if col == "name" else self.labels.note(row)
        ent = tk.Entry(self.tree, background=PANEL2, foreground=FG, insertbackground=FG, relief="flat",
                       highlightthickness=1, highlightcolor=ACC, font=("Segoe UI", BASE_FONT))
        ent.insert(0, cur)
        ent.select_range(0, "end")
        ent.place(x=x, y=y, width=max(w, 180), height=h)
        ent.focus_set()
        done = {"v": False}

        def save(_=None):
            if done["v"]:
                return
            done["v"] = True
            v = ent.get()
            ent.destroy()
            if col == "name":
                self.labels.set(row, alias=v)
            else:
                self.labels.set(row, note=v)

        def cancel(_=None):
            done["v"] = True
            ent.destroy()
        ent.bind("<Return>", save)
        ent.bind("<KP_Enter>", save)
        ent.bind("<FocusOut>", save)
        ent.bind("<Escape>", cancel)


class InfoDialog(tk.Toplevel):
    def __init__(self, app, name):
        super().__init__(app)
        self.app, self.name = app, name
        self.title("About: " + app.labels.alias(name))
        self.configure(background=BG)
        self.transient(app)
        full, what, typ = pidinfo.describe(name)
        pad = dict(padx=14, anchor="w")
        ttk.Label(self, text=app.labels.alias(name), style="Title.TLabel").pack(pady=(12, 0), **pad)
        ttk.Label(self, text="%s   ·   original name: %s" % (full, name), style="Muted.TLabel").pack(**pad)
        for head, body in (("What it is", what), ("Typical values", typ)):
            if body:
                ttk.Label(self, text=head, style="Muted.TLabel").pack(pady=(10, 0), **pad)
                ttk.Label(self, text=body, wraplength=520, justify="left").pack(**pad)
        ttk.Label(self, text="Your name for it", style="Muted.TLabel").pack(pady=(12, 0), **pad)
        self.alias = ttk.Entry(self, width=50)
        self.alias.insert(0, app.labels.alias(name) if app.labels.alias(name) != name else "")
        self.alias.pack(**pad)
        ttk.Label(self, text="Notes", style="Muted.TLabel").pack(pady=(10, 0), **pad)
        self.note = tk.Text(self, width=64, height=4, wrap="word", font=("Segoe UI", BASE_FONT))
        dark_text(self.note)
        self.note.insert("1.0", app.labels.note(name))
        self.note.pack(padx=14, fill="x")
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=14, pady=12)
        ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())

    def save(self):
        self.app.labels.set(self.name, alias=self.alias.get(), note=self.note.get("1.0", "end"))
        self.destroy()


class Graph(tk.Canvas):
    """Stacked lanes, one per selected reading. Wheel = zoom time span, click = seek (playback)."""
    def __init__(self, master, on_zoom=None, on_seek=None):
        super().__init__(master, background=PANEL, highlightthickness=0)
        self.on_zoom, self.on_seek = on_zoom, on_seek
        self.view = None  # (t_start, t_end)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", lambda e: self.on_zoom and self.on_zoom(-1))
        self.bind("<Button-5>", lambda e: self.on_zoom and self.on_zoom(1))
        self.bind("<Button-1>", self._click)

    def _wheel(self, e):
        if self.on_zoom:
            self.on_zoom(-1 if e.delta > 0 else 1)

    def _click(self, e):
        if self.on_seek and self.view:
            L, R = 64, 14
            w = self.winfo_width()
            if L <= e.x <= w - R:
                t0, t1 = self.view
                self.on_seek(t0 + (e.x - L) / (w - L - R) * (t1 - t0))

    def plot(self, names, get_series, labels, units, t0, t1, cursor=None, time_fmt=None, hint=""):
        self.delete("all")
        self.view = (t0, t1)
        w, h = self.winfo_width(), self.winfo_height()
        if not names:
            self.create_text(w / 2, h / 2, text=hint, fill=MUTED, justify="center", font=("Segoe UI", BASE_FONT))
            return
        L, R, T, B = 64, 14, 8, 26
        n = len(names)
        lane_h = (h - T - B) / n
        span = max(t1 - t0, 1e-6)
        X = lambda t: L + (t - t0) / span * (w - L - R)
        for i, name in enumerate(names):
            col = LANE_COLORS[i % len(LANE_COLORS)]
            top, bot = T + i * lane_h + 18, T + (i + 1) * lane_h - 6
            ts, vs = get_series(name)
            a = bisect.bisect_left(ts, t0)
            b = bisect.bisect_right(ts, t1)
            a = max(0, a - 1)
            pts_t, pts_v = ts[a:b + 1], vs[a:b + 1]
            self.create_text(L, top - 10, text=labels(name), anchor="w", fill=FG, font=("Segoe UI Semibold", BASE_FONT - 1))
            if i:
                self.create_line(L, T + i * lane_h, w - R, T + i * lane_h, fill=GRID)
            if not pts_v:
                continue
            lo, hi = min(pts_v), max(pts_v)
            if hi - lo < 1e-9:
                lo, hi = lo - 1, hi + 1
            padv = (hi - lo) * 0.08
            lo, hi = lo - padv, hi + padv
            Y = lambda v: bot - (v - lo) / (hi - lo) * (bot - top)
            for frac in (0, 0.5, 1):
                y = bot - frac * (bot - top)
                self.create_line(L, y, w - R, y, fill=GRID, dash=(2, 4))
                self.create_text(L - 6, y, text="%g" % round(lo + frac * (hi - lo), 2), anchor="e", fill=MUTED,
                                 font=("Segoe UI", BASE_FONT - 2))
            step = max(1, len(pts_t) // max(1, (w - L - R)))
            xy = []
            for k in range(0, len(pts_t), step):
                xy += [X(min(max(pts_t[k], t0), t1)), Y(pts_v[k])]
            if len(xy) >= 4:
                self.create_line(*xy, fill=col, width=2)
            ref_t = cursor if cursor is not None else t1
            k = bisect.bisect_right(ts, ref_t) - 1
            if k >= 0:
                self.create_text(w - R, top - 10, text="%s %s" % (fmt_val(vs[k]), units.get(name, "")), anchor="e",
                                 fill=col, font=("Segoe UI Semibold", BASE_FONT))
        for frac in (0, 0.25, 0.5, 0.75, 1):
            t = t0 + frac * span
            self.create_text(X(t), h - B + 13, text=(time_fmt(t) if time_fmt else "%g" % t) if t >= -0.05 else "",
                             fill=MUTED,
                             font=("Segoe UI", BASE_FONT - 2))
        if cursor is not None and t0 <= cursor <= t1:
            self.create_line(X(cursor), T, X(cursor), h - B, fill=FG, dash=(3, 3))


class Gauges(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.lbl = {}
        for i, (name, unit, _) in enumerate(GAUGES):
            card = ttk.Frame(self, style="Card.TFrame", padding=(12, 6))
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 6, 0))
            self.columnconfigure(i, weight=1)
            name_lbl = ttk.Label(card, text="%s (%s)" % (name, unit), style="GaugeName.TLabel")
            name_lbl.pack(anchor="w")
            lbl = ttk.Label(card, text="–", style="GaugeVal.TLabel")
            lbl.pack(anchor="w")
            self.lbl[name] = (lbl, name_lbl, unit)

    def set(self, name, val):
        if name in self.lbl:
            fmt = next(f for n, _, f in GAUGES if n == name)
            self.lbl[name][0].config(text=fmt % val if isinstance(val, (int, float)) else str(val))

    def relabel(self, labels):
        for name, (_, name_lbl, unit) in self.lbl.items():
            name_lbl.config(text="%s (%s)" % (labels.alias(name), unit))


# --------------------------------------------------------------------------- app
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        try:  # +10 % on every font (and point-based sizes)
            self.tk.call("tk", "scaling", float(self.tk.call("tk", "scaling")) * FONT_SCALE)
        except tk.TclError:
            pass
        self.title("%s %s  (read-only)" % (o.APP_NAME, o.__version__))
        self.geometry("1360x860")
        self.minsize(1000, 680)
        self.labels = Labels()
        self.results = queue.Queue()
        self.worker = Worker(self.results)
        self.t = None
        self.items = []          # ("P", pid) or ("T", toyota local id)
        self.live = False
        self.hist = {}           # name -> ([t], [v]) seconds since app start
        self.minmax = {}
        self.latest = {}
        self.item_of = {}        # reading name -> item
        self.t0 = time.time()
        self._gen = 0
        self._focus = []
        self._cycle = []
        self._slow_i = 0
        self._stamps = []
        self._dirty = False
        self._tick = 0
        self._static_done = set()
        self._off_items = set()
        self.rec = None
        self.pb = None
        self.pb_playing = False
        self.live_span = 30
        self.pb_span = 60
        try:
            self.iconbitmap(default=os.path.join(o.resource_dir(), "app.ico") if os.path.exists(
                os.path.join(o.resource_dir(), "app.ico")) else os.path.join(HERE, "..", "packaging", "app.ico"))
        except tk.TclError:
            pass
        apply_dark_theme(self)
        self._build()
        self.labels.listeners.append(lambda n: (self.gauges.relabel(self.labels), self.pb_gauges.relabel(self.labels)))
        self.gauges.relabel(self.labels)
        self.report_callback_exception = self._tk_error
        self.refresh_adapters()
        try:
            self.state("zoomed")
        except tk.TclError:
            pass
        self.after(20, self._pump)
        self.after(1000, self._keepalive_tick)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------------ layout
    def _build(self):
        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="Adapter").pack(side="left")
        self.adapter = ttk.Combobox(top, width=36, state="readonly")
        self.adapter.pack(side="left", padx=(6, 12))
        ttk.Label(top, text="Protocol").pack(side="left")
        self.proto = ttk.Combobox(top, width=30, state="readonly",
                                  values=[o.PROTOCOL_LABELS[k] for k in o.PROTOCOLS])
        self.proto.set(o.PROTOCOL_LABELS["auto"])
        self.proto.pack(side="left", padx=(6, 12))
        self.btn_conn = ttk.Button(top, text="Connect to car", command=self.toggle_connect, style="Accent.TButton")
        self.btn_conn.pack(side="left")
        more = ttk.Menubutton(top, text="More ▾")
        mm = tk.Menu(more, tearoff=0)
        mm.add_command(label="Refresh adapter list", command=self.refresh_adapters)
        mm.add_command(label="Test cable (no car needed)", command=self.test_cable)
        mm.add_command(label="Use a driver DLL…", command=self.add_dll)
        mm.add_command(label="ELM327 Wi-Fi adapter…", command=self.add_wifi)
        mm.add_separator()
        mm.add_command(label="Open recordings folder", command=lambda: os.startfile(REC_DIR) if os.path.isdir(REC_DIR)
                       else messagebox.showinfo("Recordings", "No recordings yet."))
        mm.add_separator()
        mm.add_command(label="About", command=self.about)
        more["menu"] = mm
        more.pack(side="left", padx=8)
        self.status = ttk.Label(top, text="● Not connected", foreground=MUTED)
        self.status.pack(side="right")

        self.nb = nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._build_live(nb)
        self._build_playback(nb)
        self._build_dtc(nb)
        self._build_health(nb)
        self._build_info(nb)
        lg = ttk.Frame(nb, padding=10)
        nb.add(lg, text="Log")
        self.log_txt = ScrolledText(lg, height=20, font=("Consolas", BASE_FONT - 1))
        dark_text(self.log_txt)
        self.log_txt.pack(fill="both", expand=True)
        self.log("%s %s (%d-bit). Read-only: only diagnostic read services are ever sent."
                 % (o.APP_NAME, o.__version__, struct.calcsize("P") * 8))
        self.log("Recordings: %s   Settings: %s" % (REC_DIR, o.data_dir()))

    def _build_live(self, nb):
        live = ttk.Frame(nb, padding=10)
        nb.add(live, text="Live data")
        r1 = ttk.Frame(live)
        r1.pack(fill="x")
        self.btn_live = ttk.Button(r1, text="▶ Start", command=self.toggle_live, state="disabled", width=9)
        self.btn_live.pack(side="left")
        self.btn_rec = ttk.Button(r1, text="● Record", command=self.toggle_record)
        self.btn_rec.pack(side="left", padx=8)
        self.mic_var = tk.BooleanVar(value=audio.available())
        ttk.Checkbutton(r1, text="Record sound (microphone)", variable=self.mic_var).pack(side="left", padx=4)
        self.rec_lbl = ttk.Label(r1, text="", foreground=RED)
        self.rec_lbl.pack(side="right")
        r2 = ttk.Frame(live)
        r2.pack(fill="x", pady=(8, 0))
        self.focus_var = tk.BooleanVar()
        ttk.Checkbutton(r2, text="Focus on selected rows", variable=self.focus_var,
                        command=self.update_focus).pack(side="left")
        ttk.Button(r2, text="Reset min/max", command=self.reset_minmax).pack(side="left", padx=12)
        ttk.Label(r2, text="Graph span").pack(side="left", padx=(8, 6))
        self.live_span_cb = ttk.Combobox(r2, width=7, state="readonly", values=[s for s, _ in SPANS])
        self.live_span_cb.set("30 s")
        self.live_span_cb.bind("<<ComboboxSelected>>",
                               lambda e: self._set_live_span(dict(SPANS)[self.live_span_cb.get()]))
        self.live_span_cb.pack(side="left")
        self.rate = ttk.Label(r2, text="", style="Muted.TLabel")
        self.rate.pack(side="right")
        self.gauges = Gauges(live)
        self.gauges.pack(fill="x", pady=(10, 0))
        pw = ttk.PanedWindow(live, orient="horizontal")
        pw.pack(fill="both", expand=True, pady=(10, 0))
        self.table = ReadingTable(pw, self, on_select=lambda: (self.update_focus(), self._mark_dirty()))
        self.table.on_poll_change = self._poll_changed
        pw.add(self.table, weight=3)
        self.graph = Graph(pw, on_zoom=self._zoom_live)
        self.graph.bind("<Configure>", lambda e: self._mark_dirty())
        pw.add(self.graph, weight=2)

    def _build_playback(self, nb):
        pb = ttk.Frame(nb, padding=10)
        nb.add(pb, text="Playback")
        bar = ttk.Frame(pb)
        bar.pack(fill="x")
        ttk.Button(bar, text="Open recording…", command=self.open_recording).pack(side="left")
        self.pb_file = ttk.Label(bar, text="No recording loaded. Record from the Live data tab, then open it here.",
                                 style="Muted.TLabel")
        self.pb_file.pack(side="left", padx=12)
        ttk.Button(bar, text="Export range to CSV…", command=self.export_range).pack(side="right")
        # transport
        ctl = ttk.Frame(pb)
        ctl.pack(fill="x", pady=(10, 0))
        ttk.Button(ctl, text="⏮", width=3, command=lambda: self.pb_seek(self.pb_start)).pack(side="left")
        self.btn_play = ttk.Button(ctl, text="▶ Play", width=9, command=self.pb_toggle, style="Accent.TButton")
        self.btn_play.pack(side="left", padx=6)
        ttk.Button(ctl, text="⏭", width=3, command=lambda: self.pb_seek(self.pb_end)).pack(side="left")
        ttk.Label(ctl, text="Speed").pack(side="left", padx=(18, 6))
        self.pb_speed = ttk.Combobox(ctl, width=6, state="readonly",
                                     values=["0.25x", "0.5x", "1x", "2x", "5x", "10x", "30x", "60x"])
        self.pb_speed.set("1x")
        self.pb_speed.bind("<<ComboboxSelected>>", lambda e: self._pb_audio_resync())
        self.pb_speed.pack(side="left")
        self.pb_loop = tk.BooleanVar()
        ttk.Checkbutton(ctl, text="Loop", variable=self.pb_loop).pack(side="left", padx=14)
        self.pb_sound = tk.BooleanVar(value=True)
        self.pb_sound_cb = ttk.Checkbutton(ctl, text="Sound", variable=self.pb_sound,
                                           command=self._pb_audio_resync)
        self.pb_sound_cb.pack(side="left")
        self.pb_sound_lbl = ttk.Label(ctl, text="", style="Muted.TLabel")
        self.pb_sound_lbl.pack(side="left", padx=8)
        self.pb_span_cb = ttk.Combobox(ctl, width=8, state="readonly", values=[s for s, _ in SPANS] + ["Range"])
        self.pb_span_cb.set("1 min")
        self.pb_span_cb.bind("<<ComboboxSelected>>", lambda e: self._pb_span_changed())
        self.pb_span_cb.pack(side="right")
        ttk.Label(ctl, text="Graph span").pack(side="right", padx=6)
        # timeline
        tl = ttk.Frame(pb)
        tl.pack(fill="x", pady=(10, 0))
        self.pb_time = ttk.Label(tl, text="0:00.0 / 0:00.0", width=20)
        self.pb_time.pack(side="left")
        self.pb_scale = ttk.Scale(tl, from_=0, to=1, orient="horizontal", command=self._pb_scale_moved)
        self.pb_scale.pack(side="left", fill="x", expand=True)
        # range
        rg = ttk.Frame(pb)
        rg.pack(fill="x", pady=(8, 0))
        ttk.Label(rg, text="Play range:  start").pack(side="left")
        self.pb_start_e = ttk.Entry(rg, width=10)
        self.pb_start_e.pack(side="left", padx=6)
        ttk.Button(rg, text="◀ set to playhead", command=lambda: self.pb_set_range(start=self.pb_pos)
                   ).pack(side="left")
        ttk.Label(rg, text="stop").pack(side="left", padx=(18, 0))
        self.pb_end_e = ttk.Entry(rg, width=10)
        self.pb_end_e.pack(side="left", padx=6)
        ttk.Button(rg, text="set to playhead ▶", command=lambda: self.pb_set_range(end=self.pb_pos)
                   ).pack(side="left")
        ttk.Button(rg, text="Apply typed times", command=self.pb_apply_entries).pack(side="left", padx=(18, 6))
        ttk.Button(rg, text="Whole recording", command=lambda: self.pb_set_range(0, self.pb["dur"] if self.pb else 0)
                   ).pack(side="left")
        self.pb_gauges = Gauges(pb)
        self.pb_gauges.pack(fill="x", pady=(10, 0))
        pw = ttk.PanedWindow(pb, orient="horizontal")
        pw.pack(fill="both", expand=True, pady=(10, 0))
        self.pb_table = ReadingTable(pw, self, on_select=self._pb_draw, with_poll=False)
        pw.add(self.pb_table, weight=3)
        self.pb_graph = Graph(pw, on_zoom=self._zoom_pb, on_seek=self.pb_seek)
        self.pb_graph.bind("<Configure>", lambda e: self._pb_draw())
        pw.add(self.pb_graph, weight=2)
        self.pb_pos = self.pb_start = self.pb_end = 0.0
        self._pb_last = None
        self._pb_scale_lock = False
        self.player = None
        self._resync_job = None

    def _build_dtc(self, nb):
        dtc = ttk.Frame(nb, padding=10)
        nb.add(dtc, text="Fault codes")
        bar = ttk.Frame(dtc)
        bar.pack(fill="x")
        self.btn_dtc = ttk.Button(bar, text="Read engine fault codes + freeze frame", command=self.read_dtcs,
                                  state="disabled")
        self.btn_dtc.pack(side="left")
        self.btn_srs = ttk.Button(bar, text="Scan other modules (K-line)", command=self.read_srs, state="disabled")
        self.btn_srs.pack(side="left", padx=6)
        ttk.Label(bar, text="Read-only: this app cannot clear codes.", style="Muted.TLabel").pack(side="left", padx=10)
        self.dtc_tree = ttk.Treeview(dtc, columns=("type", "desc"), height=8)
        for c, w, txt in (("#0", 220, "Code / item"), ("type", 140, "Type / value"),
                          ("desc", 560, "Meaning")):
            self.dtc_tree.heading(c, text=txt)
            self.dtc_tree.column(c, width=w)
        self.dtc_tree.pack(fill="both", expand=True, pady=10)
        self.mil_lbl = ttk.Label(dtc, text="")
        self.mil_lbl.pack(anchor="w")

    def _build_health(self, nb):
        hf = ttk.Frame(nb, padding=10)
        nb.add(hf, text="Health check")
        bar = ttk.Frame(hf)
        bar.pack(fill="x")
        self.btn_health = ttk.Button(bar, text="Run all checks", command=self.read_health, state="disabled",
                                     style="Accent.TButton")
        self.btn_health.pack(side="left")
        ttk.Label(bar, text="Readiness monitors, O2 sensor tests, on-board tests and Toyota extras (~15 s).",
                  style="Muted.TLabel").pack(side="left", padx=12)
        self.health = ttk.Treeview(hf, columns=("value", "limits", "verdict"), height=20)
        for c, w, txt in (("#0", 360, "Check"), ("value", 160, "Value"), ("limits", 220, "Limits"),
                          ("verdict", 120, "Result")):
            self.health.heading(c, text=txt)
            self.health.column(c, width=w)
        self.health.tag_configure("pass", foreground=GREEN)
        self.health.tag_configure("bad", foreground=RED)
        self.health.tag_configure("warn", foreground=ORANGE)
        self.health.tag_configure("sec", foreground=ACC)
        self.health.pack(fill="both", expand=True, pady=10)

    def _build_info(self, nb):
        info = ttk.Frame(nb, padding=10)
        nb.add(info, text="Vehicle / cable info")
        self.btn_info = ttk.Button(info, text="Read vehicle info", command=self.read_info, state="disabled")
        self.btn_info.pack(anchor="w")
        self.info_txt = ScrolledText(info, height=20, font=("Consolas", BASE_FONT))
        dark_text(self.info_txt)
        self.info_txt.pack(fill="both", expand=True, pady=6)

    # ------------------------------------------------------------- helpers
    def _tk_error(self, *exc):
        import traceback
        self.log("INTERNAL ERROR (please report):\n" + "".join(traceback.format_exception(*exc)))

    def _connection_lost(self, err):
        """Cable unplugged / ignition off / ECU gone: drop the connection once, quietly (no dialog storm)."""
        t, self.t = self.t, None
        self.live = False
        self._gen += 1
        if t is None:
            return
        self.log("Connection lost: %s" % err)

        def close_quietly():
            try:
                t.close()
            except Exception:
                pass
        self.worker.submit(close_quietly, None)
        self._connected(False)
        self.set_status("Connection lost (cable unplugged or ignition off) - press Connect to car", RED)

    def _keepalive_tick(self):
        """While connected but not polling, keep K-line sessions alive (they close after ~5 s of silence)."""
        t = self.t
        if t is not None and not self.live and self.worker.q.empty():
            def ka():
                if self.t is t and not self.live:
                    n = getattr(t, "reinits", 0)
                    t.keepalive()
                    return getattr(t, "reinits", 0) - n
                return 0
            def ok(r):
                if r:
                    self.log("Connection re-established (session had timed out)")
            ok.on_error = self._connection_lost
            self.worker.submit(ka, ok)
        self.after(1000, self._keepalive_tick)

    def log(self, msg):
        self.log_txt.insert("end", "%s  %s\n" % (datetime.now().strftime("%H:%M:%S"), msg))
        self.log_txt.see("end")

    def set_status(self, text, color):
        self.status.config(text="● " + text, foreground=color)

    def _mark_dirty(self):
        self._dirty = True

    def _pump(self):
        try:
            while True:
                cb, res, err = self.results.get_nowait()
                if err is not None:
                    self.log("ERROR: %s" % err)
                    if cb and getattr(cb, "on_error", None):
                        cb.on_error(err)
                    elif not self.live and time.time() - getattr(self, "_last_err_box", 0) > 5:
                        self._last_err_box = time.time()
                        messagebox.showerror("Error", str(err))
                elif cb:
                    try:
                        cb(res)
                    except Exception:
                        import traceback
                        self.log("INTERNAL ERROR (please report):\n" + traceback.format_exc())
        except queue.Empty:
            pass
        self._tick += 1
        if self._dirty or (self.live and self._tick % 10 == 0):
            self._dirty = False
            self.draw_live_graph()
        if self.rec and self._tick % 25 == 0:
            el = time.time() - self.rec.t0
            try:
                size = os.path.getsize(self.rec.path) / 1e6
            except OSError:
                size = 0
            try:
                size += os.path.getsize(self.rec.wav_path) / 1e6 if self.rec.mic else 0
            except OSError:
                pass
            self.rec_lbl.config(text="● REC %s  ·  %d samples%s  ·  %.1f MB" % (
                fmt_t(el), self.rec.rows, "  ·  sound on" if self.rec.mic else "", size))
        self.after(20, self._pump)

    def refresh_adapters(self):
        self.adapters = ([("j2534", d) for d in o.mvci_devices()] +
                         [("j2534", d) for d in o.list_j2534_devices()] +
                         [("elm", p) for p in o.find_elm_ports()] +
                         [("elm", "tcp://192.168.0.10:35000")])
        labels = self._adapter_labels()
        self.adapter["values"] = labels
        if labels:
            self.adapter.current(0)
        self.log("Found adapters: " + (", ".join(labels) or "none"))

    def add_dll(self):
        fn = filedialog.askopenfilename(title="Pick a J2534 driver DLL", filetypes=[("DLL", "*.dll"), ("All", "*.*")])
        if not fn:
            return
        d = {"name": os.path.basename(fn) + " (manual)", "dll": fn, "protocols": []}
        self.adapters.insert(0, ("j2534", d))
        self.adapter["values"] = self._adapter_labels()
        self.adapter.current(0)

    def proto_key(self):
        lbl = self.proto.get()
        return next((k for k, v in o.PROTOCOL_LABELS.items() if v == lbl), "auto")

    def add_wifi(self):
        from tkinter import simpledialog
        addr = simpledialog.askstring("ELM327 Wi-Fi", "Join the adapter's Wi-Fi network first, then enter its "
                                      "address (host:port):", initialvalue="192.168.0.10:35000", parent=self)
        if not addr:
            return
        port = "tcp://" + addr.strip().replace("tcp://", "")
        self.adapters.insert(0, ("elm", port))
        self.adapter["values"] = self._adapter_labels()
        self.adapter.current(0)

    def about(self):
        messagebox.showinfo("About", "%s %s\n\nRead-only OBD-II reader: live data, recording with sound, playback, "
                            "fault codes, readiness and on-board tests.\n\nNever clears codes or writes to the car.\n\n"
                            "Settings: %s\nRecordings: %s\n\nIncludes the open-source Mini-VCI J2534 driver by "
                            "falcon35180 (MIT licence)." % (o.APP_NAME, o.__version__, o.data_dir(), REC_DIR))

    def _adapter_labels(self):
        return ["J2534: " + d["name"] if k == "j2534" else
                ("ELM327 Wi-Fi: " + d[6:] if d.startswith("tcp://") else "ELM327: " + d) for k, d in self.adapters]

    def selected(self):
        i = self.adapter.current()
        if i < 0:
            raise RuntimeError("No adapter selected (is the driver installed / cable plugged in?)")
        return self.adapters[i]

    # ------------------------------------------------------------ cable / connect
    def test_cable(self):
        try:
            kind, d = self.selected()
        except RuntimeError as e:
            return messagebox.showwarning("No adapter", str(e))
        if self.t:
            return messagebox.showinfo("Busy", "Disconnect from the car first.")
        if kind != "j2534":
            return messagebox.showinfo("Test cable", "Cable test is for J2534 cables.")

        def done(info):
            lines = ["%s: %s" % (k, v) for k, v in info.items()]
            self.log("Cable test: " + "; ".join(lines))
            self.show_info("CABLE TEST\n" + "\n".join(lines) + "\n\nCable OK.")
            self.set_status("Cable OK", GREEN)
        self.worker.submit(lambda: o.j2534_probe(d), done)

    def show_info(self, text):
        self.info_txt.delete("1.0", "end")
        self.info_txt.insert("end", text)
        self.nb.select(4)

    def toggle_connect(self):
        if self.t:
            self.live = False
            t, self.t = self.t, None
            self.worker.submit(t.close, lambda _: self.log("Disconnected"))
            self._connected(False)
            return
        try:
            kind, d = self.selected()
        except RuntimeError as e:
            return messagebox.showwarning("No adapter", str(e))
        proto = self.proto_key()
        self.set_status("Connecting… (up to ~15 s)", ORANGE)
        self.btn_conn.config(state="disabled")

        def connect():
            t = o.J2534Transport(d, proto) if kind == "j2534" else o.ELM327Transport(d, None, proto)
            try:
                sup = o.supported_pids(t)
                toy = o.discover_extras(t)
            except Exception:
                t.close()
                raise
            return t, sup, toy

        def done(res):
            self.t, sup, toy = res
            self.items = [("P", p) for p in sorted(o.PIDS) if p in sup] + [("T", lid) for lid in toy]
            self.log("Connected: %s - %d standard PIDs, %d manufacturer extra IDs" % (self.t.description,
                                                                                  len(self.items) - len(toy), len(toy)))
            self._connected(True)
            if self.rec:
                self.rec.write("_event", "connected: " + self.t.description, "")
            if not self.live:
                self.toggle_live()  # start showing readings straight away

        done.on_error = lambda e: (self._connected(False), messagebox.showerror("Connect failed", str(e)))
        self.worker.submit(connect, done)

    def _connected(self, on):
        st = "normal" if on else "disabled"
        for b in (self.btn_live, self.btn_dtc, self.btn_info, self.btn_health, self.btn_srs):
            b.config(state=st)
        self.btn_conn.config(state="normal", text="Disconnect" if on else "Connect to car")
        self.btn_live.config(text="▶ Start")
        if on:
            self.set_status(self.t.description, GREEN)
        else:
            self.set_status("Not connected", MUTED)

    # ------------------------------------------------------------------ live
    def toggle_live(self):
        self.live = not self.live
        self.btn_live.config(text="■ Stop" if self.live else "▶ Start")
        if self.live:
            self._gen += 1
            self._cycle = [it for it in self.items if it not in self._off_items]  # first pass, then prioritise
            self._stamps = []
            self._static_done = set()
            self.update_focus()
            self._submit_step(self._gen)

    def apply_order(self, src):
        for tbl in (self.table, self.pb_table):
            if tbl is not src:
                tbl.apply_order()

    def _poll_changed(self):
        names_of = {}
        for name, it in self.item_of.items():
            names_of.setdefault(it, []).append(name)
        self._off_items = {it for it, names in names_of.items() if all(self.labels.is_off(n) for n in names)}
        self._cycle = []
        n_on = len([it for it in self.items if it not in self._off_items])
        self.log("Polling %d of %d readings groups" % (n_on, len(self.items)))

    def poll_only_selected(self):
        sel = set(self.table.selection())
        for name in self.table.tree.get_children():
            self.labels.set_off(name, name not in sel)
            self.table._relabel(name)
        self.table._restripe()
        self._poll_changed()

    def poll_all(self):
        for name in self.table.tree.get_children():
            self.labels.set_off(name, False)
            self.table._relabel(name)
        self.table._restripe()
        self._poll_changed()

    def update_focus(self):
        if not self.focus_var.get():
            self._focus = []
            return
        items = []
        for name in self.table.selection():
            it = self.item_of.get(name)
            if it is not None and it not in items:
                items.append(it)
        self._focus = items

    def _next_item(self):
        # worker thread: focus list wins; else all fast PIDs each cycle + one slow item in rotation
        if self._focus:
            self._slow_i += 1
            return self._focus[self._slow_i % len(self._focus)], False
        if not self._cycle:
            items = [it for it in self.items if it not in self._off_items] or list(self.items)
            fast = [it for it in items if it[0] == "P" and it[1] in FAST_PIDS]
            slow = [it for it in items if it not in fast and
                    not (it[0] == "P" and it[1] in STATIC_PIDS and it in self._static_done)]
            self._cycle = fast + ([slow[self._slow_i % len(slow)]] if slow else [])
            self._slow_i += 1
            if not self._cycle:
                self._cycle = list(self.items)
        return self._cycle.pop(0), not self._cycle

    def _read_item(self, t, it):
        kind, k = it
        if kind == "P":
            n, fn = o.PIDS[k]
            d = o.pick(t.request(bytes([0x01, k]), 0.6), k)
            if k in STATIC_PIDS and d is not None:
                self._static_done.add(it)
            return fn(d[:n]) if d is not None and len(d) >= n else []
        d = o.read_toyota_extra(t, k)
        if d is None:
            return []
        name = "Toyota 21 %02X" % k
        if len(d) <= 2:
            return [(name, int.from_bytes(d, "big"), "raw")]
        return [(name, int.from_bytes(d, "big"), "raw"),
                (name + " bits", " ".join("{:08b}".format(b) for b in d), "")]

    def _submit_step(self, gen):
        t = self.t

        def step():
            if not (self.live and self.t is t and gen == self._gen):
                return None
            it, end = self._next_item()
            rows = self._read_item(t, it)
            self._submit_step(gen)
            return it, rows, end, time.time()

        def done(res):
            if res is None:
                return
            it, rows, end, ts = res
            new = False
            for name, _, _ in rows:
                if name not in self.item_of:
                    new = True
                self.item_of[name] = it
            if new and any(self.labels.is_off(n) for n, _, _ in rows):
                self._poll_changed()
            self._stamps.append(time.time())
            self._stamps = self._stamps[-60:]
            if rows:
                self.update_rows(rows, ts)
            n = getattr(self.t, "reinits", 0) if self.t else 0
            if n != getattr(self, "_seen_reinits", 0):
                self._seen_reinits = n
                self.log("Connection re-established (the car had stopped answering)")
            if len(self._stamps) > 1:
                rate = (len(self._stamps) - 1) / (self._stamps[-1] - self._stamps[0] + 1e-9)
                self.rate.config(text="%.1f reads/s%s" % (rate, "  ·  focus" if self._focus else ""))

        done.on_error = self._connection_lost
        self.worker.submit(step, done)

    def update_rows(self, rows, ts, record=True):
        now = ts - self.t0
        sel = set(self.table.selection())
        for name, val, unit in rows:
            mn = mx = ""
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                tl, vl = self.hist.setdefault(name, ([], []))
                tl.append(now)
                vl.append(val)
                if len(tl) > HIST_MAX:
                    del tl[:HIST_MAX // 8]
                    del vl[:HIST_MAX // 8]
                lo, hi = self.minmax.get(name, (val, val))
                lo, hi = min(lo, val), max(hi, val)
                self.minmax[name] = (lo, hi)
                mn, mx = lo, hi
                if name in sel:
                    self._dirty = True
            self.latest[name] = (val, unit)
            self.table.set_row(name, val, unit, mn, mx)
            self.gauges.set(name, val)
            if self.rec and record and not self.labels.is_off(name):
                self.rec.write(name, val, unit, ts)

    def reset_minmax(self):
        self.minmax.clear()
        for name, (val, unit) in self.latest.items():
            self.table.set_row(name, val, unit)

    def _set_live_span(self, s):
        self.live_span = s
        for lbl, v in SPANS:
            if v == s:
                self.live_span_cb.set(lbl)
        self._dirty = True

    def _zoom_live(self, direction):
        vals = [v for _, v in SPANS]
        i = min(range(len(vals)), key=lambda k: abs(vals[k] - self.live_span))
        self._set_live_span(vals[max(0, min(len(vals) - 1, i + direction))])

    def draw_live_graph(self):
        names = [n for n in self.table.selection() if n in self.hist][:6]
        now = time.time() - self.t0
        self.graph.plot(names, lambda n: self.hist.get(n, ([], [])), self.labels.alias, self.table.units,
                        now - self.live_span, now, time_fmt=lambda t: "now" if abs(t - now) < 0.5 else
                        "-%ds" % round(now - t),
                        hint="Select up to 6 readings (Ctrl+click) to graph them.\n"
                             "Mouse wheel on the graph changes the time span.\n"
                             "Tick Focus to poll only the selected readings (fastest).")

    # ------------------------------------------------------------- recording
    def toggle_record(self):
        if self.rec:
            r, self.rec = self.rec, None
            r.close()
            self.btn_rec.config(text="● Record", style="TButton")
            self.rec_lbl.config(text="")
            self.log("Recording saved: %s (%d samples)" % (r.path, r.rows))
            if messagebox.askyesno("Recording saved", "Saved %d samples to\n%s\n\nOpen it in Playback now?"
                                   % (r.rows, r.path)):
                self.load_pb(r.path)
            return
        meta = {"adapter": self.adapter.get(), "connection": self.t.description if self.t else "not connected"}
        try:
            self.rec = Recorder(meta)
        except OSError as e:
            return messagebox.showerror("Cannot record", str(e))
        self.btn_rec.config(text="■ Stop recording", style="Rec.TButton")
        self.log("Recording to " + self.rec.path)
        if self.mic_var.get():
            rec = self.rec

            def on_level(t, db):  # audio thread
                rec.write("Mic level", db, "dBFS", t)
                self.results.put((self._mic_gui, (t, db), None))
            try:
                rec.start_mic(on_level)
                self.log("Recording sound to " + rec.wav_path)
            except Exception as e:
                self.log("Sound recording unavailable: %s" % e)
                messagebox.showwarning("Microphone", "Recording data without sound:\n%s" % e)
        if self.t and not self.live:
            self.toggle_live()

    def _mic_gui(self, res):
        t, db = res
        self.update_rows([("Mic level", db, "dBFS")], t, record=False)

    # ------------------------------------------------------------- playback
    def open_recording(self):
        fn = filedialog.askopenfilename(initialdir=REC_DIR if os.path.isdir(REC_DIR) else HERE,
                                        filetypes=[("OBD recordings", "*.csv"), ("All", "*.*")])
        if fn:
            self.load_pb(fn)

    def load_pb(self, path):
        try:
            self.pb = load_recording(path)
        except Exception as e:
            return messagebox.showerror("Cannot open recording", str(e))
        p = self.pb
        self.pb_table.clear()
        self.pb_file.config(text="%s  ·  %s  ·  %s  ·  %d readings" % (
            os.path.basename(path), p["meta"].get("started", ""), fmt_t(p["dur"]), len(p["series"]) + len(p["texts"])),
            style="TLabel")
        for name in sorted(p["series"]) + sorted(p["texts"]):
            self.pb_table.set_row(name, "", p["units"].get(name, ""))
        self.pb_table.apply_order()
        self.pb_scale.configure(to=max(p["dur"], 0.1))
        if self.player:
            self.player.stop()
        self.player = None
        if p.get("audio"):
            try:
                self.player = audio.WavPlayer(p["audio"])
                self.pb_sound_lbl.config(text="(sound recorded · plays at 1x speed)")
            except Exception as e:
                self.pb_sound_lbl.config(text="(sound file unreadable: %s)" % e)
        else:
            self.pb_sound_lbl.config(text="(no sound in this recording)")
        self.pb_set_range(0, p["dur"])
        self.pb_seek(0)
        self.nb.select(1)
        self.log("Loaded recording %s (%s)" % (path, fmt_t(p["dur"])))

    def pb_set_range(self, start=None, end=None):
        if not self.pb:
            return
        if start is not None:
            self.pb_start = max(0.0, min(start, self.pb["dur"]))
        if end is not None:
            self.pb_end = max(0.0, min(end, self.pb["dur"]))
        if self.pb_end <= self.pb_start:
            self.pb_end = min(self.pb["dur"], self.pb_start + 1)
        for e, v in ((self.pb_start_e, self.pb_start), (self.pb_end_e, self.pb_end)):
            e.delete(0, "end")
            e.insert(0, fmt_t(v))
        self._pb_range_minmax()
        self.pb_seek(min(max(self.pb_pos, self.pb_start), self.pb_end))

    def pb_apply_entries(self):
        try:
            self.pb_set_range(parse_t(self.pb_start_e.get()), parse_t(self.pb_end_e.get()))
        except ValueError:
            messagebox.showwarning("Time format", "Use seconds or m:ss, e.g. 90 or 1:30 or 1:02:30")

    def _pb_range_minmax(self):
        self._pb_mm = {}
        for name, (ts, vs) in self.pb["series"].items():
            a, b = bisect.bisect_left(ts, self.pb_start), bisect.bisect_right(ts, self.pb_end)
            if b > a:
                self._pb_mm[name] = (min(vs[a:b]), max(vs[a:b]))

    def pb_toggle(self):
        if not self.pb:
            return
        self.pb_playing = not self.pb_playing
        self.btn_play.config(text="⏸ Pause" if self.pb_playing else "▶ Play")
        if self.pb_playing:
            if self.pb_pos >= self.pb_end:
                self.pb_seek(self.pb_start, user=False)
            self._pb_last = time.time()
            self._pb_audio_resync()
            self.after(50, self._pb_tick)
        elif self.player:
            self.player.stop()

    def _pb_audio_ok(self):
        return (self.player is not None and self.pb_playing and self.pb_sound.get()
                and self.pb_speed.get() == "1x")

    def _pb_audio_resync(self):
        self._resync_job = None
        if not self.player:
            return
        if not self._pb_audio_ok():
            self.player.stop()
            return
        self.player.play_from(self.pb_pos - self.pb["audio_off"])

    def _pb_tick(self):
        if not self.pb_playing:
            return
        now = time.time()
        speed = float(self.pb_speed.get().rstrip("x"))
        pos = self.pb_pos + (now - self._pb_last) * speed
        self._pb_last = now
        wrapped = False
        if pos >= self.pb_end:
            if self.pb_loop.get():
                pos, wrapped = self.pb_start, True
            else:
                pos = self.pb_end
                self.pb_playing = False
                self.btn_play.config(text="▶ Play")
                if self.player:
                    self.player.stop()
        self.pb_seek(pos, user=False)
        if self._pb_audio_ok() and not self._resync_job:
            a = pos - self.pb["audio_off"]
            if wrapped or self.player.until is None or a >= self.player.until - 0.05:
                self.player.play_from(a)
        if self.pb_playing:
            self.after(50, self._pb_tick)

    def _pb_scale_moved(self, v):
        if not self._pb_scale_lock and self.pb:
            self.pb_seek(float(v), from_scale=True)

    def pb_seek(self, pos, from_scale=False, user=True):
        if not self.pb:
            return
        if user and self.pb_playing and self.player:
            self.player.stop()
            if self._resync_job:
                self.after_cancel(self._resync_job)
            self._resync_job = self.after(250, self._pb_audio_resync)
        self.pb_pos = max(0.0, min(pos, self.pb["dur"]))
        if not from_scale:
            self._pb_scale_lock = True
            self.pb_scale.set(self.pb_pos)
            self._pb_scale_lock = False
        self.pb_time.config(text="%s / %s" % (fmt_t(self.pb_pos), fmt_t(self.pb["dur"])))
        p = self.pb
        for src in (p["series"], p["texts"]):
            for name, (ts, vs) in src.items():
                k = bisect.bisect_right(ts, self.pb_pos) - 1
                val = vs[k] if k >= 0 else ""
                mn, mx = self._pb_mm.get(name, ("", ""))
                self.pb_table.set_row(name, val, p["units"].get(name, ""), mn, mx)
                if k >= 0:
                    self.pb_gauges.set(name, val)
        self._pb_draw()

    def _pb_span_changed(self):
        v = self.pb_span_cb.get()
        self.pb_span = None if v == "Range" else dict(SPANS)[v]
        self._pb_draw()

    def _zoom_pb(self, direction):
        vals = [v for _, v in SPANS]
        cur = self.pb_span or (self.pb_end - self.pb_start)
        i = min(range(len(vals)), key=lambda k: abs(vals[k] - cur))
        self.pb_span = vals[max(0, min(len(vals) - 1, i + direction))]
        self.pb_span_cb.set(next(lbl for lbl, v in SPANS if v == self.pb_span))
        self._pb_draw()

    def _pb_draw(self):
        if not self.pb:
            self.pb_graph.plot([], None, None, {}, 0, 1, hint="Open a recording to play it back.")
            return
        names = [n for n in self.pb_table.selection() if n in self.pb["series"]][:6]
        if self.pb_span is None:
            t0, t1 = self.pb_start, self.pb_end
        else:
            t0 = self.pb_pos - self.pb_span * 0.75
            t1 = t0 + self.pb_span
        self.pb_graph.plot(names, lambda n: self.pb["series"][n], self.labels.alias, self.pb["units"], t0, t1,
                           cursor=self.pb_pos, time_fmt=fmt_t,
                           hint="Select up to 6 readings (Ctrl+click) to graph them.\n"
                                "Click the graph to jump there; mouse wheel zooms.")

    def export_range(self):
        if not self.pb:
            return
        fn = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")],
                                          initialfile="export_%s-%s.csv" % (fmt_t(self.pb_start).replace(":", "m"),
                                                                            fmt_t(self.pb_end).replace(":", "m")))
        if not fn:
            return
        p = self.pb
        names = sorted(p["series"]) + sorted(p["texts"])
        with open(fn, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["t"] + ["%s [%s]" % (self.labels.alias(n), p["units"].get(n, "")) for n in names])
            t = self.pb_start
            while t <= self.pb_end + 1e-9:
                row = ["%.2f" % t]
                for n in names:
                    ts, vs = p["series"].get(n) or p["texts"][n]
                    k = bisect.bisect_right(ts, t) - 1
                    row.append(vs[k] if k >= 0 else "")
                w.writerow(row)
                t += 0.5
        self.log("Exported %s" % fn)

    # ------------------------------------------------------- dtc / health / info
    def _pause_live(self):
        was = self.live
        self.live = False
        self._gen += 1
        return was

    def _resume_live(self, was):
        if was and self.t:
            self.live = False
            self.toggle_live()
        elif not was:
            self.btn_live.config(text="▶ Start")

    def read_dtcs(self):
        t, was = self.t, self._pause_live()

        def work():
            stored = o.parse_dtcs(t.request(b"\x03", 2.0), 0x43, t.is_can)
            pending = o.parse_dtcs(t.request(b"\x07", 2.0), 0x47, t.is_can)
            mil = o.pick(t.request(b"\x01\x01"), 0x01)
            ff = o.read_freeze_frame(t)
            return stored, pending, mil, ff

        def done(res):
            stored, pending, mil, (ff_dtc, ff_rows) = res
            tr = self.dtc_tree
            tr.delete(*tr.get_children())
            for typ, codes in (("Stored", stored), ("Pending", pending)):
                for cde in codes:
                    tr.insert("", "end", text=cde, values=(typ, DTC_TEXT.get(
                        cde, "manufacturer-specific - look up" if cde[1] != "0" else "generic code - look up")))
            if not stored and not pending:
                tr.insert("", "end", text="—", values=("", "No engine fault codes"))
            if ff_dtc:
                sec = tr.insert("", "end", text="Freeze frame for " + ff_dtc, open=True,
                                values=("", "Engine conditions at the moment the code was set"))
                for n, v, u in ff_rows:
                    tr.insert(sec, "end", text=self.labels.alias(n), values=("%s %s" % (fmt_val(v), u), ""))
            else:
                tr.insert("", "end", text="Freeze frame", values=("none stored", "Saved only when a code sets"))
            if mil:
                self.mil_lbl.config(text="Check-engine light: %s   |   ECU reports %d code(s)"
                                    % ("ON" if mil[0] & 0x80 else "OFF", mil[0] & 0x7F))
            self.log("DTCs stored=%s pending=%s freeze=%s" % (stored, pending, ff_dtc))
            if self.rec:
                self.rec.write("_event", "DTC read: stored=%s pending=%s" % (stored or "none", pending or "none"), "")
            self._resume_live(was)
        done.on_error = lambda e: (messagebox.showerror("Read failed", str(e)), self._resume_live(was))
        self.worker.submit(work, done)

    def read_srs(self):
        """Other modules on the K-line (airbag, ABS, body, radio...) via KWP2000. J2534 cables only."""
        kind, d = self.selected()
        if kind != "j2534" or (self.t and self.t.is_can):
            return messagebox.showinfo("Other modules", "Module scanning works on K-line cars with a J2534 cable. "
                                       "This connection is %s." % (self.t.description if self.t else "not open"))
        saved = self.labels.d.get("_modules", [])
        full = True
        if saved:
            ans = messagebox.askyesnocancel("Other modules", "Re-read the %d module(s) found last time (~10 s)?\n\n"
                                            "Yes = quick re-read   ·   No = full scan of all addresses (~3-4 min)"
                                            % len(saved))
            if ans is None:
                return
            full = not ans
        elif not messagebox.askyesno("Other modules", "Scan all K-line addresses for other modules (airbag, "
                                     "ABS, body...)? Takes ~3-4 min; live data stops meanwhile. Read-only."):
            return
        t, was = self.t, self._pause_live()
        proto = self.proto_key()

        def progress(n, total, addr):
            self.results.put((lambda _: self.set_status("Scanning modules %d/%d (address %02X)…" % (n, total, addr),
                                                        ORANGE), None, None))

        def work():
            t.close()
            res = o.scan_kwp_modules(d, None if full else saved, progress)
            t2 = o.J2534Transport(d, proto)
            return res, t2

        def done(r):
            res, t2 = r
            self.t = t2
            self.set_status(self.t.description, GREEN)
            tr = self.dtc_tree
            if full:
                self.labels.d["_modules"] = sorted(res)
                self.labels._save()
            if not res:
                tr.insert("", "end", text="Other modules", values=("none answered", "K-line KWP2000 scan"))
            for addr, data in sorted(res.items()):
                sec = tr.insert("", "end", text="Module 0x%02X" % addr, open=True,
                                values=(o.KNOWN_KWP_MODULES.get(addr, "unknown type"), "KWP2000 on the K-line"))
                for k, v in data.items():
                    tr.insert(sec, "end", text=k, values=(v, ""))
            self.log("Modules: %s" % res)
            if self.rec:
                self.rec.write("_event", "modules read: %s" % res, "")
            self._resume_live(was)

        def failed(e):
            self.t = None
            self._connected(False)
            messagebox.showerror("Module scan failed", "%s\n\nPress Connect to car again." % e)
        done.on_error = failed
        self.worker.submit(work, done)

    def read_health(self):
        t, was = self.t, self._pause_live()

        def work():
            out = {}
            d = o.pick(t.request(b"\x01\x01"), 0x01)
            out["ready"] = o.decode_readiness(d) if d and len(d) >= 4 else []
            out["mil"] = d
            out["o2"] = o.read_o2_tests(t) if not t.is_can else []
            out["m6"] = o.read_mode06(t)
            out["toy"] = [(it[1], o.read_toyota_extra(t, it[1])) for it in self.items if it[0] == "T"]
            return out

        def done(r):
            h = self.health
            h.delete(*h.get_children())
            mil = r["mil"]
            s = h.insert("", "end", text="Readiness monitors (emissions self-tests)", open=True, tags=("sec",),
                         values=("MIL %s, %d code(s)" % ("ON" if mil and mil[0] & 0x80 else "OFF",
                                                         mil[0] & 0x7F if mil else 0), "", ""))
            for name, st in r["ready"]:
                if st == "n/a":
                    continue
                h.insert(s, "end", text=name, values=(st, "", "PASS" if st == "complete" else "not run yet"),
                         tags=("pass" if st == "complete" else "warn",))
            s = h.insert("", "end", text="O2 sensor tests (mode 05)", open=True, tags=("sec",), values=("", "", ""))
            for sensor, name, val, lo, hi, unit, verdict in r["o2"]:
                lim = "%s – %s %s" % (lo, hi, unit) if lo != "" else ""
                h.insert(s, "end", text="%s: %s" % (sensor, name), values=("%s %s" % (val, unit), lim, verdict),
                         tags=("pass" if verdict == "PASS" else ("warn" if verdict else ""),))
            s = h.insert("", "end", text="On-board test results (mode 06, manufacturer units)", open=True,
                         tags=("sec",), values=("", "", ""))
            for tid, cid, val, ltype, lim, verdict in r["m6"]:
                h.insert(s, "end", text="Test %s / component %s" % (tid, cid), values=(val, "%s %s" % (ltype, lim),
                         verdict), tags=("pass" if verdict == "PASS" else "bad",))
            s = h.insert("", "end", text="Manufacturer extra data (mode 21, meaning unverified)", open=True,
                         tags=("sec",), values=("", "", ""))
            for lid, data in r["toy"]:
                if data is not None:
                    h.insert(s, "end", text="Local ID %02X" % lid,
                             values=(data.hex(" ").upper(), " ".join("{:08b}".format(b) for b in data), ""))
            fails = sum(1 for x in r["m6"] if x[5] != "PASS")
            self.log("Health check done: %d readiness, %d O2 tests, %d mode-06 results (%d fail)"
                     % (len(r["ready"]), len(r["o2"]), len(r["m6"]), fails))
            self._resume_live(was)
        done.on_error = lambda e: (messagebox.showerror("Health check failed", str(e)), self._resume_live(was))
        self.worker.submit(work, done)

    def read_info(self):
        t, items, was = self.t, list(self.items), self._pause_live()

        def work():
            vi = o.read_vehicle_info(t)
            extra = []
            for p in (0x13, 0x1C):
                d = o.pick(t.request(bytes([1, p])), p)
                if d:
                    extra += o.PIDS[p][1](d)
            return vi, extra

        def done(res):
            vi, extra = res
            lines = ["Connection : " + t.description]
            lines += ["%-34s %s" % (n + ":", v) for n, v, _ in extra]
            lines += ["%-34s %s" % (k + ":", v) for k, v in vi.items()]
            if "VIN" not in vi:
                lines.append("VIN:                               not provided by this ECU")
            lines += ["", "Readings this app polls:"]
            lines += ["  %s" % ("PID %02X" % k if kind == "P" else "Toyota 21 %02X" % k) for kind, k in items]
            self.show_info("\n".join(lines))
            self._resume_live(was)
        done.on_error = lambda e: (messagebox.showerror("Read failed", str(e)), self._resume_live(was))
        self.worker.submit(work, done)

    def on_close(self):
        self.live = False
        self.pb_playing = False
        if self.player:
            self.player.stop()
        if self.rec:
            self.rec.close()
        t, self.t = self.t, None
        if t:
            th = threading.Thread(target=lambda: t.close(), daemon=True)
            th.start()
            th.join(1.5)  # don't let a dead cable keep the window open
        self.destroy()


def selftest(out_path):
    """Used by the build pipeline: checks the packaged app can start, find its files and load its driver."""
    import ctypes
    import sys
    lines, ok = [], True

    def check(name, fn):
        nonlocal ok
        try:
            lines.append("OK   %s: %s" % (name, fn()))
        except Exception as e:
            ok = False
            lines.append("FAIL %s: %r" % (name, e))
    check("version", lambda: o.__version__)
    check("bits", lambda: struct.calcsize("P") * 8)
    check("bundled driver", lambda: o.bundled_mvci_dll() or 1 / 0)
    if os.name == "nt":
        check("driver loads", lambda: bool(ctypes.WinDLL(o.bundled_mvci_dll()).PassThruOpen))
        check("winmm", lambda: audio._winmm().waveInGetNumDevs() >= 0)
    check("registry J2534 list", lambda: len(o.list_j2534_devices()))
    check("serial ports", lambda: len(o.find_elm_ports()))
    check("data dir", o.data_dir)

    def gui():
        app = App()
        app.update()
        app.destroy()
        return "window created"
    check("gui", gui)
    with open(out_path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        i = sys.argv.index("--selftest")
        sys.exit(selftest(sys.argv[i + 1] if len(sys.argv) > i + 1 else "selftest.txt"))
    App().mainloop()
