#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Ibrahim
"""
ClickersKey (Linux, X11 only).

Hold right-click ~250 ms -> globe appears around the cursor.
Move toward an action -> its banana comes to the front.
Release over it -> it fires. Release over a blank / the centre -> nothing.
A quick right-click passes through as a normal click.
Mouse wheel after the hold time: turns the labels one action slot per notch
(wheel down = clockwise). Rotation and page reset on every press.
More than 6 actions: stairs switches. Rest the cursor on one briefly to change page.

Run with no arguments: opens the settings window and a tray icon.
Run with --hidden: tray icon only (used at login).
Settings live in ~/.config/clickerskey/config.json
"""
import io
import base64
import bisect
import shutil
import glob
import json
import math
import os
import re
import select
import struct
import shlex
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
import zipfile

# PyQt6 first, PyQt5 where it is not installed. Scoped enum names work in both.
try:
    from PyQt6.QtCore import (QLocale, QTime, Qt, QTimer, QObject, pyqtSignal, pyqtSlot, QPointF, QRectF, QProcess,
                              QBuffer, QIODevice, QPoint)
    from PyQt6.QtGui import (QFontMetrics, QAction, QShortcut, QPalette, QPainter, QColor, QPen, QBrush, QFont, QCursor,
                             QPainterPath, QRadialGradient, QFontMetricsF,
                             QLinearGradient, QIcon, QPixmap, QImage, QImageReader, QRegion, QKeySequence)
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket
    from PyQt6.QtWidgets import (QStyledItemDelegate, QTimeEdit, QApplication, QWidget, QSystemTrayIcon, QMenu, QListWidget, QPushButton, QLabel, QLineEdit, QComboBox, 
                                 QSpinBox, QHBoxLayout, QVBoxLayout, QFormLayout, QGridLayout,
                                 QMessageBox, QGroupBox, QTabWidget, QColorDialog, QSlider, QCheckBox,
                                 QDialog, QRadioButton, QButtonGroup, QFileDialog, QInputDialog,
                                 QScrollArea, QTextBrowser, QToolButton,
                             QStyleFactory)
    PYQT = 6
except ImportError:
    from PyQt5.QtCore import (QLocale, QTime, Qt, QTimer, QObject, pyqtSignal, pyqtSlot, QPointF, QRectF, QProcess,
                              QBuffer, QIODevice, QPoint)
    from PyQt5.QtGui import (QFontMetrics, QPalette, QPainter, QColor, QPen, QBrush, QFont, QCursor,
                             QPainterPath, QRadialGradient, QFontMetricsF,
                             QLinearGradient, QIcon, QPixmap, QImage, QImageReader, QRegion, QKeySequence)
    from PyQt5.QtNetwork import QLocalServer, QLocalSocket
    from PyQt5.QtWidgets import (QStyledItemDelegate, QTimeEdit, QApplication, QWidget, QSystemTrayIcon, QMenu, QListWidget, QPushButton, QLabel, QLineEdit, QComboBox, 
                                 QSpinBox, QHBoxLayout, QVBoxLayout, QFormLayout, QGridLayout,
                                 QMessageBox, QGroupBox, QTabWidget, QColorDialog, QSlider, QCheckBox,
                                 QDialog, QRadioButton, QButtonGroup, QFileDialog, QInputDialog,
                                 QScrollArea, QTextBrowser, QToolButton, QAction, QShortcut,
                             QStyleFactory)
    PYQT = 5


def _gpos(ev):
    return ev.globalPosition().toPoint() if PYQT == 6 else ev.globalPos()


def _pos(ev):
    return ev.position().toPoint() if PYQT == 6 else ev.pos()


from Xlib import X, XK, display as xdisplay
from Xlib.ext import xtest, xinput
from Xlib.protocol import event as xevent

# ---------------------------------------------------------------- settings
HOLD_MS = 250      # hold time before the globe appears
DWELL_MS = 0       # rest on a stairs switch this long before it changes page (0 = instant)
GLOBE_R = 78       # globe radius in pixels
DEAD = 16          # centre dead zone radius in pixels
SIZE_MOUSE = 100   # globe size in percent when the press comes from a mouse
SIZE_TOUCH = 125   # ... and from a touchpad / touchscreen
POINTER_MODE = "auto"   # "auto" (detect), "mouse" or "touchpad"
SIZE = 360         # overlay window size at 100 %
INNER_MOUSE = 0    # inner globe in percent (0 = today's dead zone, 80 = 80 % of the radius)
INNER_TOUCH = 0
DEAD_NOW = DEAD    # dead zone used by the globe that is open right now
LABEL_MIN = 0.8    # below 80 % globe size the spheres keep their 80 % size and distance
STAY_ON = False    # "Stays on screen": a small globe is always shown, spheres appear on hover
STAY_POS = (-1, -1)  # where that globe sits (-1 = default corner)
INNER_MAX = 80
SPHERE_GAP_MIN, SPHERE_GAP_DEFAULT, SPHERE_GAP_MAX = 8, 36, 64   # sphere distance from the globe edge (px)
ACT_BUTTON = 3        # X button that opens the globe: 3 = right, 2 = middle wheel, 8/9... = side buttons
GRABBER = None        # the running Grabber (so our own replayed clicks can step around its grab)
RECORDING_BTN = False  # True while the settings window is recording the globe button
CLIP_HISTORY = []  # copied texts, newest first: Clipboard 1 = newest, Clipboard 2 = the one before ...
CLIP_MAX = 20
CLIP_SELF = False  # True while the app itself puts an older entry on the clipboard to paste it

# 12 slots around the globe; actions sit on every other slot, blanks between.
N = 12
AS = [0, 2, 4, 6, 8, 10]          # action slots, clockwise
RING = len(AS)                    # 6 actions per page at most
USED = [i in AS for i in range(N)]
# Rotates the whole layout (degrees, clockwise) so no slot sits exactly on
# straight up/down/left/right.
ANGLE_OFFSET = 15.0

# Actions come from the config file (see load_config / apply_config below).
# Each action is (label, keysyms list)  or  (label, "cmd:<shell command>").
ACTIONS = []

STAIRS_RANK = 0     # which of the 6 slots holds the stairs (0 = slot 1); set from the config



def _lerp_color(c1, c2, t):
    return QColor(int(c1.red() + (c2.red() - c1.red()) * t),
                  int(c1.green() + (c2.green() - c1.green()) * t),
                  int(c1.blue() + (c2.blue() - c1.blue()) * t))


STAIRS_VISIBLE = 5                   # stairs colours shown before a scroll bar appears
STAIRS_COL = 56                      # width of one stairs colour column
STAIRS_H = 66                        # height of the circles + their labels
APP_VERSION = "0.50.7"
SPH_ASPECT = 1.5                     # sphere picture frame: width : height = 3 : 2
SPH_TEX_W, SPH_TEX_H = 240, 160      # the sphere picture is kept at this small size
TEX_SIZE = 400                       # saved texture is a TEX_SIZE x TEX_SIZE circle crop
_tex_cache = {}
SCHED_MAX = 1440


def sched_dir():
    return os.path.join(CONFIG_DIR, "sched")


def ampm_flag():
    return os.path.join(CONFIG_DIR, "ampm")


def clean_schedule(v):
    """[[start minute, path, own second-of-day or None, start-set flag], ...] in serial order."""
    out = []
    for x in v if isinstance(v, list) else []:
        try:
            m, path = float(x[0]) % 1440, str(x[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if not path:
            continue
        pin = x[2] if len(x) > 2 and isinstance(x[2], int) else None
        e = [out[0][0] if out else m, path]
        flag = bool(len(x) > 3 and x[3])
        if pin is not None or flag:
            e += [pin, flag]
        out.append(e)
    return out


DAY = 86400000
_line_cache = [None, None]


def timeline(start, pins):
    """(base ms, change times after base, picture shown from each of them).
    A pin is order*86400 + second of day. A moved picture leaves its own slot, so the picture
    before stays there; of two equal times the one set last wins."""
    n = len(pins)
    base = int(round(start * 60000))
    events = {i * DAY / n: i for i, p in enumerate(pins) if p is None}
    for p, i in sorted((p, i) for i, p in enumerate(pins) if p is not None):
        t = (p % 86400 * 1000 - base) % DAY
        for k in [k for k in events if 0 < k - t < 1000 and pins[events[k]] is None]:
            del events[k]
        events[t] = i
    off = sorted(events)
    return base, off, [events[t] for t in off]


def line_of(sched):
    if _line_cache[0] is not sched:
        _line_cache[:] = [sched, timeline(sched[0][0], [e[2] if len(e) > 2 else None for e in sched])]
    return _line_cache[1]


def _now_ms():
    t = time.time()
    n = time.localtime(t)
    return (n.tm_hour * 3600 + n.tm_min * 60 + n.tm_sec) * 1000 + int(t % 1 * 1000)


def scheduled_path(sched):
    if not sched:
        return ""
    base, off, who = line_of(sched)
    return sched[who[bisect.bisect_right(off, (_now_ms() - base) % DAY) - 1]][1]


def next_change_ms(sched):
    base, off, _ = line_of(sched)
    t = (_now_ms() - base) % DAY
    i = bisect.bisect_right(off, t)
    nxt = off[i] if i < len(off) else DAY
    return max(20, min(1000, int(nxt - t) + 1))


def regroup(folder, start, extra):
    """Renumbers a folder; own times stay with their picture. extra: old file name -> tail."""
    old = sorted((n for n in os.listdir(folder)
                  if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), key=serial_key)
    return [[start, p] + list(extra.get(n, [])) for n, p in zip(old, renumber(folder))]


def pic_ext(path):
    e = os.path.splitext(path)[1].lower()
    return ".jpg" if e in (".jpg", ".jpeg") else e if e in (".png", ".webp") else ".png"


def serial_key(name):
    stem = os.path.splitext(os.path.basename(name))[0]
    return (0, int(stem), "") if stem.isdecimal() else (1, 0, stem.lower())


def src_map(folder):
    try:
        with open(os.path.join(folder, "src.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def renumber(folder):
    """Renames the pictures to 1, 2, 3...; other names go to the end."""
    old = sorted((n for n in os.listdir(folder)
                  if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))), key=serial_key)
    new = ["%d%s" % (i + 1, pic_ext(n)) for i, n in enumerate(old)]
    if old != new:
        src = src_map(folder)
        for i, n in enumerate(old):
            os.replace(os.path.join(folder, n), os.path.join(folder, "_%d.tmp" % i))
        for i, n in enumerate(new):
            os.replace(os.path.join(folder, "_%d.tmp" % i), os.path.join(folder, n))
        with open(os.path.join(folder, "src.json"), "w", encoding="utf-8") as f:
            json.dump({b: src[a] for a, b in zip(old, new) if a in src}, f)
    return [os.path.join(folder, n) for n in new]


def new_folder():
    d = os.path.join(sched_dir(), uuid.uuid4().hex)
    os.makedirs(d)
    return d


def save_pic(img, path):
    return img.save(path, None, -1 if path.endswith(".png") else 92)


def center_crop(img):
    s = min(img.width(), img.height())
    return img.copy((img.width() - s) // 2, (img.height() - s) // 2, s, s).scaled(
        TEX_SIZE, TEX_SIZE, Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation)


def round_off(pm):
    """JPEG has no transparency: cut the circle while loading."""
    out = QPixmap(pm.size())
    out.fill(QColor(0, 0, 0, 0))
    qp = QPainter(out)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addEllipse(QRectF(out.rect()))
    qp.setClipPath(path)
    qp.drawPixmap(0, 0, pm)
    qp.end()
    return out


def read_picture(path):
    rd = QImageReader(path)
    rd.setAutoTransform(True)
    return rd.read()


def save_sched_image(img):
    path = os.path.join(new_folder(), "1.png")
    return path if img.save(path, "PNG") else ""


def load_texture(path):
    """The saved globe texture as a pixmap (None when there is none). Cached by file time."""
    if not path or not os.path.isfile(path):
        return None
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if key in _tex_cache:
        return _tex_cache[key]
    img = QImage(path)
    pm = QPixmap.fromImage(img) if not img.isNull() else None
    if pm is not None and not img.hasAlphaChannel():
        pm = round_off(pm)
    _tex_cache.clear()
    _tex_cache[key] = pm
    return pm


class Style:
    """Colours chosen in the Customization tab."""
    def __init__(self, cfg=None):
        cfg = cfg or {}
        self.slot_start = QColor(cfg.get("slot_start", "#38bdf8"))
        self.slot_end = QColor(cfg.get("slot_end", "#7c3aed"))
        self.globe = QColor(cfg.get("globe_color", "#3c4250"))
        try:
            self.globe_transp = max(0, min(100, int(cfg.get("globe_transparency", 0))))
        except (TypeError, ValueError):
            self.globe_transp = 0
        def pct(key):
            try:
                return max(0, min(100, int(cfg.get(key, 0))))
            except (TypeError, ValueError):
                return 0
        self.slot_transp = pct("slot_transparency")          # 0 = as before, 100 = invisible
        self.stairs_transp = pct("stairs_transparency")
        self.sphere_transp = pct("sphere_transparency")
        self.font_dark = cfg.get("font_color") == "dark"
        self.schedule = clean_schedule(cfg.get("globe_schedule"))
        self.tex = load_texture(scheduled_path(self.schedule) or cfg.get("globe_texture", ""))
        self.stex = load_texture(cfg.get("sphere_texture", ""))      # picture on the label spheres
        self.sphere_spot = cfg.get("sphere_spotlight", True) is not False   # soft glowing edge
        self.follow_font = cfg.get("follow_system_font") is True
        if self.follow_font:
            refresh_system_font()
        self.sphere = QColor(cfg.get("sphere_color", "#080a12"))
        if not self.sphere.isValid():
            self.sphere = QColor("#080a12")
        try:
            self.sphere_gap = max(SPHERE_GAP_MIN, min(SPHERE_GAP_MAX, int(cfg.get("sphere_gap", SPHERE_GAP_DEFAULT))))
        except (TypeError, ValueError):
            self.sphere_gap = SPHERE_GAP_DEFAULT
        self.stairs_default = QColor(cfg.get("stairs_color", "#f59e0b"))
        if not self.stairs_default.isValid():
            self.stairs_default = QColor("#f59e0b")
        self.stairs = {}
        for k, v in (cfg.get("stairs_colors") or {}).items():
            c = QColor(v)
            if c.isValid():
                self.stairs[k] = c
        for c in (self.slot_start, self.slot_end, self.globe):
            pass

    def stairs_color(self, label):
        return self.stairs.get(label, self.stairs_default)

    def font_qcolor(self):
        return QColor(20, 20, 24) if self.font_dark else QColor(255, 255, 255)

    def globe_center(self):
        return self.globe

    def globe_edge(self):
        g = self.globe
        return QColor(int(g.red() * 0.33), int(g.green() * 0.33), int(g.blue() * 0.33))


STYLE = Style()


def key_angle(i):
    """Screen angle in degrees (clockwise from +x, y down) of slot i."""
    return -90.0 + ANGLE_OFFSET + 360.0 * i / N


def ang_diff(a, b):
    d = (a - b + 180.0) % 360.0 - 180.0
    return abs(d)


def _half_widths():
    out = {}
    for i in AS:
        others = [j for j in AS if j != i]
        gap = min(min((j - i) % N, (i - j) % N) * 360.0 / N for j in others)
        out[i] = gap / 2.0 * 0.85
    return out


HALF = _half_widths()
SLOT_GAP = 360.0 / N * 2   # degrees between neighbouring action slots


# ------------------------------------------------------------------- pages
def is_stairs(item):
    return item is not None and isinstance(item[1], str) and item[1].startswith("page:")


def build_pages(actions, stairs_rank=None):
    """Pages of 5 actions, each with ONE down-stairs on a fixed slot. There is no
    way back: release and start again. The last page has no stairs, so it uses
    all 6 slots. Up to 6 actions: one page, no stairs.
    A stairs label says which page it goes to (down 2 = go to page 2)."""
    if stairs_rank is None:
        stairs_rank = STAIRS_RANK
    stairs_rank = max(0, min(RING - 1, stairs_rank))
    rest = list(actions)
    chunks = []
    while len(rest) > RING:
        chunks.append(rest[:RING - 1])
        rest = rest[RING - 1:]
    chunks.append(rest)
    pages = []
    for p, chunk in enumerate(chunks):
        if p == len(chunks) - 1:                      # last page: all 6 slots hold actions
            pages.append(chunk + [None] * (RING - len(chunk)))
            continue
        others = [r for r in range(RING) if r != stairs_rank]
        ring = [None] * RING
        ring[stairs_rank] = ("\u25bc %d" % (p + 2), "page:+1")
        for r, it in zip(others, chunk):
            ring[r] = it
        pages.append(ring)
    return pages


PAGES = build_pages(ACTIONS)


def ring_item(ring, rank, rot):
    """(item, home rank) sitting at `rank` after `rot` wheel notches. The wheel
    hops actions between the action slots; the stairs slot never moves."""
    st = next((j for j, it in enumerate(ring) if is_stairs(it)), None)
    if st is None:
        src = (rank - rot) % RING
        return ring[src], src
    if rank == st:
        return ring[st], st
    ranks = [r for r in range(RING) if r != st]
    src = ranks[(ranks.index(rank) - rot) % len(ranks)]
    return ring[src], src


def item_at(page, slot, rot):
    """What currently sits in action `slot` on `page` after `rot` wheel notches."""
    return ring_item(PAGES[page], AS.index(slot), rot)[0]


class Model:
    """The only state a press carries: which page, how far the wheel turned."""
    def __init__(self):
        self.page = 0
        self.rot = 0


# ------------------------------------------------------------- X11 window helpers
def _xprop(d, win, name):
    try:
        p = win.get_full_property(d.intern_atom(name), X.AnyPropertyType)
        return p.value if p is not None else None
    except Exception:
        return None


def _xints(d, win, name):
    v = _xprop(d, win, name)
    try:
        return [int(i) for i in v] if v is not None else []
    except Exception:
        return []


def x_clients(d, root):
    """Application windows, top-most first."""
    ids = _xints(d, root, "_NET_CLIENT_LIST_STACKING") or _xints(d, root, "_NET_CLIENT_LIST")
    return [d.create_resource_object("window", i) for i in reversed(ids)]


def x_class(w):
    try:
        c = w.get_wm_class()
    except Exception:
        c = None
    return c[1] if c else ""


def x_title(d, w):
    v = _xprop(d, w, "_NET_WM_NAME")
    if v:
        try:
            return bytes(v).decode("utf-8", "replace")
        except Exception:
            pass
    try:
        return w.get_wm_name() or ""
    except Exception:
        return ""


def x_pid(d, w):
    v = _xints(d, w, "_NET_WM_PID")
    return v[0] if v else 0


def x_hidden(d, w):
    return d.intern_atom("_NET_WM_STATE_HIDDEN") in _xints(d, w, "_NET_WM_STATE")


def x_rect(d, root, w):
    """Window rectangle in screen coordinates, title bar and borders included."""
    try:
        t = root.translate_coords(w.id, 0, 0)
        g = w.get_geometry()
        ext = (_xints(d, w, "_NET_FRAME_EXTENTS") + [0, 0, 0, 0])[:4]   # left right top bottom
        return (t.x - ext[0], t.y - ext[2], g.width + ext[0] + ext[1], g.height + ext[2] + ext[3])
    except Exception:
        return None


def x_window_at(d, root, x, y):
    for w in x_clients(d, root):
        if x_hidden(d, w):
            continue
        r = x_rect(d, root, w)
        if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]:
            return w
    return None


def x_active(d, root):
    v = _xints(d, root, "_NET_ACTIVE_WINDOW")
    return v[0] if v else 0


def x_activate(d, root, w):
    try:
        ev = xevent.ClientMessage(window=w, client_type=d.intern_atom("_NET_ACTIVE_WINDOW"),
                                  data=(32, [1, X.CurrentTime, 0, 0, 0]))
        root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        d.sync()
    except Exception:
        pass


def cmdline_of(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            parts = [x.decode("utf-8", "replace") for x in f.read().split(b"\0") if x]
        return " ".join(shlex.quote(x) for x in parts)
    except Exception:
        return ""


PIN_CLICK_DELAY_MS = 1200     # "AutoScroll Middle" fired from the on-screen globe waits this long


def is_here_click(action):
    """True for a click that goes right where the pointer is (the built-in AutoScroll Middle)."""
    return isinstance(action, str) and action.startswith("click:") and '"here": true' in action


def describe_click(spec):
    btn = {1: "Left", 2: "Middle"}.get(spec.get("button"), "Left")
    if spec.get("here"):
        return "%s-click where the pointer is" % btn.lower()
    ctl = spec.get("ctl")
    if ctl:
        return "press the %s \"%s\" in %s" % (ctl.get("role") or "control",
                                              ctl.get("name") or "(no name)",
                                              ctl.get("app") or spec.get("cls") or "the program")
    return "%s%s click in %s" % ("Double " if spec.get("double") else "", btn if not spec.get("double") else btn.lower(),
                                 spec.get("cls") or "the desktop")


# ------------------------------------------------------------- AT-SPI (accessibility) helpers
# AT-SPI lets us ask a program "which control is under this point?" and later find that
# control again by its role and name, wherever it has moved to.
_ATSPI = None
_ATSPI_LOCK = threading.Lock()
_CLICK_ACTIONS = ("click", "press", "activate", "invoke", "toggle", "jump", "open", "select")


def atspi():
    global _ATSPI
    with _ATSPI_LOCK:
        if _ATSPI is None:
            try:
                import gi
                gi.require_version("Atspi", "2.0")
                from gi.repository import Atspi
                Atspi.init()
                _ATSPI = Atspi
            except Exception:
                _ATSPI = False
    return _ATSPI or None


def atspi_enable():
    """Asks toolkits (GTK, Qt) to switch their accessibility bridge on. Not persistent."""
    try:
        subprocess.run(["gdbus", "call", "--session", "--dest", "org.a11y.Bus",
                        "--object-path", "/org/a11y/bus", "--method",
                        "org.freedesktop.DBus.Properties.Set", "org.a11y.Status",
                        "IsEnabled", "<true>"], timeout=1.5,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _a_rect(A, acc):
    try:
        comp = acc.get_component_iface()
        if comp is None:
            return None
        r = comp.get_extents(A.CoordType.SCREEN)
        return (r.x, r.y, r.width, r.height)
    except Exception:
        return None


def _a_showing(A, acc):
    try:
        return acc.get_state_set().contains(A.StateType.SHOWING)
    except Exception:
        return False


def _a_name(acc):
    try:
        return acc.get_name() or ""
    except Exception:
        return ""


def _a_role(acc):
    try:
        return acc.get_role_name() or ""
    except Exception:
        return ""


def _a_children(acc):
    try:
        n = acc.get_child_count()
    except Exception:
        return
    for i in range(min(n, 400)):
        try:
            c = acc.get_child_at_index(i)
        except Exception:
            c = None
        if c is not None:
            yield i, c


def _a_click_action(acc):
    """Index of a click-like action of this control, or None."""
    try:
        act = acc.get_action_iface()
        if act is None:
            return None
        names = [(act.get_action_name(i) or "").lower() for i in range(act.get_n_actions())]
    except Exception:
        return None
    for want in _CLICK_ACTIONS:
        if want in names:
            return names.index(want)
    return None


def atspi_at(x, y, win_title=""):
    """The control under screen point (x, y) as a spec dict, or None when the program
    does not expose it."""
    A = atspi()
    if A is None:
        return None
    try:
        desk = A.get_desktop(0)
    except Exception:
        return None
    cands = []
    for _, app in _a_children(desk):
        for j, win in _a_children(app):
            r = _a_rect(A, win)
            if r and r[2] > 0 and r[3] > 0 and r[0] <= x < r[0] + r[2] and \
                    r[1] <= y < r[1] + r[3] and _a_showing(A, win):
                cands.append((app, win, r))
    if not cands:
        return None
    pick = [c for c in cands if win_title and _a_name(c[1]) == win_title]
    app, win, _ = pick[0] if pick else min(cands, key=lambda c: c[2][2] * c[2][3])
    node = win
    for _ in range(60):                              # go down to the deepest control there
        try:
            comp = node.get_component_iface()
            child = comp.get_accessible_at_point(x, y, A.CoordType.SCREEN) if comp else None
        except Exception:
            child = None
        if child is None or child == node:
            break
        node = child
    # a label inside a button is not the thing to press: climb to the one that can be clicked
    target = node
    probe = node
    for _ in range(8):
        if probe == win:
            break
        if _a_click_action(probe) is not None:
            target = probe
            break
        try:
            probe = probe.get_parent()
        except Exception:
            break
        if probe is None:
            break
    if target == win:
        return None
    chain, path = [], []
    cur = target
    for _ in range(40):
        try:
            par = cur.get_parent()
            path.insert(0, cur.get_index_in_parent())
        except Exception:
            break
        if par is None or par == win:
            break
        chain.insert(0, [_a_role(par), _a_name(par)])
        cur = par
    return {"app": _a_name(app), "win": _a_name(win), "role": _a_role(target),
            "name": _a_name(target), "chain": chain[-8:], "path": path}


def atspi_find(ctl, budget=1.5):
    """Finds a recorded control again. Returns (node, status): status 'ok', 'noapp'
    (the program is not visible to AT-SPI at all) or 'nocontrol'."""
    A = atspi()
    if A is None:
        return None, "noapp"
    try:
        desk = A.get_desktop(0)
    except Exception:
        return None, "noapp"
    wins = []
    for _, app in _a_children(desk):
        if _a_name(app) != ctl.get("app"):
            continue
        for _, win in _a_children(app):
            if _a_showing(A, win):
                wins.append(win)
    if not wins:
        return None, "noapp"
    wins.sort(key=lambda w: 0 if _a_name(w) == ctl.get("win") else 1)
    want_chain = [tuple(c) for c in ctl.get("chain", [])]
    want_path = list(ctl.get("path", []))
    t_end = time.monotonic() + budget
    best, best_score, seen = None, -1, 0
    for win in wins[:6]:
        stack = [(win, [], [])]
        while stack and seen < 8000 and time.monotonic() < t_end:
            node, chain, path = stack.pop()
            seen += 1
            if node is not win:
                if _a_role(node) == ctl.get("role") and _a_name(node) == ctl.get("name") and \
                        (ctl.get("name") or path == want_path) and _a_showing(A, node):
                    sc = 0
                    for a, b in zip(reversed(chain), reversed(want_chain)):
                        if tuple(a) == b:
                            sc += 1
                        else:
                            break
                    if path == want_path:
                        sc += 100
                    if sc > best_score:
                        best, best_score = node, sc
            for i, c in _a_children(node):
                if _a_showing(A, c):
                    stack.append((c, chain + [(_a_role(node), _a_name(node))], path + [i]))
        if best is not None and _a_name(win) == ctl.get("win"):
            break
    return (best, "ok") if best is not None else (None, "nocontrol")


# ------------------------------------------------------------- key sending
KEY_HOLD_SECONDS = 0.09          # how long a fired key combination stays pressed


class Sender:
    def __init__(self):
        self.d = xdisplay.Display()
        self.keylock = threading.Lock()

    def find_window(self, cls, title):
        d = self.d
        root = d.screen().root
        cands = [w for w in x_clients(d, root) if x_class(w) == cls and not x_hidden(d, w)]
        if not cands:
            return None
        act = x_active(d, root)
        for w in cands:
            if w.id == act:
                return w
        for w in cands:
            if title and x_title(d, w) == title:
                return w
        return cands[0]

    def pointer_click(self, x, y, btn, double):
        d = self.d
        root = d.screen().root
        q = root.query_pointer()
        old = (q.root_x, q.root_y)
        xtest.fake_input(d, X.MotionNotify, 0, X.CurrentTime, X.NONE, int(x), int(y))
        d.sync()
        time.sleep(0.03)
        own = GRABBER if (btn == ACT_BUTTON and GRABBER is not None) else None
        if own:
            own.pause()                    # this button is the globe trigger: let the click through
        try:
            for _ in range(2 if double else 1):
                xtest.fake_input(d, X.ButtonPress, btn)
                xtest.fake_input(d, X.ButtonRelease, btn)
                d.sync()
                time.sleep(0.05)
        finally:
            if own:
                own.resume()
        xtest.fake_input(d, X.MotionNotify, 0, X.CurrentTime, X.NONE, old[0], old[1])
        d.sync()

    def raise_app(self, spec):
        w = self.find_window(spec.get("cls", ""), spec.get("title", "")) if spec.get("cls") else None
        if w is not None:
            x_activate(self.d, self.d.screen().root, w)
            time.sleep(0.12)
        return w

    def click(self, spec):
        """Replays a recorded click. A recorded control (AT-SPI) is found again by name and
        role, wherever it is now. Otherwise the click goes to the same place relative to the
        window's nearest corner."""
        d = self.d
        root = d.screen().root
        btn = 2 if spec.get("button") == 2 else 1
        if spec.get("here"):                    # right where the pointer is now
            q = root.query_pointer()
            self.pointer_click(q.root_x, q.root_y, btn, False)
            return
        ctl = spec.get("ctl")
        if ctl:
            atspi_enable()
            node, status = atspi_find(ctl)
            if node is not None:
                if btn == 1 and not spec.get("double"):
                    i = _a_click_action(node)
                    if i is not None:
                        try:
                            node.get_action_iface().do_action(i)
                            return
                        except Exception:
                            pass
                r = _a_rect(atspi(), node)
                if r and r[2] > 0 and r[3] > 0:
                    self.raise_app(spec)
                    self.pointer_click(r[0] + r[2] // 2, r[1] + r[3] // 2, btn, spec.get("double"))
                return
            if status == "nocontrol":
                return                      # the program is open but the control is not there
            # status "noapp": accessibility does not see the program; use the position below
        if spec.get("cls"):
            w = self.raise_app(spec)
            if w is None:
                return                      # that app is not open: nothing to click
            r = x_rect(d, root, w)
            if r is None:
                return
            x = r[0] + spec["dx"] if spec.get("ax", "L") == "L" else r[0] + r[2] + spec["dx"]
            y = r[1] + spec["dy"] if spec.get("ay", "T") == "T" else r[1] + r[3] + spec["dy"]
        else:
            x, y = spec["abs"]
        self.pointer_click(x, y, btn, spec.get("double"))

    def fire(self, action):
        if isinstance(action, str):
            if action.startswith("clip:"):
                paste_clip(self, clip_number(action))    # paste Clipboard n
            elif action.startswith("cmd:"):
                subprocess.Popen(action[4:], shell=True)
            elif action.startswith("click:"):
                try:
                    self.click(json.loads(action[6:]))
                except Exception:
                    pass
            return
        codes = []
        for name in action:
            ks = XK.string_to_keysym(name) or XK.string_to_keysym(_SHIFTED.get(name, ""))
            c = self.d.keysym_to_keycode(ks) if ks else 0
            if c:                                   # never send keycode 0 (an unknown key name)
                codes.append(c)
        if not codes:
            return
        # Press everything, HOLD it for a moment, then release. A real finger holds a key for
        # ~80 ms; apps that track modifiers on their own thread (AutoKey, for one) see the
        # modifiers as already released if press and release arrive in the same instant.
        with self.keylock:
            for c in codes:
                xtest.fake_input(self.d, X.KeyPress, c)
            self.d.sync()

        def release():
            with self.keylock:
                for c in reversed(codes):
                    xtest.fake_input(self.d, X.KeyRelease, c)
                self.d.sync()
        t = threading.Timer(KEY_HOLD_SECONDS, release)
        t.daemon = True
        t.start()


# --------------------------------------------- which device pressed the button
_TOUCH_WORDS = ("touchpad", "trackpad", "touchscreen", "touch screen", "synaptics",
                "glidepoint", "cirque")
_TOUCH_PROPS = ("libinput tapping enabled", "synaptics off", "synaptics tap action")


def classify_device(name, props):
    """'touchpad' for touchpads / touchscreens, otherwise 'mouse'."""
    n = (name or "").lower()
    if any(w in n for w in _TOUCH_WORDS):
        return "touchpad"
    if any(p in props for p in _TOUCH_PROPS):
        return "touchpad"
    return "mouse"


def scale_for(kind):
    """Globe scale (1.0 = 100 %) for a detected device kind and the chosen mode."""
    if POINTER_MODE == "mouse":
        pct = SIZE_MOUSE
    elif POINTER_MODE == "touchpad":
        pct = SIZE_TOUCH
    else:
        pct = SIZE_TOUCH if kind == "touchpad" else SIZE_MOUSE
    return max(0.3, min(3.0, pct / 100.0))


def inner_for(kind):
    """Inner globe percent (0..80) for a detected device kind and the chosen mode."""
    if POINTER_MODE == "mouse":
        v = INNER_MOUSE
    elif POINTER_MODE == "touchpad":
        v = INNER_TOUCH
    else:
        v = INNER_TOUCH if kind == "touchpad" else INNER_MOUSE
    return max(0, min(INNER_MAX, v))


def dead_for(inner):
    """Dead-zone radius (unscaled px). 0 -> today's DEAD, 80 -> 80 % of the globe radius."""
    t = max(0, min(INNER_MAX, inner)) / float(INNER_MAX)
    return DEAD + t * (0.8 * GLOBE_R - DEAD)


def cut_for(inner):
    """Radius where the banana bottoms are cut: the invisible inner globe.
    0 -> the bananas' own smallest start (6 px), 80 -> exactly the dead zone."""
    t = max(0, min(INNER_MAX, inner)) / float(INNER_MAX)
    return 6 + t * (dead_for(INNER_MAX) - 6)


# --------------------------------------------- global right-button watching
class Grabber(QObject):
    """Watches the right button on its own X connection. Stopping it closes the
    connection, which hands right-click back to the system completely."""
    pressed = pyqtSignal(int, int)
    tap = pyqtSignal()
    released = pyqtSignal(int, int)
    wheel = pyqtSignal(int)
    left = pyqtSignal()            # left click while the globe is held (stairs: next page)
    device = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.rpipe, self.wpipe = os.pipe()
        self.button = ACT_BUTTON
        self.cr, self.cw = os.pipe()                 # pause / resume requests
        self.paused = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def pause(self):
        """Hands the button back to the system for a moment (a click we replay ourselves)."""
        self.paused.clear()
        try:
            os.write(self.cw, b"p")
        except OSError:
            return
        self.paused.wait(0.5)

    def resume(self):
        try:
            os.write(self.cw, b"r")
        except OSError:
            pass

    def stop(self):
        try:
            os.write(self.wpipe, b"x")
        except OSError:
            pass
        self.thread.join(1.5)
        for fd in (self.rpipe, self.wpipe, self.cr, self.cw):
            try:
                os.close(fd)
            except OSError:
                pass

    def run(self):
        d = xdisplay.Display()
        root = d.screen().root
        mask = X.ButtonPressMask | X.ButtonReleaseMask

        def grab():
            if not self.button:                      # null: no mouse key, nothing to grab
                return
            root.grab_button(self.button, X.AnyModifier, True, mask,
                             X.GrabModeAsync, X.GrabModeAsync, X.NONE, X.NONE)
            d.sync()

        def ungrab():
            if not self.button:
                return
            root.ungrab_button(self.button, X.AnyModifier)
            d.sync()

        # XInput2 raw events tell us WHICH device sent the press (mouse / touchpad).
        # Raw events are not affected by the grab below. If anything fails here,
        # the app simply treats every press as coming from a mouse.
        xi_opcode = None
        dev_kind = {}

        def build_map():
            m = {}
            try:
                for dev in xinput.query_device(root, xinput.AllDevices).devices:
                    if dev.use in (xinput.SlavePointer, xinput.FloatingSlave):
                        try:
                            props = {d.get_atom_name(a).lower() for a in
                                     xinput.list_device_properties(root, dev.deviceid).atoms}
                        except Exception:
                            props = set()
                        # our own replayed clicks come from the XTEST device: ignore those
                        m[dev.deviceid] = (None if "xtest" in (dev.name or "").lower()
                                           else classify_device(dev.name, props))
            except Exception:
                pass
            return m

        try:
            xinput.query_version(d)
            xi_opcode = d.query_extension("XInputExtension").major_opcode
            xinput.select_events(root, [(xinput.AllMasterDevices,
                                         xinput.RawButtonPressMask)])
            d.sync()
            dev_kind = build_map()
        except Exception:
            xi_opcode = None

        def reinject(n=1):
            """Gives normal right-clicks back to the system."""
            ungrab()
            for _ in range(n):
                xtest.fake_input(d, X.ButtonPress, self.button)
                xtest.fake_input(d, X.ButtonRelease, self.button)
                d.sync()
                time.sleep(0.05)
            grab()

        grab()
        t0 = 0.0
        wheeled = False
        while True:
            ready, _, _ = select.select([d.fileno(), self.rpipe, self.cr], [], [])
            if self.rpipe in ready:
                break
            if self.cr in ready:
                try:
                    cmd = os.read(self.cr, 1)
                except OSError:
                    cmd = b""
                if cmd == b"p":
                    ungrab()
                    self.paused.set()
                elif cmd == b"r":
                    grab()
            while d.pending_events():
                e = d.next_event()
                try:
                    if xi_opcode is not None and e.type == 35:
                        try:
                            if e.extension == xi_opcode and e.evtype == xinput.RawButtonPress:
                                raw = bytes(e.data)
                                _, _, detail, src = struct.unpack_from("<HIIH", raw, 0)
                                if detail == self.button:
                                    if src not in dev_kind:
                                        dev_kind = build_map()
                                    kind = dev_kind.get(src, "mouse")
                                if kind is not None:
                                    self.device.emit(kind)
                        except Exception:
                            pass
                        continue
                    if e.type == X.ButtonPress and e.detail == self.button:
                        t0 = time.monotonic()
                        wheeled = False
                        self.pressed.emit(e.root_x, e.root_y)
                    elif e.type == X.ButtonPress and e.detail in (4, 5):
                        # wheel notch while the button is held (down = clockwise).
                        # Before the hold time is over it is an accidental scroll:
                        # swallow it, so the globe waits and a quick release stays a tap.
                        if time.monotonic() - t0 >= HOLD_MS / 1000.0:
                            wheeled = True
                            self.wheel.emit(-1 if e.detail == 4 else 1)
                    elif e.type == X.ButtonPress and e.detail == 1:
                        # left click while the button is held: the grab already keeps it from the
                        # program below; after the hold time it means "stairs: next page"
                        if time.monotonic() - t0 >= HOLD_MS / 1000.0:
                            self.left.emit()
                    elif e.type == X.ButtonRelease and e.detail == self.button:
                        if not wheeled and time.monotonic() - t0 < HOLD_MS / 1000.0:
                            # quick tap: give the normal click back to the system
                            self.tap.emit()
                            reinject(1)
                        else:
                            self.released.emit(e.root_x, e.root_y)
                except Exception:
                    # never let one odd event kill the watcher; make sure the grab is back
                    try:
                        grab()
                    except Exception:
                        pass
        try:
            d.close()          # releases the grab
        except Exception:
            pass


# ------------------------------------------- turn on/off: hotkey + middle-button hold
_MOD_MASKS = {"Control_L": X.ControlMask, "Control_R": X.ControlMask,
              "Alt_L": X.Mod1Mask, "Alt_R": X.Mod1Mask,
              "Shift_L": X.ShiftMask, "Shift_R": X.ShiftMask,
              "Super_L": X.Mod4Mask, "Super_R": X.Mod4Mask}


def parse_hotkey(text, d):
    """'Control_L+F9' -> (modifier mask, keycode), or None if empty / unknown."""
    mask, key = 0, None
    for tok in [t.strip() for t in (text or "").split("+") if t.strip()]:
        if tok in _MOD_MASKS:
            mask |= _MOD_MASKS[tok]
        else:
            key = tok
    if key is None:
        return None
    ks = XK.string_to_keysym(key)
    code = d.keysym_to_keycode(ks) if ks else 0
    return (mask, code) if code else None


class ChordDetector:
    """Left and right button pressed together (within WINDOW seconds, either order)."""
    WINDOW = 0.15
    COOLDOWN = 0.6

    def __init__(self):
        self.last = {}
        self.fired = -9.0

    def press(self, detail, now):
        if detail not in (1, 3):
            return False
        self.last[detail] = now
        other = 4 - detail
        if now - self.last.get(other, -9.0) <= self.WINDOW and now - self.fired > self.COOLDOWN:
            self.fired = now
            return True
        return False


class Watcher(QObject):
    """Runs all the time, even while ClickersKey is turned off. Asks the app to
    toggle when the hotkey is pressed or the middle button is held."""
    toggle = pyqtSignal()
    chord_hit = pyqtSignal()        # left + right together; the app checks the setting again
    problem = pyqtSignal(str)

    def __init__(self, hotkey, middle_ms, chord=False, tbtn=0):
        super().__init__()
        self.hotkey = hotkey
        self.tbtn = tbtn if tbtn >= 8 else 0     # extra mouse button that toggles (0 = none)
        self.chord = chord                  # left + right pressed together toggles at once
        self.dead = False                   # set by stop(): a stopped watcher never signals again
        self.middle_ms = middle_ms          # 0 = middle-hold switched off
        self.rpipe, self.wpipe = os.pipe()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.dead = True
        self.chord = False
        try:
            os.write(self.wpipe, b"x")
        except OSError:
            pass
        self.thread.join(1.5)
        for fd in (self.rpipe, self.wpipe):
            try:
                os.close(fd)
            except OSError:
                pass

    def run(self):
        d = xdisplay.Display()
        root = d.screen().root

        # middle button held: XInput2 raw events (watch only, nothing is blocked)
        xi_opcode = None
        if True:        # always listen: the left+right tick can be switched on later without a restart
            try:
                xinput.query_version(d)
                xi_opcode = d.query_extension("XInputExtension").major_opcode
                xinput.select_events(root, [(xinput.AllMasterDevices,
                                             xinput.RawButtonPressMask |
                                             xinput.RawButtonReleaseMask)])
                d.sync()
            except Exception:
                xi_opcode = None

        # hotkey: a passive key grab (works with NumLock / CapsLock on or off)
        hot_code = None
        parsed = parse_hotkey(self.hotkey, d)
        if parsed:
            mask, hot_code = parsed
            failed = []
            for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
                root.grab_key(hot_code, mask | extra, True, X.GrabModeAsync,
                              X.GrabModeAsync, onerror=lambda e, r: failed.append(e))
            d.sync()
            if failed:
                hot_code = None
                self.problem.emit("The key %s is already used by another program." %
                                  pretty_keys(self.hotkey))
        elif (self.hotkey or "").strip():
            self.problem.emit("The turn on/off key is not valid.")

        # extra mouse button (side / gaming mouse button): a passive grab, so the button
        # does only this and the program under the pointer never sees it
        tb_ok = False
        if self.tbtn:
            failed = []
            root.grab_button(self.tbtn, X.AnyModifier, True,
                             X.ButtonPressMask | X.ButtonReleaseMask,
                             X.GrabModeAsync, X.GrabModeAsync, X.NONE, X.NONE,
                             onerror=lambda e, r: failed.append(e))
            d.sync()
            if failed:
                self.problem.emit("The mouse button %s is already used by another program." %
                                  btn_name(self.tbtn))
            else:
                tb_ok = True

        pressed_at = None
        start = (0, 0)
        fired = False
        last_hot = 0.0
        last_tb = 0.0
        chord = ChordDetector()
        prev_mask = 0
        POLL = 0.025
        while True:
            timeout = None
            if pressed_at is not None and not fired:
                timeout = max(0.0, pressed_at + self.middle_ms / 1000.0 - time.monotonic())
            if self.chord:                      # second way to see the buttons (see below)
                timeout = POLL if timeout is None else min(timeout, POLL)
            ready, _, _ = select.select([d.fileno(), self.rpipe], [], [], timeout)
            if self.rpipe in ready:
                break
            if self.chord and not self.dead:
                # Raw events are not delivered on every desktop (a program or the desktop itself
                # may hold the mouse), so the real button state is also read directly. Both ways
                # feed the same detector; its cooldown makes sure one click toggles only once.
                try:
                    m = root.query_pointer().mask
                    for btn, bit in ((1, X.Button1Mask), (3, X.Button3Mask)):
                        if m & bit and not prev_mask & bit:
                            if chord.press(btn, time.monotonic()):
                                self.chord_hit.emit()
                    prev_mask = m
                except Exception:
                    pass
            else:
                prev_mask = 0
            if pressed_at is not None and not fired and \
                    time.monotonic() - pressed_at >= self.middle_ms / 1000.0:
                fired = True
                try:
                    q = root.query_pointer()
                    if abs(q.root_x - start[0]) <= 20 and abs(q.root_y - start[1]) <= 20:
                        self.toggle.emit()
                except Exception:
                    pass
            while d.pending_events():
                e = d.next_event()
                try:
                    if xi_opcode is not None and e.type == 35:
                        if e.extension == xi_opcode and e.evtype in (xinput.RawButtonPress,
                                                                     xinput.RawButtonRelease):
                            _, _, detail, _ = struct.unpack_from("<HIIH", bytes(e.data), 0)
                            if detail == 2 and self.middle_ms > 0:
                                if e.evtype == xinput.RawButtonPress:
                                    pressed_at = time.monotonic()
                                    fired = False
                                    q = root.query_pointer()
                                    start = (q.root_x, q.root_y)
                                else:
                                    pressed_at = None
                            elif detail in (1, 3) and self.chord and not self.dead and \
                                    e.evtype == xinput.RawButtonPress:
                                if chord.press(detail, time.monotonic()):
                                    self.chord_hit.emit()
                    elif e.type == X.ButtonPress and tb_ok and e.detail == self.tbtn:
                        now = time.monotonic()
                        if now - last_tb > 0.3:
                            last_tb = now
                            self.toggle.emit()
                    elif e.type == X.KeyPress and hot_code is not None and e.detail == hot_code:
                        now = time.monotonic()
                        if now - last_hot > 0.4:           # ignore key auto-repeat
                            last_hot = now
                            self.toggle.emit()
                except Exception:
                    pass
        try:
            d.close()
        except Exception:
            pass


# ------------------------------------------------------- selection logic
# Pure logic. No drawing, no animation. Firing depends ONLY on this and on the
# exact pointer position of the release event, never on any theme.
class State:
    __slots__ = ("angle", "dist", "strength", "selected")


class Selector:
    @staticmethod
    def pick(dx, dy):
        st = State()
        st.dist = math.hypot(dx, dy)
        st.angle = math.degrees(math.atan2(dy, dx))
        st.selected = None
        st.strength = 0.0
        if st.dist > DEAD_NOW:
            raw = min(range(N), key=lambda i: ang_diff(st.angle, key_angle(i)))
            if USED[raw]:
                st.selected = raw
                span = min(40.0, max(8.0, GLOBE_R - 3 - DEAD_NOW))
                st.strength = min(1.0, (st.dist - DEAD_NOW) / span)
        return st


# ------------------------------------------------------------------ themes
# A theme only decorates. It receives a read-only State and draws inside the
# same footprint. To add a theme: subclass Theme, implement update() and paint().
class Theme:
    name = "base"

    def reset(self):
        pass

    def update(self, st):
        pass

    def paint(self, qp, c, ring, rot, style):
        pass


class ClassicTheme(Theme):
    name = "classic"

    def __init__(self):
        self.f = [0.25] * N   # how "front-facing" each banana is (0..1)
        self.selected = None
        self.cut = 0.0        # inner globe radius: banana bottoms are cut here

    def reset(self):
        self.f = [0.25] * N
        self.selected = None

    def update(self, st):
        self.selected = st.selected
        for i in range(N):
            if st.selected is None:
                target = 0.25
            else:
                if i == st.selected:
                    t = 1.0
                else:
                    t = 0.05 + 0.25 * max(0.0, math.cos(math.radians(ang_diff(st.angle, key_angle(i)))))
                target = 0.25 + (t - 0.25) * st.strength
            self.f[i] += (target - self.f[i]) * 0.25

    def paint(self, qp, c, ring, rot, style):
        qp.save()
        qp.setOpacity(qp.opacity() * (1.0 - style.globe_transp / 100.0))   # Globe Transparency
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        g = QRadialGradient(c, GLOBE_R)
        g.setColorAt(0.0, style.globe_center())
        g.setColorAt(1.0, style.globe_edge())
        qp.setBrush(QBrush(g))
        qp.setPen(QPen(QColor(255, 255, 255, 60), 1.5))
        qp.drawEllipse(c, GLOBE_R, GLOBE_R)
        if style.tex is not None:                      # Globe texture: the cropped picture
            clip = QPainterPath()
            clip.addEllipse(c, GLOBE_R, GLOBE_R)
            qp.save()
            qp.setClipPath(clip)
            qp.drawPixmap(QRectF(c.x() - GLOBE_R, c.y() - GLOBE_R, 2 * GLOBE_R, 2 * GLOBE_R),
                          style.tex, QRectF(style.tex.rect()))
            v = QRadialGradient(c, GLOBE_R)            # faint edge shade so it still reads as a ball
            v.setColorAt(0.0, QColor(0, 0, 0, 0))
            v.setColorAt(0.65, QColor(0, 0, 0, 0))
            v.setColorAt(1.0, QColor(0, 0, 0, 90))
            qp.setPen(Qt.PenStyle.NoPen)
            qp.setBrush(QBrush(v))
            qp.drawEllipse(c, GLOBE_R, GLOBE_R)
            qp.restore()
        qp.restore()

        # slot colours: a gradient start -> end spread over the non-stairs slots
        plain = [j for j in range(RING) if not is_stairs(ring[j])]

        order = sorted(range(N), key=lambda i: self.f[i])
        for i in order:
            if not USED[i]:
                continue
            item, j = ring_item(ring, AS.index(i), rot)   # which entry sits here now
            if item is None:
                continue                                  # an empty slot is not shown at all
            f = self.f[i]
            half = HALF[i] * (0.35 + 0.65 * f)
            r_out = GLOBE_R - 3
            r_in = max(6 + (1.0 - f) * GLOBE_R * 0.45, self.cut)
            r_in = min(r_in, r_out - 4)
            a = key_angle(i)
            start = -(a + half)
            sweep = 2 * half
            outer = QRectF(c.x() - r_out, c.y() - r_out, 2 * r_out, 2 * r_out)
            inner = QRectF(c.x() - r_in, c.y() - r_in, 2 * r_in, 2 * r_in)
            path = QPainterPath()
            path.arcMoveTo(outer, start)
            path.arcTo(outer, start, sweep)
            path.arcTo(inner, start + sweep, -sweep)
            path.closeSubpath()
            if is_stairs(item):
                col = QColor(style.stairs_color(item[0]))
            else:
                t = plain.index(j) / (len(plain) - 1) if len(plain) > 1 else 0.0
                col = _lerp_color(style.slot_start, style.slot_end, t)
            k = 1.0 - (style.stairs_transp if is_stairs(item) else style.slot_transp) / 100.0
            col.setAlpha(int((110 + 145 * f) * k))
            sel = (i == self.selected)
            qp.setBrush(QBrush(col))
            qp.setPen(QPen(QColor(255, 255, 255, int((200 if sel else 70) * k)), 2 if sel else 1))
            qp.drawPath(path)


# Look themes offered in the Customization tab (built-in ones first, then the user themes).
THEME_LIST = [("default", "Default"), ("green_ball", "Green Ball"), ("black_white", "Black & white"),
              ("aqua_hue", "Days"), ("jade_zet", "Jade Zet"), ("pingpong", "Pingpong")]
USER_THEME_LIST = [("black_lence", "Black lence"),
                   ("blue_badge", "Blue badge"),
                   ("cyanslight", "Cyanslight"),
                   ("picopi", "Picopi"),
                   ("purple_ink", "Purple ink"),
                   ("purple_jet", "Purple jet"),
                   ("red_coat", "Red coat"),
                   ("transparencis", "Transparencis"),
                   ("twisted_pie", "Twisted Pie"),
                   ("yo_yo_yellow", "Yo Yo Yellow")]
THEMES = {"classic": ClassicTheme}
THEME = "classic"


# ------------------------------------------------------------------ labels
LABEL_R = GLOBE_R + 36
_label_cache = {}


def _wrap(label):
    """Long labels go on two lines (split at the space nearest the middle)."""
    if "\n" in label:
        return label.split("\n")
    if len(label) > 7 and " " in label:
        words = label.split(" ")
        k = min(range(1, len(words)),
                key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))))
        return [" ".join(words[:k]), " ".join(words[k:])]
    return [label]


def _make_font(size):
    f = QFont("Sans")
    f.setBold(True)
    f.setPointSizeF(size)
    return f


def label_point_size():
    """Text shrinks only if a label would not fit the space between slots."""
    if "ps" in _label_cache:
        return _label_cache["ps"]
    base = 9.0
    fm = QFontMetricsF(_make_font(base))
    w = max([max(fm.horizontalAdvance(l) for l in _wrap(a[0])) for a in ACTIONS] + [1.0])
    arc = LABEL_R * math.radians(SLOT_GAP)
    best = max(6.0, min(base, base * (arc - 16.0) / max(w, 1.0)))
    _label_cache["ps"] = best
    return best


def label_angle(p, ranks=None):
    """Screen angle of a label at (fractional) position p along the ring slots
    `ranks` (all six, or the five that are not the stairs slot)."""
    ranks = ranks or list(range(RING))
    n = len(ranks)
    base = math.floor(p)
    frac = p - base
    a0 = key_angle(AS[ranks[base % n]])
    a1 = key_angle(AS[ranks[(base + 1) % n]])
    return a0 + ((a1 - a0) % 360.0) * frac


def btn_name(n):
    return {0: "null", 2: "Middle Wheel Button (mouse) or Hold Left+Right key (touchpad)", 3: "Right click & hold",
            8: "Side button 1 (back)", 9: "Side button 2 (forward)"}.get(
        n, "Button %d" % n)


def view_size(style=None):
    """Logical overlay size: grows when the spheres are moved far from the globe."""
    style = style or STYLE
    pad = follow_pad() + FOLLOW_GROW if style.follow_font else 62
    return int(max(SIZE, 2 * (GLOBE_R + style.sphere_gap + pad)))


def clip_push(text):
    """A new text was copied: it becomes Clipboard 1 and the older ones move one place down."""
    if not text or not text.strip():
        return
    if text in CLIP_HISTORY:
        CLIP_HISTORY.remove(text)                 # no entry appears twice
    CLIP_HISTORY.insert(0, text)
    del CLIP_HISTORY[CLIP_MAX:]


def refresh_clip():
    """Takes in whatever is on the clipboard now (also called when it changes)."""
    if CLIP_SELF:
        return
    try:
        cb = QApplication.clipboard()
        md = cb.mimeData()
        if md is not None and md.hasText():
            t = cb.text()
            if not CLIP_HISTORY or CLIP_HISTORY[0] != t:
                clip_push(t)
    except Exception:
        pass


def clip_preview(n):
    """First line, a few words, of Clipboard n (1 = newest). Empty when there is no such entry."""
    if not (1 <= n <= len(CLIP_HISTORY)):
        return ""
    lines = [l.strip() for l in CLIP_HISTORY[n - 1].splitlines() if l.strip()]
    words = (lines[0] if lines else "").split()
    short = " ".join(words[:3])
    if len(short) > 22:
        short = short[:21] + "\u2026"
    elif len(words) > 3 or len(lines) > 1:
        short += "\u2026"
    return short


def clip_number(action):
    try:
        return int(action[5:] or 1)
    except ValueError:
        return 1


def item_label(item):
    if isinstance(item[1], str) and item[1].startswith("clip:"):
        return clip_preview(clip_number(item[1])) or item[0]
    return item[0]


def paste_clip(sender, n):
    """Pastes Clipboard n. Number 1 is the current clipboard; an older entry is put on the
    clipboard for a moment, pasted, and the newest one is put back."""
    global CLIP_SELF
    refresh_clip()
    if n <= 1:
        sender.fire(["Control_L", "v"])
        return
    if n > len(CLIP_HISTORY):
        return
    cb = QApplication.clipboard()
    latest, entry = CLIP_HISTORY[0], CLIP_HISTORY[n - 1]
    CLIP_SELF = True
    cb.setText(entry)

    def restore():
        cb.setText(latest)
        QTimer.singleShot(200, end_self)

    def end_self():
        global CLIP_SELF
        CLIP_SELF = False
    QTimer.singleShot(120, lambda: sender.fire(["Control_L", "v"]))
    QTimer.singleShot(800, restore)


def build_tuples(items):
    """(label, action) for every slot; clipboard slots are numbered 1, 2, 3 ... in slot order."""
    out, n = [], 0
    for a in items:
        t = action_tuple(a)
        if a.get("clip"):
            n += 1
            t = (t[0], "clip:%d" % n)
        out.append(t)
    return out


_bubble_cache = {}


def _tex_bubble(tex, rx, ry, ux, uy, L, ks, spot):
    """The label sphere filled with the chosen (small) picture, stretched to the sphere, with
    the same soft edge and transparency as the plain sphere. Built once per look and kept,
    so drawing it again costs next to nothing. Returns (QImage, width, height)."""
    w = int(math.ceil(2 * rx)) + 2
    h = int(math.ceil(2 * ry)) + 2
    key = (tex.cacheKey(), w, h, int(round(math.degrees(math.atan2(uy, ux)))),
           int(round(ks * 100)), bool(spot))
    hit = _bubble_cache.get(key)
    if hit is not None:
        return hit, w, h
    if len(_bubble_cache) > 300:
        _bubble_cache.clear()
    S = 2
    cx, cy = w / 2.0, h / 2.0
    img = QImage(w * S, h * S, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.scale(S, S)
    p.drawPixmap(QRectF(cx - rx, cy - ry, 2 * rx, 2 * ry), tex, QRectF(tex.rect()))
    p.resetTransform()
    mask = QImage(w * S, h * S, QImage.Format.Format_ARGB32_Premultiplied)
    mask.fill(0)
    m = QPainter(mask)
    m.setRenderHint(QPainter.RenderHint.Antialiasing)
    m.scale(S, S)
    m.setPen(Qt.PenStyle.NoPen)
    if spot:
        g = QLinearGradient(cx - ux * L, cy - uy * L, cx + ux * L, cy + uy * L)
        g.setColorAt(0.0, QColor(0, 0, 0, int(255 * ks)))
        g.setColorAt(0.82, QColor(0, 0, 0, int(235 * ks)))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))
        m.setBrush(QBrush(g))
    else:
        m.setBrush(QColor(0, 0, 0, int(255 * ks)))
    m.drawEllipse(QPointF(cx, cy), rx, ry)
    m.end()
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    p.drawImage(0, 0, mask)
    p.end()
    _bubble_cache[key] = img
    return img, w, h


# ------------------------------------------------------- "Follow system font"
FOLLOW_MAX_CHARS = 21      # longest label while following the system font
FOLLOW_GROW = 80           # how far the sphere ring may move out to make room (px)
_sys_font = None
_follow_cache = {}


def _xft_scale():
    """Xfce's "Custom DPI" as it is now, compared with the DPI this program started with."""
    try:
        dpi = float(subprocess.run(["xfconf-query", "-c", "xsettings", "-p", "/Xft/DPI"],
                                   capture_output=True, text=True, timeout=1).stdout.strip())
        have = QApplication.primaryScreen().logicalDotsPerInch()
        return dpi / have if dpi > 0 and have > 0 else 1.0
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return 1.0


_font_seen = {}            # what each of the two sources said last time
_font_source = None        # "qt" or "desktop": the one in use


_FONT_WORDS = {"thin": 100, "extralight": 200, "ultralight": 200, "light": 300, "regular": 400,
               "book": 400, "medium": 500, "semibold": 600, "demibold": 600, "bold": 700,
               "extrabold": 800, "ultrabold": 800, "black": 900, "heavy": 900,
               "italic": 0, "oblique": 0}


def _desktop_font():
    """The desktop's own font setting (Xfce: xsettings), or None."""
    desk = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    if "xfce" in desk:
        cmds = [["xfconf-query", "-c", "xsettings", "-p", "/Gtk/FontName"]]
    elif "cinnamon" in desk:
        cmds = [["gsettings", "get", "org.cinnamon.desktop.interface", "font-name"]]
    else:
        cmds = [["gsettings", "get", "org.gnome.desktop.interface", "font-name"]]
    for cmd in cmds:
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=1).stdout.strip().strip("'")
            name, size = out.rsplit(" ", 1)
            name, words = name.rstrip(","), []
            while " " in name and name.rsplit(" ", 1)[1].lower().replace("-", "") in _FONT_WORDS:
                name, word = name.rsplit(" ", 1)
                words.insert(0, word)
            name = name.rstrip(",")
            if float(size) > 0:
                f = QFont(name)
                low = [w.lower().replace("-", "") for w in words]
                f.setStyle(QFont.Style.StyleItalic if "italic" in low or "oblique" in low
                           else QFont.Style.StyleNormal)
                weight = next((_FONT_WORDS[w] for w in low if _FONT_WORDS[w]), 400)
                f.setWeight(QFont.Weight(weight))
                if words:
                    f.setStyleName(" ".join(words))
                size = float(size)
                if "xfce" in desk:
                    size *= _xft_scale()
                f.setPointSizeF(size)
                return f
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def _find_system_font():
    """Two places can hold "the system font": Qt's own (what this program's windows use; set by
    qt5ct / qt6ct / the GTK platform theme) and the desktop's. Start with Qt's if a platform
    theme supplies it; after that, whichever was changed last wins."""
    global _font_source
    qt = QFont(QApplication.font())
    qt.setStyle(qt.style())            # say it outright, so nothing else is mixed in
    desk = _desktop_font()
    now = {"qt": qt.toString(), "desktop": desk.toString() if desk else ""}
    if _font_source is None:
        _font_source = "qt" if os.environ.get("QT_QPA_PLATFORMTHEME") else "desktop"
    else:
        for src in ("desktop", "qt"):
            if now[src] != _font_seen.get(src):
                _font_source = src
    _font_seen.update(now)
    return desk if _font_source == "desktop" and desk else qt


def print_font_info():
    refresh_system_font()
    desk = _desktop_font()
    print("Qt platform theme :", os.environ.get("QT_QPA_PLATFORMTHEME") or "(none)")
    print("Qt font           :", QApplication.font().toString())
    print("Desktop font      :", desk.toString() if desk else "(not found)")
    print("Globe uses        :", system_font().family(), system_font().pointSizeF(),
          "italic" if system_font().italic() else "")


def refresh_system_font():
    global _sys_font
    if QApplication.instance() is None:
        return
    _sys_font = _find_system_font()
    try:                                # variable fonts need the weight told to the font itself
        _sys_font.setVariableAxis(QFont.Tag(b"wght"), float(int(_sys_font.weight())))
    except (AttributeError, TypeError, ValueError):
        pass                            # Qt older than 6.7
    _follow_cache.clear()


def system_font():
    if _sys_font is None:
        refresh_system_font()
    return QFont(_sys_font)


def graphemes(text):
    """Characters as a reader sees them: an emoji or a Bengali conjunct is never cut in half."""
    out, join = [], False
    for ch in text:
        o = ord(ch)
        glue = (unicodedata.category(ch).startswith("M") or o in (0x200C, 0x200D)
                or 0xFE00 <= o <= 0xFE0F or 0x1F3FB <= o <= 0x1F3FF or 0xE0020 <= o <= 0xE007F)
        flag = (0x1F1E6 <= o <= 0x1F1FF and out and len(out[-1]) == 1
                and 0x1F1E6 <= ord(out[-1]) <= 0x1F1FF)
        if out and (glue or join or flag):
            out[-1] += ch
        else:
            out.append(ch)
        join = o in (0x200D, 0x09CD, 0x094D)
    return out


def cut_label(text, n, dots=True):
    core = text.rstrip("\u2026")
    g = graphemes(core)
    if len(g) <= n:
        return text if dots else core
    return "".join(g[:n]).rstrip() + ("\u2026" if dots else "")


def follow_pad():
    """Room kept outside the ring for a label; depends on the font only, so the window
    does not change size when the labels change."""
    w = QFontMetricsF(system_font()).horizontalAdvance("n" * FOLLOW_MAX_CHARS)
    return int(max(62.0, min(170.0, w / 2.0 + 12.0)))


def follow_layout(items, angles, gap):
    """items: label texts, angles: their screen angles. The ring sits where the Distance
    slider puts it, moved out only as much as the font size asks for (never because a text is
    long). Then labels get shorter (21 ... 1 + dots), then one letter, then a part of one.
    Returns (ring radius, [(lines, rx, ry)], clipped)."""
    font = system_font()
    key = (font.toString(), gap, tuple(items), tuple(int(round(a)) for a in angles))
    hit = _follow_cache.get(key)
    if hit is not None:
        return hit
    fm = QFontMetricsF(font)
    lh, cap = fm.height(), follow_pad() - 2.0

    def measure(n, dots):
        out = []
        for t in items:
            lines = _wrap(cut_label(t, n, dots))
            w = max(fm.horizontalAdvance(l) for l in lines)
            out.append((lines, w / 2.0 + 8.0, lh * len(lines) / 2.0 + 6.0))
        return out

    def fits(boxes, lr):
        placed = []
        for (_lines, rx, ry), a in zip(boxes, angles):
            if rx > cap:
                return False
            x, y = lr * math.cos(math.radians(a)), lr * math.sin(math.radians(a))
            hw, hh = rx * 0.85, ry * 0.85
            if math.hypot(max(abs(x) - hw, 0.0), max(abs(y) - hh, 0.0)) < GLOBE_R * 0.45:
                return False                      # would cover the globe
            if any(abs(x - px) < hw + pw and abs(y - py) < hh + ph for px, py, pw, ph in placed):
                return False                      # would sit on a neighbour
            placed.append((x, y, hw, hh))
        return True

    # 17 px is the line height of an ordinary 10 pt font: no extra distance up to there
    far = GLOBE_R + gap + int(max(0.0, min(float(FOLLOW_GROW), (lh - 17.0) * 2.5)))
    tries = [(n, True, far) for n in range(FOLLOW_MAX_CHARS, 0, -1)]
    tries.append((1, False, far))
    result = None
    for n, dots, lr in tries:
        boxes = measure(n, dots)
        if fits(boxes, lr):
            result = (lr, boxes, False)
            break
    if result is None:                            # not even one letter fits: show part of it
        pts = [(far * math.cos(math.radians(a)), far * math.sin(math.radians(a))) for a in angles]
        near = min([math.hypot(a[0] - b[0], a[1] - b[1]) for i, a in enumerate(pts)
                    for b in pts[i + 1:]] + [2.0 * cap])
        r = max(14.0, min(cap, near / 2.0))
        result = (far, [(ls, min(rx, r), min(ry, r)) for ls, rx, ry in measure(1, False)], True)
    if len(_follow_cache) > 300:
        _follow_cache.clear()
    _follow_cache[key] = result
    return result


def draw_labels(qp, c, ring, rot=0.0, style=None):
    """Fixed-ring labels on a tight dark halo that fades outward, so they read
    on any screen colour. Labels sit at ring position j + rot (wheel turn)."""
    style = style or STYLE
    font = _make_font(label_point_size())
    fm = QFontMetricsF(font)
    lh = fm.height()
    st_rank = next((j for j, it in enumerate(ring) if is_stairs(it)), None)
    ranks = [r for r in range(RING) if r != st_rank]
    follow = style.follow_font
    if follow:
        font = system_font()
        fm = QFontMetricsF(font)
        lh = fm.height()
        used = [j for j, it in enumerate(ring) if it is not None]
        home = [key_angle(AS[j]) if j == st_rank else label_angle(ranks.index(j) + round(rot), ranks)
                for j in used]
        far_r, boxes, clipped = follow_layout([item_label(ring[j]) for j in used], home,
                                              style.sphere_gap)
        boxes = dict(zip(used, boxes))
    for j, item in enumerate(ring):
        if item is None:
            continue
        lines = boxes[j][0] if follow else _wrap(item_label(item))
        w = max(fm.horizontalAdvance(l) for l in lines)
        h = lh * len(lines)
        if j == st_rank:
            ad = key_angle(AS[j])                      # the stairs never hop
        else:
            ad = label_angle(ranks.index(j) + rot, ranks)
        a = math.radians(ad)
        ux, uy = math.cos(a), math.sin(a)
        lr = far_r if follow else GLOBE_R + style.sphere_gap
        lx = c.x() + ux * lr
        ly = c.y() + uy * lr

        rx = w / 2.0 + 8.0
        ry = h / 2.0 + 6.0
        if follow:
            rx, ry = boxes[j][1], boxes[j][2]
        L = math.sqrt((rx * ux) ** 2 + (ry * uy) ** 2)
        if is_stairs(item):
            sc = style.stairs_color(item[0])
            col = (sc.red(), sc.green(), sc.blue())
        else:
            col = (style.sphere.red(), style.sphere.green(), style.sphere.blue())
        ks = 1.0 - style.sphere_transp / 100.0          # 0 % = fully solid block
        spot = style.sphere_spot                        # Spotlight: soft fading outer edge
        if style.stex is not None and not is_stairs(item):
            img, iw, ih = _tex_bubble(style.stex, rx, ry, ux, uy, L, ks, spot)
            qp.drawImage(QRectF(lx - iw / 2.0, ly - ih / 2.0, iw, ih), img)
        else:
            qp.setPen(Qt.PenStyle.NoPen)
            if spot:
                grad = QLinearGradient(lx - ux * L, ly - uy * L, lx + ux * L, ly + uy * L)
                grad.setColorAt(0.0, QColor(*col, int(255 * ks)))
                grad.setColorAt(0.82, QColor(*col, int(235 * ks)))
                grad.setColorAt(1.0, QColor(*col, 0))
                qp.setBrush(QBrush(grad))
            else:
                qp.setBrush(QColor(*col, int(255 * ks)))
            qp.drawEllipse(QPointF(lx, ly), rx, ry)

        if follow:                  # drawText (not outlines), so colour emoji show
            qp.save()
            qp.setFont(font)
            qp.setPen(style.font_qcolor())
            if clipped:
                oval = QPainterPath()
                oval.addEllipse(QPointF(lx, ly), rx, ry)
                qp.setClipPath(oval, Qt.ClipOperation.IntersectClip)
                qp.drawText(QPointF(lx - rx * 0.6, ly - ry * 0.7 + fm.ascent()), lines[0])
            else:
                for k, line in enumerate(lines):
                    lw = fm.horizontalAdvance(line)
                    qp.drawText(QPointF(lx - lw / 2.0, ly - h / 2.0 + k * lh + fm.ascent()), line)
            qp.restore()
            continue
        path = QPainterPath()
        for k, line in enumerate(lines):
            lw = fm.horizontalAdvance(line)
            y = ly - h / 2.0 + k * lh + fm.ascent()
            path.addText(QPointF(lx - lw / 2.0, y), font, line)
        qp.setPen(Qt.PenStyle.NoPen)
        qp.setBrush(style.font_qcolor())
        qp.drawPath(path)


# ------------------------------------------------------------------ overlay
class Overlay(QWidget):
    def __init__(self, model):
        super().__init__()
        self.model = model
        self.show_labels = True
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                            Qt.WindowType.Tool | Qt.WindowType.X11BypassWindowManagerHint |
                            Qt.WindowType.WindowTransparentForInput |
                            Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(SIZE, SIZE)
        self.origin = QPointF(0, 0)
        self.theme = THEMES[THEME]()
        self.scale = 1.0
        self.rot_target = 0
        self.rot_anim = 0.0
        self.dwell_key = None
        self.dwell_t0 = 0.0
        self.block_slot = None     # stairs slot we just flipped from
        self.last_slot = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    def open_at(self, x, y, scale=1.0):
        self.scale = scale
        W = int(view_size() * max(scale, LABEL_MIN))
        self.resize(W, W)
        self.origin = QPointF(x, y)
        self.move(int(x) - W // 2, int(y) - W // 2)
        self.theme.reset()
        self.rot_target = self.model.rot
        self.rot_anim = float(self.model.rot)
        self.dwell_key = None
        self.block_slot = None
        self.show()
        self.timer.start(16)

    def set_rot(self, n):
        self.rot_target = n

    def close_globe(self):
        self.timer.stop()
        self.hide()

    def flip_page(self, item):
        self.step_page(1)

    def step_page(self, step):
        self.model.page = max(0, min(len(PAGES) - 1, self.model.page + step))
        self.model.rot = 0              # a new page always starts from home
        self.rot_target = 0
        self.rot_anim = 0.0
        self.dwell_key = None
        self.block_slot = self.last_slot      # no ping-pong while resting on the same slot

    def click_stairs(self):
        """Left click while the pointer rests on the stairs slot: straight to the next page,
        no resting time and no moving off and back on (the usual flick still works as before)."""
        p = QCursor.pos()
        st = Selector.pick((p.x() - self.origin.x()) / self.scale,
                           (p.y() - self.origin.y()) / self.scale)
        item = None
        if st.selected is not None:
            item = item_at(self.model.page, st.selected, self.model.rot)
        if is_stairs(item):
            self.step_page(1)

    def tick(self):
        # visuals + page dwell only: nothing here ever fires an action
        p = QCursor.pos()
        st = Selector.pick((p.x() - self.origin.x()) / self.scale,
                           (p.y() - self.origin.y()) / self.scale)
        if st.selected is not None and item_at(self.model.page, st.selected, self.model.rot) is None:
            st.selected = None                            # nothing sits in that slot
            st.strength = 0.0
        self.theme.update(st)
        self.rot_anim += (self.rot_target - self.rot_anim) * 0.3

        self.last_slot = st.selected
        if self.block_slot is not None and st.selected != self.block_slot:
            self.block_slot = None
        item = None
        if st.selected is not None:
            item = item_at(self.model.page, st.selected, self.model.rot)
        if is_stairs(item) and self.block_slot is not None:
            self.dwell_key = None
        elif is_stairs(item):
            key = (self.model.page, st.selected, self.model.rot)
            now = time.monotonic()
            if DWELL_MS <= 0:
                self.flip_page(item)              # instant: executes as soon as it is selected
            elif key != self.dwell_key:
                self.dwell_key = key
                self.dwell_t0 = now
            elif now - self.dwell_t0 >= DWELL_MS / 1000.0:
                self.flip_page(item)
        else:
            self.dwell_key = None
        self.update()

    def paintEvent(self, _):
        qp = QPainter(self)
        # wipe the whole square to fully transparent first, so no style or stale frame shows as a box
        qp.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        qp.fillRect(self.rect(), QColor(0, 0, 0, 0))
        qp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        qp.translate(self.width() / 2.0, self.height() / 2.0)
        qp.scale(self.scale, self.scale)
        c = QPointF(0.0, 0.0)
        ring = PAGES[self.model.page]
        self.theme.paint(qp, c, ring, self.model.rot, STYLE)
        if self.show_labels:
            k = max(self.scale, LABEL_MIN) / self.scale
            if k > 1.0001:                      # small globe: spheres keep their 80 % size and distance
                qp.scale(k, k)
            draw_labels(qp, c, ring, self.rot_anim, STYLE)
        qp.end()


class Catcher(QWidget):
    """The mouse area of the pinned globe: a window with nothing in it, under the painted one.
    Only this one is resized and shaped, so the compositor has nothing old to flash."""
    def __init__(self, pin):
        super().__init__()
        self.pin = pin
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                            Qt.WindowType.Tool | Qt.WindowType.X11BypassWindowManagerHint |
                            Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        qp.fillRect(self.rect(), QColor(0, 0, 0, 0))
        qp.end()

    def mousePressEvent(self, ev):
        self.pin.mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        self.pin.mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        self.pin.mouseReleaseEvent(ev)

    def wheelEvent(self, ev):
        self.pin.wheelEvent(ev)


class PinnedOverlay(Overlay):
    """"Stays on screen": the globe sits on the screen without its spheres. Hover it for the
    'Hold before the globe appears' time and the spheres appear and it works (left click fires
    the sphere under the pointer, the wheel hops the actions); leave it for the same time and the
    spheres go again. Dragging the idle globe with the left button moves it."""
    fired = pyqtSignal(object)
    moved = pyqtSignal(int, int)

    def __init__(self, model):
        super().__init__(model)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint |
                            Qt.WindowType.Tool | Qt.WindowType.X11BypassWindowManagerHint |
                            Qt.WindowType.WindowTransparentForInput |
                            Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.catcher = Catcher(self)              # idle size, never changes on hover
        self.wide = Catcher(self)                 # full size, only there while the spheres are
        self.show_labels = False
        self.expanded = False
        self.suspended = False
        self.dragging = False
        self.pressing = False
        self.press_pos = QPoint(0, 0)
        self.drag_off = QPointF(0, 0)
        self.target = False
        self.shape_ok = True
        self.xdisp = None
        self.sw = QTimer(self)
        self.sw.setSingleShot(True)
        self.sw.timeout.connect(self.switch)
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.watch)

    # --- geometry
    def idle_px(self):
        return int(2 * GLOBE_R * self.scale) + 8

    def full_px(self):
        return int(view_size() * max(self.scale, LABEL_MIN))

    def apply_geometry(self):
        """The window always keeps its full size (no resize when the spheres come and go: that
        was the flash); only the shape the window reacts to changes."""
        side = self.full_px()
        if self.width() != side or self.height() != side:
            self.resize(side, side)
        self.move(int(self.origin.x()) - side // 2, int(self.origin.y()) - side // 2)
        self.apply_mask()

    def apply_mask(self):
        """Two blank mouse windows, so that neither is resized when the spheres come and go."""
        self.place(self.catcher, self.idle_px() if self.idle_px() < self.full_px() else self.full_px())
        if self.expanded:
            self.place(self.wide, self.full_px())
            self.wide.show()
        else:
            self.wide.hide()

    def place(self, w, d):
        x, y = int(self.origin.x()) - d // 2, int(self.origin.y()) - d // 2
        g = w.geometry()
        if (g.x(), g.y(), g.width(), g.height()) != (x, y, d, d):
            w.setGeometry(x, y, d, d)
        reg = QRegion(0, 0, d, d, QRegion.RegionType.Ellipse)
        if self.shape_ok and self.set_input_shape(w, reg):
            return
        self.shape_ok = False
        w.setMask(reg)                              # fallback: the old way

    def let_click_through(self):
        """For a moment the whole globe lets the mouse through to the program below."""
        if self.shape_ok and all([self.set_input_shape(w, QRegion()) for w in (self.catcher, self.wide)]):
            QTimer.singleShot(500, self.apply_mask)

    def set_input_shape(self, w, reg):
        try:
            if self.xdisp is None:
                from Xlib import display as xdisplay
                self.xdisp = xdisplay.Display()
            from Xlib import X
            from Xlib.ext import shape
            win = self.xdisp.create_resource_object("window", int(w.winId()))
            rects = [(r.x(), r.y(), r.width(), r.height()) for r in reg.rects()]
            win.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, rects)
            self.xdisp.sync()
            return True
        except Exception:
            return False

    def default_pos(self):
        g = QApplication.primaryScreen().availableGeometry()
        return g.right() - 110, g.bottom() - 150

    def start(self, kind):
        """Show (or re-show) the idle globe at its saved place."""
        global DEAD_NOW
        self.scale = scale_for(kind)
        inner = inner_for(kind)
        DEAD_NOW = dead_for(inner)
        self.theme.cut = cut_for(inner) if inner > 0 else 0.0
        x, y = STAY_POS
        if x < 0 or y < 0:
            x, y = self.default_pos()
        g = QApplication.primaryScreen().virtualGeometry()
        x = max(g.left(), min(g.right(), x))
        y = max(g.top(), min(g.bottom(), y))
        self.origin = QPointF(x, y)
        self.suspended = False
        self.collapse()
        self.apply_geometry()
        self.catcher.show()
        self.show()
        self.raise_()                               # painted window above the blank one
        self.poll.start(40)

    def stop(self):
        self.poll.stop()
        self.sw.stop()
        self.timer.stop()
        self.suspended = True
        self.expanded = False
        self.pressing = False
        self.dragging = False
        self.hide()
        self.catcher.hide()
        self.wide.hide()

    # --- states
    def expand(self):
        global DEAD_NOW
        self.expanded = True
        self.show_labels = True
        self.theme.reset()
        self.model.page = 0
        self.model.rot = 0
        self.rot_target = 0
        self.rot_anim = 0.0
        self.dwell_key = None
        self.block_slot = None
        self.apply_geometry()
        self.repaint()
        self.timer.start(16)

    def collapse(self):
        self.expanded = False
        self.show_labels = False
        self.timer.stop()
        self.theme.reset()
        self.model.page = 0
        self.model.rot = 0
        self.rot_target = 0
        self.rot_anim = 0.0
        self.repaint()
        self.apply_geometry()

    def inside(self):
        p = QCursor.pos()
        d = math.hypot(p.x() - self.origin.x(), p.y() - self.origin.y())
        if self.expanded:
            return d <= self.full_px() / 2.0 - 2
        return d <= GLOBE_R * self.scale + 4

    def watch(self):
        if self.suspended or self.pressing:
            return
        want = self.inside()
        if want == self.expanded:
            self.sw.stop()
            self.target = want
        elif not self.sw.isActive() or self.target != want:
            self.target = want
            self.sw.start(HOLD_MS)

    def switch(self):
        if self.suspended or self.pressing:
            return
        if self.target and not self.expanded:
            self.expand()
        elif not self.target and self.expanded:
            self.collapse()

    # --- mouse
    def mousePressEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        gp = _gpos(ev)
        self.pressing = True
        self.press_pos = gp
        self.dragging = False
        self.sw.stop()
        self.drag_off = QPointF(gp.x() - self.origin.x(), gp.y() - self.origin.y())

    def mouseMoveEvent(self, ev):
        if not self.pressing:
            return
        gp = _gpos(ev)
        if not self.dragging:
            if math.hypot(gp.x() - self.press_pos.x(), gp.y() - self.press_pos.y()) < 6:
                return                              # still a click, not a drag
            self.dragging = True
        # a pressed globe follows the pointer, idle or with its spheres out
        self.origin = QPointF(gp.x() - self.drag_off.x(), gp.y() - self.drag_off.y())
        self.apply_geometry()

    def mouseReleaseEvent(self, ev):
        if ev.button() != Qt.MouseButton.LeftButton or not self.pressing:
            return
        self.pressing = False
        if self.dragging:
            self.dragging = False
            self.moved.emit(int(self.origin.x()), int(self.origin.y()))
            return
        if not self.expanded:
            return
        p = QCursor.pos()                           # a plain click: fires the sphere under the pointer
        st = Selector.pick((p.x() - self.origin.x()) / self.scale,
                           (p.y() - self.origin.y()) / self.scale)
        item = None
        if st.selected is not None:
            item = item_at(self.model.page, st.selected, self.model.rot)
        if is_stairs(item):
            self.step_page(1)                       # a click on the stairs: next page at once
        elif item is not None:
            self.model.page = 0
            self.model.rot = 0
            self.rot_target = 0
            self.fired.emit(item)

    def wheelEvent(self, ev):
        if not self.expanded:
            return
        dy = ev.angleDelta().y()
        if dy:
            self.model.rot += -1 if dy > 0 else 1
            self.set_rot(self.model.rot)


# --------------------------------------------------------------- controller
class Controller(QObject):
    def __init__(self):
        super().__init__()
        self.model = Model()
        self.overlay = Overlay(self.model)
        self.pin = PinnedOverlay(self.model)
        self.pin.fired.connect(self.on_pin_fire)
        self.pin.moved.connect(self.on_pin_moved)
        self.pin_saver = None
        self.sender = Sender()
        self.active = False
        self.enabled = False
        self.grabber = None
        self.ox = 0
        self.oy = 0
        self.kind = "mouse"
        self.scale = 1.0
        self.hold = QTimer(self)
        self.hold.setSingleShot(True)
        self.hold.timeout.connect(self.show_globe)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self.check_schedule)
        self.clock.start(1000)
        self.font_seen = None                 # the system font the pinned globe is sized for
        self.font_clock = QTimer(self)
        self.font_clock.timeout.connect(self.check_font)
        self.font_clock.start(2000)
        self.turn_on()

    def check_font(self):
        """"Follow system font": a new system font or size is taken in while running."""
        if not STYLE.follow_font:
            self.font_seen = None
            return
        refresh_system_font()
        now = system_font().toString()
        if now != self.font_seen:
            self.font_seen = now
            if STAY_ON and self.enabled and not self.active and not self.pin.expanded:
                self.pin.apply_geometry()
                self.pin.update()
            for w in QApplication.topLevelWidgets():
                if isinstance(w, SettingsWindow) and w.isVisible():
                    w.update_preview()

    def check_schedule(self):
        self.clock.setInterval(next_change_ms(STYLE.schedule) if STYLE.schedule else 1000)
        if STYLE.schedule:
            tex = load_texture(scheduled_path(STYLE.schedule))
            if tex is not STYLE.tex:
                STYLE.tex = tex
                self.pin.update()

    def turn_on(self):
        if self.enabled:
            return
        g = Grabber()
        g.pressed.connect(self.on_pressed)
        g.tap.connect(self.on_tap)
        g.released.connect(self.on_released)
        g.wheel.connect(self.on_wheel)
        g.left.connect(self.on_left_click)
        g.device.connect(self.on_device)
        g.start()
        self.grabber = g
        global GRABBER
        GRABBER = g
        self.enabled = True
        self.refresh_pin()

    def turn_off(self):
        if not self.enabled:
            return
        self.hold.stop()
        self.active = False
        self.overlay.close_globe()
        self.pin.stop()
        global GRABBER
        GRABBER = None
        self.grabber.stop()          # the trigger button goes back to the system
        self.grabber = None
        self.enabled = False

    @pyqtSlot(str)
    def on_device(self, kind):
        self.kind = kind

    def refresh_pin(self):
        """The 'Stays on screen' globe follows the setting (also after Save & apply)."""
        if STAY_ON and self.enabled and not self.active:
            self.pin.start(self.kind)
        else:
            self.pin.stop()

    @pyqtSlot(object)
    def on_pin_fire(self, item):
        if is_here_click(item[1]):
            # A scroll circle started on top of the globe only works once the pointer has left
            # it, so this one click waits: move the pointer onto the page, the click follows.
            QTimer.singleShot(PIN_CLICK_DELAY_MS, lambda: self.pin_click_now(item))
        else:
            QTimer.singleShot(30, lambda: self.sender.fire(item[1]))

    def pin_click_now(self, item):
        self.pin.let_click_through()
        QTimer.singleShot(30, lambda: self.sender.fire(item[1]))

    @pyqtSlot(int, int)
    def on_pin_moved(self, x, y):
        global STAY_POS
        STAY_POS = (x, y)
        if self.pin_saver is not None:
            self.pin_saver(x, y)

    @pyqtSlot(int, int)
    def on_pressed(self, x, y):
        if RECORDING_BTN:
            return
        self.ox, self.oy = x, y
        self.model.page = 0
        self.model.rot = 0
        self.hold.start(HOLD_MS)

    @pyqtSlot()
    def on_tap(self):
        self.hold.stop()

    @pyqtSlot()
    def on_left_click(self):
        if self.active:
            self.overlay.click_stairs()

    @pyqtSlot(int)
    def on_wheel(self, d):
        self.model.rot += d              # hops the actions; the stairs slot stays put
        if not self.active:              # the hold time is already over: show the globe now
            self.hold.stop()
            self.show_globe()
        self.overlay.set_rot(self.model.rot)

    @pyqtSlot()
    def show_globe(self):
        self.active = True
        self.pin.stop()
        global DEAD_NOW
        self.scale = scale_for(self.kind)
        inner = inner_for(self.kind)
        DEAD_NOW = dead_for(inner)
        self.overlay.theme.cut = cut_for(inner) if inner > 0 else 0.0
        refresh_clip()
        self.overlay.open_at(self.ox, self.oy, self.scale)

    @pyqtSlot(int, int)
    def on_released(self, x, y):
        self.hold.stop()
        if not self.active:
            return
        self.active = False
        # selection comes straight from the release position, not from drawing
        st = Selector.pick((x - self.ox) / self.scale, (y - self.oy) / self.scale)
        item = None
        if st.selected is not None:
            item = item_at(self.model.page, st.selected, self.model.rot)
        self.model.page = 0           # page and rotation last for one press only
        self.model.rot = 0
        self.overlay.close_globe()
        self.refresh_pin()
        if item is not None and not is_stairs(item):
            QTimer.singleShot(30, lambda: self.sender.fire(item[1]))


# ------------------------------------------------------------------ config
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".config", "clickerskey")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULT_CONFIG = {'globe_schedule': [],
 'hold_ms': 400,
 'stairs_rest_ms': 250,
 'stairs_slot': 6,
 'slot_start': '#000050',
 'slot_end': '#230000',
 'globe_color': '#92a5d6',
 'globe_texture': '',
 'globe_transparency': 0,
 'slot_transparency': 90,
 'stairs_transparency': 0,
 'sphere_transparency': 0,
 'font_color': 'white',
 'look_rev': 1,
 'sphere_texture': '',
 'sphere_spotlight': True,
 'follow_system_font': False,
 'stay_on_screen': False,
 'ui_dark': None,
 'stay_x': -1,
 'stay_y': -1,
 'theme': 'default',
 'theme_file': '',
 'theme_settings': {},
 'sphere_color': '#55557f',
 'sphere_gap': 36,
 'stairs_colors': {},
 'size_mouse': 100,
 'size_touchpad': 164,
 'inner_mouse': 30,
 'inner_touchpad': 79,
 'pointer_mode': 'auto',
 'profile': 'Default',
 'activation_button': 2,
 'recorded': [],
 'toggle_key': 'F9',
 'toggle_button': 0,
 'middle_hold': False,
 'middle_hold_ms': 1000,
 'chord_toggle': False,
 'actions': [{'label': 'AutoScroll Middle', 'type': 'click', 'keys': '', 'cmd': '',
              'click': {'button': 2, 'double': False, 'here': True, 'cls': '', 'title': '',
                        'ax': 'L', 'ay': 'T', 'dx': 0, 'dy': 0, 'abs': [0, 0]}},
             {'label': 'Clipboard 1', 'type': 'keys', 'keys': '', 'cmd': '', 'clip': True},
             {'label': 'Clipboard 2', 'type': 'keys', 'keys': '', 'cmd': '', 'clip': True},
             {'label': 'F9', 'type': 'keys', 'keys': 'F9', 'cmd': ''},
             {'label': 'Screenshot', 'type': 'keys', 'keys': 'Print', 'cmd': ''},
             {'label': 'Esc', 'type': 'keys', 'keys': 'Escape', 'cmd': ''}],
 'stairs_color': '#000000'}

_PRETTY = {"Control_L": "Ctrl", "Alt_L": "Alt", "Shift_L": "Shift", "Super_L": "Super",
           "Return": "Enter", "Escape": "Esc", "BackSpace": "Backspace",
           "Prior": "PgUp", "Next": "PgDn", "space": "Space", "Delete": "Del",
           "Caps_Lock": "Caps lock", "Print": "PrtSc", "Num_Lock": "Num lock",
           "Scroll_Lock": "Scroll lock"}


def pretty_keys(keys):
    parts = [p.strip() for p in keys.split("+") if p.strip()]
    return "+".join(_PRETTY.get(p, p.upper() if len(p) == 1 else p) for p in parts)


def auto_label(a):
    if a.get("clip"):
        return "Clipboard"
    if a.get("type") == "click" and a.get("click"):
        return "Click"
    if a.get("type") == "cmd" or (a.get("cmd", "").strip() and not a.get("keys", "").strip()):
        c = a.get("cmd", "").strip()
        return ("Command: " + c[:28] + ("..." if len(c) > 28 else "")) if c else "Command"
    return pretty_keys(a.get("keys", "")) or "?"


# ---------------------------------------------------------------- profiles
# A profile is a named set of actions. "Default" is built in: it always exists,
# cannot be overwritten and cannot be deleted. Others live in ~/.config/clickerskey/profiles.
DEFAULT_PROFILE = "Default"
PROFILE_DIR = os.path.join(os.path.expanduser("~"), ".config", "clickerskey", "profiles")


def _k(label, keys):
    return {"label": label, "type": "keys", "keys": keys, "cmd": ""}


def _c(label, cmd):
    return {"label": label, "type": "cmd", "keys": "", "cmd": cmd}


AUTOSCROLL_ACTION = {"label": "AutoScroll Middle", "type": "click", "keys": "", "cmd": "",
                     "click": {"button": 2, "double": False, "here": True, "cls": "", "title": "",
                               "ax": "L", "ay": "T", "dx": 0, "dy": 0, "abs": [0, 0]}}

DEFAULT_PROFILE_ACTIONS = [
    AUTOSCROLL_ACTION,
    _k("F9", "F9"), _k("F11", "F11"), _k("Esc", "Escape"), _k("Enter", "Return"), _k("Alt+Tab", "Alt_L+Tab"),
    _c("Lock", "cinnamon-screensaver-command --lock"), _c("Tasks", "gnome-system-monitor"),
    _k("Copy", "Control_L+c"), _k("Paste", "Control_L+v"), _k("Cut", "Control_L+x"),
    _k("Undo", "Control_L+z"), _k("Select all", "Control_L+a"), _k("Save", "Control_L+s"),
    _k("Close tab", "Control_L+w"), _k("New tab", "Control_L+t"), _k("Refresh", "F5"),
    _k("Screenshot", "Print"), _k("Desktop", "Super_L+d"), _k("Close window", "Alt_L+F4"),
]


def clean_action(a):
    out = {"label": str(a.get("label", "")),
           "type": "cmd" if a.get("type") == "cmd" else "keys",
           "keys": str(a.get("keys", "")),
           "cmd": str(a.get("cmd", ""))}
    if a.get("clip"):
        out["clip"] = True
    c = a.get("click")
    if a.get("type") == "click" and isinstance(c, dict) and isinstance(c.get("button"), int):
        out["type"] = "click"
        out["click"] = {"button": c["button"], "double": bool(c.get("double")),
                        "cls": str(c.get("cls", "")), "title": str(c.get("title", "")),
                        "ax": "R" if c.get("ax") == "R" else "L",
                        "ay": "B" if c.get("ay") == "B" else "T",
                        "dx": int(c.get("dx", 0)), "dy": int(c.get("dy", 0)),
                        "abs": [int(v) for v in (c.get("abs") or [0, 0])[:2]]}
        if c.get("here"):
            out["click"]["here"] = True               # "where the pointer is now"
        ctl = c.get("ctl")
        if isinstance(ctl, dict) and ctl.get("role") is not None:
            out["click"]["ctl"] = {
                "app": str(ctl.get("app", "")), "win": str(ctl.get("win", "")),
                "role": str(ctl.get("role", "")), "name": str(ctl.get("name", "")),
                "chain": [[str(a), str(b)] for a, b in
                          [(x + ["", ""])[:2] for x in ctl.get("chain", []) if isinstance(x, list)]][-8:],
                "path": [int(i) for i in ctl.get("path", []) if isinstance(i, int)][:40]}
    return out


def _profile_file(name):
    safe = "".join(ch if (ch.isalnum() or ch in " -_") else "_" for ch in name).strip() or "profile"
    return os.path.join(PROFILE_DIR, safe + ".json")


def list_profiles():
    names = []
    try:
        for fn in sorted(os.listdir(PROFILE_DIR)):
            if fn.endswith(".json"):
                with open(os.path.join(PROFILE_DIR, fn), "r", encoding="utf-8") as f:
                    n = json.load(f).get("name")
                if isinstance(n, str) and n.strip() and n.strip().lower() != DEFAULT_PROFILE.lower():
                    names.append(n.strip())
    except Exception:
        pass
    return [DEFAULT_PROFILE] + sorted(set(names), key=str.lower)


def load_profile(name):
    """Actions of a profile, or None if it cannot be read."""
    if name.strip().lower() == DEFAULT_PROFILE.lower():
        return [dict(a) for a in DEFAULT_PROFILE_ACTIONS]
    try:
        with open(_profile_file(name), "r", encoding="utf-8") as f:
            data = json.load(f)
        return [clean_action(a) for a in data.get("actions", [])]
    except Exception:
        return None


def save_profile(name, actions):
    os.makedirs(PROFILE_DIR, exist_ok=True)
    with open(_profile_file(name), "w", encoding="utf-8") as f:
        json.dump({"name": name, "actions": [clean_action(a) for a in actions]}, f,
                  indent=2, ensure_ascii=False)


def write_profile_file(path, name, actions):
    """A copy of a profile as a .json file anywhere (same format as the saved profiles)."""
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"name": name, "actions": [clean_action(a) for a in actions]}, f,
                  indent=2, ensure_ascii=False)


def import_profile_file(path):
    """Copies a profile .json picked from anywhere into the saved profiles; returns its name or None."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        raw = data if isinstance(data, list) else data.get("actions", None)
        if not isinstance(raw, list):
            return None
        acts = [clean_action(a) for a in raw if isinstance(a, dict)]
        name = data.get("name") if isinstance(data, dict) else None
    except Exception:
        return None
    if not isinstance(name, str) or not name.strip():
        name = os.path.splitext(os.path.basename(path))[0]
    name = name.strip()
    if name.lower() == DEFAULT_PROFILE.lower():
        name += " (file)"
    taken = [n.lower() for n in list_profiles()]
    base, k = name, 2
    while name.lower() in taken:
        name = "%s (%d)" % (base, k)
        k += 1
    try:
        save_profile(name, acts)
    except OSError:
        return None
    return name


def delete_profile(name):
    try:
        os.remove(_profile_file(name))
    except OSError:
        pass


class MarkedSlider(QSlider):
    """Horizontal slider with small marks under the groove (near / default / far). They are drawn
    here, not by the style: the style's own tick marks push the groove up, and then the text beside
    the slider can never sit level with it."""

    def __init__(self, *args):
        super().__init__(*args)
        self.marks = []

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.marks or self.maximum() <= self.minimum():
            return
        if PYQT == 6:
            from PyQt6.QtWidgets import QStyle, QStyleOptionSlider
        else:
            from PyQt5.QtWidgets import QStyle, QStyleOptionSlider
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        st = self.style()
        groove = st.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = st.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        span = groove.width() - handle.width()
        y1 = min(groove.bottom() + 4, self.height() - 4)
        p = QPainter(self)
        col = self.palette().color(QPalette.ColorRole.WindowText)
        col.setAlpha(140)
        p.setPen(QPen(col, 1))
        for v in self.marks:
            x = groove.x() + handle.width() // 2 + QStyle.sliderPositionFromValue(
                self.minimum(), self.maximum(), v, span, opt.upsideDown)
            p.drawLine(x, y1, x, y1 + 3)
        p.end()


def small_label(lb):
    """Small caption text. Done with the font, not a style sheet: a style sheet freezes the
    label's colours, so they would not follow the light / dark switch."""
    f = lb.font()
    f.setPixelSize(10)
    lb.setFont(f)


def kvantum_active():
    app = QApplication.instance()
    return app is not None and app.style().objectName().lower().startswith("kvantum")


def use_kvantum(app):
    """Pick the Kvantum style when the user has set Kvantum up (an explicit QT_STYLE_OVERRIDE wins)."""
    if os.environ.get("QT_STYLE_OVERRIDE"):
        return
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    if os.path.isfile(os.path.join(base, "Kvantum", "kvantum.kvconfig")):
        for key in QStyleFactory.keys():
            if key.lower() == "kvantum":
                app.setStyle(key)


def apply_ui_mode(dark):
    """Light or dark look for the settings window and its dialogs (None = the system look)."""
    if dark is None:
        return
    if PYQT == 6:
        from PyQt6.QtGui import QPalette
    else:
        from PyQt5.QtGui import QPalette
    app = QApplication.instance()
    if app is None or kvantum_active():
        return                      # the Kvantum theme decides the colours
    app.setStyle("Fusion")          # only for a forced light / dark look
    if not dark:
        app.setPalette(app.style().standardPalette())
        return
    p = QPalette()
    base, alt, text = QColor(35, 38, 46), QColor(45, 49, 59), QColor(225, 228, 235)
    for role, col in ((QPalette.ColorRole.Window, QColor(48, 52, 62)), (QPalette.ColorRole.WindowText, text),
                      (QPalette.ColorRole.Base, base), (QPalette.ColorRole.AlternateBase, alt),
                      (QPalette.ColorRole.ToolTipBase, QColor(60, 65, 78)), (QPalette.ColorRole.ToolTipText, text),
                      (QPalette.ColorRole.Text, text), (QPalette.ColorRole.Button, QColor(60, 65, 78)),
                      (QPalette.ColorRole.ButtonText, text), (QPalette.ColorRole.BrightText, QColor(255, 90, 90)),
                      (QPalette.ColorRole.Link, QColor(110, 170, 255)), (QPalette.ColorRole.Highlight, QColor(70, 120, 200)),
                      (QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))):
        p.setColor(role, col)
    dim = QColor(130, 135, 148)
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, dim)
    app.setPalette(p)


class FixedRows(QStyledItemDelegate):
    def sizeHint(self, option, index):
        sz = super().sizeHint(option, index)
        sz.setHeight(QFontMetrics(QApplication.font()).height() + 6)
        return sz


class ProfileDialog(QDialog):
    """A 'save as' style window: the saved profiles in a list, in save, load or delete mode."""

    def __init__(self, parent, mode, current):
        super().__init__(parent)
        self.mode = mode
        self.name = None
        self.setWindowTitle({"save": "Save profile", "load": "Load profile",
                             "delete": "Delete profile"}[mode])
        self.resize(360, 380)
        self.lst = QListWidget()
        for n in list_profiles():
            self.lst.addItem(n + ("   (built in)" if n == DEFAULT_PROFILE else ""))
        self.names = list_profiles()
        self.ed = QLineEdit()
        self.ed.setPlaceholderText("Profile name")
        if mode == "save" and current != DEFAULT_PROFILE:
            self.ed.setText(current)
        self.file_path = None
        self.btn_file = QPushButton("Save to file" if mode == "save" else "Load from file")
        self.btn_file.clicked.connect(self.pick_save_file if mode == "save" else self.pick_file)
        ok_text = {"save": "Save", "load": "Load", "delete": "Delete"}[mode]
        self.btn_ok = QPushButton(ok_text)
        self.btn_ok.setDefault(True)
        btn_cancel = QPushButton("Cancel")
        self.btn_ok.clicked.connect(self.accept_now)
        btn_cancel.clicked.connect(self.reject)
        self.lst.currentRowChanged.connect(self.row_changed)
        if mode != "save":
            self.lst.itemDoubleClicked.connect(lambda _: self.accept_now())
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Saved profiles"))
        lay.addWidget(self.lst, 1)
        if mode == "save":
            lay.addWidget(QLabel("Name"))
            lay.addWidget(self.ed)
        row = QHBoxLayout()
        if mode in ("save", "load"):
            row.addWidget(self.btn_file)
        row.addStretch(1)
        row.addWidget(self.btn_ok)
        row.addWidget(btn_cancel)
        lay.addLayout(row)
        if mode != "save":
            want = self.names.index(current) if current in self.names else 0
            self.lst.setCurrentRow(want)
        self.row_changed(self.lst.currentRow())

    def pick_save_file(self):
        base = self.ed.text().strip() or "profile"
        safe = re.sub(r'[\\/:*?"<>|]+', "_", base)
        path, _ = QFileDialog.getSaveFileName(self, "Save to file",
                                              os.path.join(os.path.expanduser("~"), safe + ".json"),
                                              "Profile files (*.json);;All files (*)")
        if path:
            if not os.path.splitext(path)[1]:
                path += ".json"
            self.file_path = path
            self.name = self.ed.text().strip() or os.path.splitext(os.path.basename(path))[0]
            self.accept()

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load from file", os.path.expanduser("~"),
                                              "Profile files (*.json);;All files (*)")
        if path:
            self.file_path = path
            self.accept()

    def row_changed(self, row):
        if not (0 <= row < len(self.names)):
            self.btn_ok.setEnabled(self.mode == "save")
            return
        n = self.names[row]
        if self.mode == "save":
            if n != DEFAULT_PROFILE:
                self.ed.setText(n)
        elif self.mode == "delete":
            self.btn_ok.setEnabled(n != DEFAULT_PROFILE)    # Default can never be deleted

    def accept_now(self):
        if self.mode == "save":
            name = self.ed.text().strip()
            if not name:                       # nothing typed: the next free "Profile N"
                taken = [n.lower() for n in self.names]
                k = 1
                while "profile %d" % k in taken:
                    k += 1
                name = "Profile %d" % k
            if name.lower() == DEFAULT_PROFILE.lower():
                QMessageBox.warning(self, "ClickersKey",
                                    "\"Default\" is built in and cannot be replaced. Pick another name.")
                return
            if name.lower() in [n.lower() for n in self.names]:
                if QMessageBox.question(self, "ClickersKey",
                                        "A profile named \"%s\" already exists. Replace it?" % name
                                        ) != QMessageBox.StandardButton.Yes:
                    return
                name = next(n for n in self.names if n.lower() == name.lower())
            self.name = name
        else:
            row = self.lst.currentRow()
            if not (0 <= row < len(self.names)):
                return
            self.name = self.names[row]
            if self.mode == "delete":
                if self.name == DEFAULT_PROFILE:
                    return
                if QMessageBox.question(self, "ClickersKey",
                                        "Delete the profile \"%s\"?" % self.name) != QMessageBox.StandardButton.Yes:
                    return
        self.accept()


def stairs_labels(n_actions):
    """Labels of the stairs switches that exist for this many actions."""
    out = []
    for ring in build_pages([("x", [])] * n_actions, 0):
        out += [it[0] for it in ring if is_stairs(it)]
    return out


# What a theme remembers: its look. (Sizes, timing, keys and actions are shared by all themes.)
APPEAR_KEYS = ("slot_start", "slot_end", "globe_color", "globe_texture", "globe_transparency",
               "slot_transparency", "stairs_transparency", "sphere_transparency", "font_color",
               "stairs_color", "sphere_color", "sphere_gap", "stairs_colors",
               "sphere_texture", "sphere_spotlight", "globe_schedule")
EXTRA_LOOK_KEYS = ("slot_transparency", "stairs_transparency", "sphere_transparency", "font_color",
                   "stairs_color", "sphere_spotlight")
THEME_IDS = [t for t, _ in THEME_LIST] + [t for t, _ in USER_THEME_LIST] + ["custom"]


def factory_appearance():
    return json.loads(json.dumps({k: DEFAULT_CONFIG[k] for k in APPEAR_KEYS}))



# The look every theme starts with (and goes back to with the theme's Reset button).
BAKED_LOOKS = {'default': {'slot_start': '#000050',
             'slot_end': '#230000',
             'globe_color': '#92a5d6',
             'globe_texture': '',
             'globe_transparency': 0,
             'slot_transparency': 90,
             'stairs_transparency': 0,
             'sphere_transparency': 0,
             'font_color': 'white',
             'stairs_color': '#000000',
             'sphere_color': '#55557f',
             'sphere_gap': 36,
             'stairs_colors': {}},
 'green_ball': {'slot_start': '#555500',
                'slot_end': '#ffff00',
                'globe_color': '#555500',
                'globe_texture': '',
                'globe_transparency': 0,
                'slot_transparency': 51,
                'stairs_transparency': 0,
                'sphere_transparency': 0,
                'font_color': 'white',
                'stairs_color': '#1a1a00',
                'sphere_color': '#555500',
                'sphere_gap': 27,
                'stairs_colors': {}},
 'black_white': {'slot_start': '#3c4250',
                 'slot_end': '#000000',
                 'globe_color': '#3c4250',
                 'globe_texture': '',
                 'globe_transparency': 0,
                 'slot_transparency': 0,
                 'stairs_transparency': 0,
                 'sphere_transparency': 0,
                 'font_color': 'white',
                 'stairs_color': '#000000',
                 'sphere_color': '#080a12',
                 'sphere_gap': 36,
                 'stairs_colors': {}},
 'aqua_hue': {'slot_start': '#00007f',
              'slot_end': '#002600',
              'globe_color': '#00007f',
              'globe_texture': '',
              'globe_transparency': 5,
              'slot_transparency': 78,
              'stairs_transparency': 0,
              'sphere_transparency': 0,
              'font_color': 'dark',
              'stairs_color': '#000000',
              'sphere_color': '#00557f',
              'sphere_gap': 36,
              'stairs_colors': {}},
 'jade_zet': {'slot_start': '#aaffff',
              'slot_end': '#172323',
              'globe_color': '#55ffff',
              'globe_texture': '',
              'globe_transparency': 4,
              'slot_transparency': 19,
              'stairs_transparency': 0,
              'sphere_transparency': 0,
              'font_color': 'dark',
              'stairs_color': '#101818',
              'sphere_color': '#aaffff',
              'sphere_gap': 27,
              'stairs_colors': {}},
 'pingpong': {'slot_start': '#ffffff',
              'slot_end': '#191919',
              'globe_color': '#ffaa7f',
              'globe_texture': '',
              'globe_transparency': 23,
              'slot_transparency': 57,
              'stairs_transparency': 59,
              'sphere_transparency': 0,
              'font_color': 'dark',
              'stairs_color': '#ffffff',
              'sphere_color': '#ffaa7f',
              'sphere_gap': 27,
              'stairs_colors': {}},
 'black_lence': {'slot_start': '#ffffff', 'slot_end': '#6f6f6f', 'globe_color': '#000000', 'globe_texture': '', 'globe_transparency': 40, 'slot_transparency': 75, 'stairs_transparency': 75, 'sphere_transparency': 0, 'font_color': 'white', 'stairs_color': '#000000', 'sphere_color': '#000000', 'sphere_gap': 27, 'stairs_colors': {}},
 'blue_badge': {'slot_start': '#00007f', 'slot_end': '#22009d', 'globe_color': '#0000ff', 'globe_texture': '', 'globe_transparency': 0, 'slot_transparency': 0, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'white', 'stairs_color': '#190012', 'sphere_color': '#00007f', 'sphere_gap': 36, 'stairs_colors': {}},
 'cyanslight': {'slot_start': '#000000', 'slot_end': '#0d0d0d', 'globe_color': '#00557f', 'globe_texture': '', 'globe_transparency': 13, 'slot_transparency': 78, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'white', 'stairs_color': '#000000', 'sphere_color': '#00557f', 'sphere_gap': 36, 'stairs_colors': {}},
 'picopi': {'slot_start': '#323232', 'slot_end': '#000000', 'globe_color': '#55007f', 'globe_texture': '', 'globe_transparency': 13, 'slot_transparency': 0, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'dark', 'stairs_color': '#000000', 'sphere_color': '#aaaaff', 'sphere_gap': 36, 'stairs_colors': {}},
 'purple_ink': {'slot_start': '#38bdf8', 'slot_end': '#7c3aed', 'globe_color': '#5500ff', 'globe_texture': '', 'globe_transparency': 15, 'slot_transparency': 9, 'stairs_transparency': 57, 'sphere_transparency': 0, 'font_color': 'dark', 'stairs_color': '#55ffff', 'sphere_color': '#ffffff', 'sphere_gap': 32, 'stairs_colors': {}},
 'purple_jet': {'slot_start': '#000000', 'slot_end': '#27133b', 'globe_color': '#580fe1', 'globe_texture': '', 'globe_transparency': 8, 'slot_transparency': 0, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'white', 'stairs_color': '#190012', 'sphere_color': '#250039', 'sphere_gap': 36, 'stairs_colors': {}},
 'red_coat': {'slot_start': '#681f07', 'slot_end': '#5e1712', 'globe_color': '#aa5500', 'globe_texture': '', 'globe_transparency': 10, 'slot_transparency': 0, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'dark', 'stairs_color': '#550000', 'sphere_color': '#ff557f', 'sphere_gap': 36, 'stairs_colors': {}},
 'transparencis': {'slot_start': '#000000', 'slot_end': '#ffffff', 'globe_color': '#ffffff', 'globe_texture': '', 'globe_transparency': 100, 'slot_transparency': 48, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'white', 'stairs_color': '#ffffff', 'sphere_color': '#000000', 'sphere_gap': 36, 'stairs_colors': {}},
 'twisted_pie': {'slot_start': '#ff0000', 'slot_end': '#000000', 'globe_color': '#ff00ff', 'globe_texture': '', 'globe_transparency': 8, 'slot_transparency': 0, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'white', 'stairs_color': '#190012', 'sphere_color': '#410020', 'sphere_gap': 36, 'stairs_colors': {}},
 'yo_yo_yellow': {'slot_start': '#000000', 'slot_end': '#35351a', 'globe_color': '#ffff00', 'globe_texture': '', 'globe_transparency': 11, 'slot_transparency': 0, 'stairs_transparency': 0, 'sphere_transparency': 0, 'font_color': 'dark', 'stairs_color': '#301e01', 'sphere_color': '#ffaa7f', 'sphere_gap': 36, 'stairs_colors': {}},
 'custom': {'slot_start': '#00007f',
            'slot_end': '#5c57ff',
            'globe_color': '#550000',
            'globe_texture': '',
            'globe_transparency': 28,
            'slot_transparency': 0,
            'stairs_transparency': 0,
            'sphere_transparency': 0,
            'font_color': 'white',
            'stairs_color': '#f59e0b',
            'sphere_color': '#191a2d',
            'sphere_gap': 25,
            'stairs_colors': {}}}


# The Pingpong look before it was replaced. A saved Pingpong that still matches it (nobody
# changed it) is upgraded to the new look; one the user changed is left alone.
_OLD_CYAN = {'slot_start': '#000000', 'slot_end': '#0d0d0d', 'globe_color': '#00557f',
             'globe_transparency': 13, 'slot_transparency': 78, 'stairs_transparency': 0,
             'sphere_transparency': 0, 'font_color': 'dark', 'sphere_color': '#00557f'}
# Green Ball before its font turned white: a saved Green Ball that still matches it (nobody
# changed it) gets the white font; one the user changed is left alone.
_OLD_GREEN = {'slot_start': '#555500', 'slot_end': '#ffff00', 'globe_color': '#555500',
              'globe_transparency': 0, 'slot_transparency': 51, 'stairs_transparency': 0,
              'sphere_transparency': 0, 'font_color': 'dark', 'sphere_color': '#555500'}


_OLD_PINGPONG = {'slot_start': '#38bdf8', 'slot_end': '#7c3aed', 'globe_color': '#5500ff',
                 'globe_texture': '', 'globe_transparency': 15, 'slot_transparency': 9,
                 'stairs_transparency': 57, 'sphere_transparency': 0, 'font_color': 'dark',
                 'stairs_color': '#55ffff', 'sphere_color': '#ffffff', 'sphere_gap': 32,
                 'stairs_colors': {}}


def _is_old_pingpong(e):
    return all(e.get(k) == v for k, v in _OLD_PINGPONG.items())


# The built-in "Days" theme (a .cktheme kept inside the program).
_DAYS = (
    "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"
)


def days_look():
    folder = os.path.join(CONFIG_DIR, "days")
    try:
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(_DAYS))) as z:
            look = json.loads(z.read("data.json"))
            os.makedirs(folder, exist_ok=True)
            for e in look["globe_schedule"]:
                path = os.path.join(folder, os.path.basename(e[1]))
                if not os.path.isfile(path):
                    with open(path, "wb") as f:
                        f.write(z.read(e[1]))
                e[1] = path
    except (OSError, ValueError, KeyError):
        return {}
    look.pop("name", None)
    return look


def baked_look(tid):
    d = json.loads(json.dumps(BAKED_LOOKS.get(tid, BAKED_LOOKS["default"])))
    if tid == "aqua_hue":
        d.update(days_look())
    d.setdefault("sphere_texture", "")
    d.setdefault("sphere_spotlight", True)
    return d


def clean_appearance(e):
    out = factory_appearance()
    out["globe_schedule"] = clean_schedule(e.get("globe_schedule"))
    for k in ("slot_start", "slot_end", "globe_color", "sphere_color"):
        if isinstance(e.get(k), str) and QColor(e[k]).isValid():
            out[k] = e[k]
    if isinstance(e.get("globe_texture"), str):
        out["globe_texture"] = e["globe_texture"]
    if isinstance(e.get("sphere_texture"), str):
        out["sphere_texture"] = e["sphere_texture"]
    if isinstance(e.get("sphere_spotlight"), bool):
        out["sphere_spotlight"] = e["sphere_spotlight"]
    if isinstance(e.get("globe_transparency"), (int, float)):
        out["globe_transparency"] = max(0, min(100, int(e["globe_transparency"])))
    for k in ("slot_transparency", "stairs_transparency", "sphere_transparency"):
        if isinstance(e.get(k), (int, float)):
            out[k] = max(0, min(100, int(e[k])))
    if e.get("font_color") in ("white", "dark"):
        out["font_color"] = e["font_color"]
    if isinstance(e.get("stairs_color"), str) and QColor(e["stairs_color"]).isValid():
        out["stairs_color"] = e["stairs_color"]
    if isinstance(e.get("sphere_gap"), (int, float)):
        out["sphere_gap"] = max(SPHERE_GAP_MIN, min(SPHERE_GAP_MAX, int(e["sphere_gap"])))
    if isinstance(e.get("stairs_colors"), dict):
        out["stairs_colors"] = {str(k): str(v) for k, v in e["stairs_colors"].items()
                                if QColor(str(v)).isValid()}
    return out


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return clean_config(data if isinstance(data, dict) else {})


def clean_config(data):
    """A config from any dict (the config file or an imported settings file): bad values dropped."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        if isinstance(data.get("actions"), list):
            cfg["actions"] = [clean_action(a) for a in data["actions"] if isinstance(a, dict)]
        if isinstance(data.get("recorded"), list):
            cfg["recorded"] = [clean_action(a) for a in data["recorded"] if isinstance(a, dict)]
        for k in ("hold_ms", "stairs_rest_ms", "stairs_slot", "size_mouse", "size_touchpad", "inner_mouse", "inner_touchpad", "middle_hold_ms", "stay_x", "stay_y"):
            if isinstance(data.get(k), int):
                cfg[k] = data[k]
        if isinstance(data.get("profile"), str) and data["profile"].strip():
            cfg["profile"] = data["profile"].strip()
        if isinstance(data.get("toggle_key"), str):
            cfg["toggle_key"] = data["toggle_key"]
        if isinstance(data.get("follow_system_font"), bool):
            cfg["follow_system_font"] = data["follow_system_font"]
        if isinstance(data.get("stay_on_screen"), bool):
            cfg["stay_on_screen"] = data["stay_on_screen"]
        if isinstance(data.get("ui_dark"), bool):
            cfg["ui_dark"] = data["ui_dark"]
        if isinstance(data.get("chord_toggle"), bool):
            cfg["chord_toggle"] = data["chord_toggle"]
        if isinstance(data.get("middle_hold"), bool):
            cfg["middle_hold"] = data["middle_hold"]
        if isinstance(data.get("activation_button"), int) and \
                (data["activation_button"] in (2, 3) or data["activation_button"] >= 8
                 or (data["activation_button"] == 0 and cfg["stay_on_screen"])):
            cfg["activation_button"] = data["activation_button"]
        if cfg["activation_button"] == 2:
            cfg["middle_hold"] = False      # the middle button cannot do both jobs
            cfg["chord_toggle"] = False     # a touchpad reads Left+Right as a middle press
        if isinstance(data.get("toggle_button"), int) and data["toggle_button"] >= 8 and \
                data["toggle_button"] != cfg["activation_button"]:
            cfg["toggle_button"] = data["toggle_button"]
        if data.get("pointer_mode") in ("auto", "mouse", "touchpad"):
            cfg["pointer_mode"] = data["pointer_mode"]
        for k in ("slot_start", "slot_end", "globe_color", "sphere_color"):
            if isinstance(data.get(k), str) and QColor(data[k]).isValid():
                cfg[k] = data[k]
        if isinstance(data.get("theme"), str) and \
                (data["theme"] == "custom" or data["theme"] in dict(THEME_LIST + USER_THEME_LIST)):
            cfg["theme"] = data["theme"]
        if isinstance(data.get("theme_file"), str):
            cfg["theme_file"] = data["theme_file"]
        cfg["globe_schedule"] = clean_schedule(data.get("globe_schedule"))
        if isinstance(data.get("globe_texture"), str):
            cfg["globe_texture"] = data["globe_texture"]
        if isinstance(data.get("sphere_texture"), str):
            cfg["sphere_texture"] = data["sphere_texture"]
        if isinstance(data.get("globe_transparency"), (int, float)):
            cfg["globe_transparency"] = max(0, min(100, int(data["globe_transparency"])))
        if isinstance(data.get("sphere_gap"), (int, float)):
            cfg["sphere_gap"] = max(SPHERE_GAP_MIN, min(SPHERE_GAP_MAX, int(data["sphere_gap"])))
        if isinstance(data.get("stairs_colors"), dict):
            cfg["stairs_colors"] = {str(k): str(v) for k, v in data["stairs_colors"].items()
                                    if QColor(str(v)).isValid()}
        ap = clean_appearance(data)
        for k in EXTRA_LOOK_KEYS:
            if k in data:
                cfg[k] = ap[k]
        if isinstance(data.get("theme_settings"), dict):
            cfg["theme_settings"] = {tid: clean_appearance(e) for tid, e in data["theme_settings"].items()
                                     if tid in THEME_IDS and isinstance(e, dict)}
        ts = cfg.get("theme_settings") or {}
        if "pingpong" in ts and _is_old_pingpong(ts["pingpong"]):
            ts["pingpong"] = clean_appearance(BAKED_LOOKS["pingpong"])
        if "cyanslight" in ts and all(ts["cyanslight"].get(k) == v for k, v in _OLD_CYAN.items()):
            ts["cyanslight"]["font_color"] = "white"      # its default font is white now
        if cfg.get("theme") == "cyanslight" and all(cfg.get(k) == v for k, v in _OLD_CYAN.items()):
            cfg["font_color"] = "white"
        if "green_ball" in ts and all(ts["green_ball"].get(k) == v for k, v in _OLD_GREEN.items()):
            ts["green_ball"]["font_color"] = "white"      # its default font is white now
        if cfg.get("theme") == "green_ball" and all(cfg.get(k) == v for k, v in _OLD_GREEN.items()):
            cfg["font_color"] = "white"
        if data.get("look_rev") != 1:        # saved before 0.45.2: Default's font is white now, once
            if "default" in ts:
                ts["default"]["font_color"] = "white"
            if cfg.get("theme") == "default":
                cfg["font_color"] = "white"
        if cfg.get("theme") == "pingpong" and _is_old_pingpong(cfg):
            cfg.update(clean_appearance(BAKED_LOOKS["pingpong"]))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return cfg


def read_theme_file(path):
    """A theme file (.json): a look to load as the Custom theme.
    Keys (all optional, at least one needed): name, slot_start, slot_end, globe_color,
    globe_transparency, sphere_color, sphere_gap, stairs_color (one colour for every stairs
    switch), texture_png (a picture, base64). Returns (look, QImage or None, name)."""
    import base64
    data = read_package(path)
    if not isinstance(data, dict):
        raise ValueError("not a theme file")
    known = set(APPEAR_KEYS) | {"stairs_color", "texture_png", "sphere_texture_png"}
    if not any(k in data for k in known):
        raise ValueError("not a theme file")
    look = clean_appearance(data)
    look["globe_texture"] = ""
    look["sphere_texture"] = ""

    def _img(key):
        im = None
        if isinstance(data.get(key), str):
            try:
                im = QImage.fromData(base64.b64decode(data[key]))
            except Exception:
                im = None
            if im is not None and im.isNull():
                im = None
        return im
    img = _img("texture_png")
    simg = _img("sphere_texture_png")
    name = data.get("name") if isinstance(data.get("name"), str) else ""
    return look, img, name.strip() or os.path.basename(path), simg


def theme_texture_path(tid):
    return os.path.join(CONFIG_DIR, "globe_texture.png" if tid == "default"
                        else "globe_texture_%s.png" % tid)


def sphere_texture_path(tid):
    return os.path.join(CONFIG_DIR, "sphere_texture.png" if tid == "default"
                        else "sphere_texture_%s.png" % tid)


def write_package(path, data):
    """Plain JSON, or a zip (data.json + pictures) when there are timed textures."""
    looks = [data] + list((data.get("theme_settings") or {}).values())
    if not any(d.get("globe_schedule") for d in looks):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return
    data = json.loads(json.dumps(data))
    names = {}
    for d in [data] + list((data.get("theme_settings") or {}).values()):
        d["globe_schedule"] = [[m, names.setdefault(p, "img/%d%s" % (len(names) + 1, pic_ext(p))), *tail]
                               for m, p, *tail in clean_schedule(d.get("globe_schedule"))]
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_STORED) as z:
        z.writestr("data.json", json.dumps(data, ensure_ascii=False))
        for src, name in names.items():
            if not os.path.isfile(src):
                continue
            z.write(src, name)
    os.replace(path + ".tmp", path)


def read_package(path):
    """Reads either form; a zip's pictures are unpacked under new names into the config folder."""
    if not zipfile.is_zipfile(path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):                   # plain files cannot point at pictures
            for d in [data] + list((data.get("theme_settings") or {}).values()):
                d.pop("globe_schedule", None)
        return data
    try:
        with zipfile.ZipFile(path) as z:
            data = json.loads(z.read("data.json").decode("utf-8"))
            os.makedirs(sched_dir(), exist_ok=True)
            looks = [data] + list((data.get("theme_settings") or {}).values())
            for d in looks:
                sch = clean_schedule(d.get("globe_schedule"))
                if not sch:
                    continue
                folder, inside, new = new_folder(), set(z.namelist()), []
                for k, e in enumerate(sch):
                    path = os.path.join(folder, "%d%s" % (k + 1, pic_ext(e[1])))
                    if e[1] in inside:                # a missing picture keeps its number
                        with open(path, "wb") as f:
                            f.write(z.read(e[1]))
                    new.append([sch[0][0], path, e[2] if len(e) > 2 else None, False])
                d["globe_schedule"] = new
        return data
    except (zipfile.BadZipFile, KeyError, AttributeError) as ex:
        raise ValueError(str(ex))


def prune_schedule_images(cfg):
    """Start-up: renumbers theme folders, then removes unused pictures."""
    used, origs = set(), set()
    for d in [cfg] + list((cfg.get("theme_settings") or {}).values()):
        s = clean_schedule(d.get("globe_schedule"))
        if not s:
            continue
        folder = os.path.dirname(s[0][1])
        if os.path.dirname(folder) == sched_dir() and os.path.isdir(folder):
            d["globe_schedule"] = s
            used.add(folder)
            origs.update(v[0] for v in src_map(folder).values() if v[0])
        else:
            used.update(e[1] for e in s)
    for root, keep in ((sched_dir(), used), (os.path.join(CONFIG_DIR, "originals"), origs)):
        try:
            for n in os.listdir(root):
                p = os.path.join(root, n)
                if p not in keep:
                    shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        except OSError:
            pass


def export_data(cfg):
    """The settings as one portable dict: textures and saved profiles travel inside it."""
    import base64
    data = json.loads(json.dumps(cfg))
    tex = {}
    stex = {}
    ts = data.get("theme_settings", {})
    for tid, e in ts.items():
        pth = e.get("globe_texture")
        if pth and os.path.isfile(pth):
            with open(pth, "rb") as f:
                tex[tid] = base64.b64encode(f.read()).decode("ascii")
        e["globe_texture"] = ""
        spth = e.get("sphere_texture")
        if spth and os.path.isfile(spth):
            with open(spth, "rb") as f:
                stex[tid] = base64.b64encode(f.read()).decode("ascii")
        e["sphere_texture"] = ""
    data["globe_texture"] = ""
    data["sphere_texture"] = ""
    data["textures"] = tex
    data["sphere_textures"] = stex
    profs = {}
    for n in list_profiles():
        if n != DEFAULT_PROFILE:
            a = load_profile(n)
            if a is not None:
                profs[n] = a
    data["profiles"] = profs
    return data


def import_data(data):
    """Turns an exported dict back into a config; writes its textures and profiles to disk."""
    import base64
    cfg = clean_config(data)
    ts = cfg.setdefault("theme_settings", {})
    tex = data.get("textures") if isinstance(data.get("textures"), dict) else {}
    os.makedirs(CONFIG_DIR, exist_ok=True)
    for tid, b64 in tex.items():
        if tid not in THEME_IDS or not isinstance(b64, str):
            continue
        try:
            img = QImage.fromData(base64.b64decode(b64))
        except Exception:
            continue
        if img.isNull():
            continue
        pth = theme_texture_path(tid)
        if img.save(pth, "PNG"):
            ts.setdefault(tid, factory_appearance())["globe_texture"] = pth
    stex_in = data.get("sphere_textures") if isinstance(data.get("sphere_textures"), dict) else {}
    for tid, b64 in stex_in.items():
        if tid not in THEME_IDS or not isinstance(b64, str):
            continue
        try:
            img = QImage.fromData(base64.b64decode(b64))
        except Exception:
            continue
        if img.isNull():
            continue
        pth = sphere_texture_path(tid)
        if img.save(pth, "PNG"):
            ts.setdefault(tid, factory_appearance())["sphere_texture"] = pth
    act = cfg.get("theme", "default")
    if act in ts:                                   # top-level look = the active theme's look
        for k in APPEAR_KEYS:
            cfg[k] = json.loads(json.dumps(ts[act][k]))
    elif not tex:
        cfg["globe_texture"] = cfg["globe_texture"] if os.path.isfile(cfg["globe_texture"]) else ""
    if act not in ts and not stex_in:
        cfg["sphere_texture"] = cfg["sphere_texture"] if os.path.isfile(cfg["sphere_texture"]) else ""
    if isinstance(data.get("profiles"), dict):
        for n, a in data["profiles"].items():
            if isinstance(n, str) and n.strip() and n.strip().lower() != DEFAULT_PROFILE.lower() \
                    and isinstance(a, list):
                save_profile(n.strip(), [clean_action(x) for x in a if isinstance(x, dict)])
    _tex_cache.clear()
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CONFIG_PATH)


def action_tuple(a):
    if a.get("clip"):
        return ((a["label"].strip() or "Clipboard"), "clip:1")
    if a.get("type") == "click" and isinstance(a.get("click"), dict) and \
            not a.get("cmd", "").strip() and not a.get("keys", "").strip():
        return ((a["label"].strip() or "Click"), "click:" + json.dumps(a["click"]))
    if a.get("cmd", "").strip() and (a["type"] == "cmd" or not a.get("keys", "").strip()):
        return ((a["label"].strip() or "Command"), "cmd:" + a["cmd"].strip())
    if not a.get("keys", "").strip() and a.get("label", "").strip():
        return (a["label"].strip(), "none:")             # a named slot that does nothing
    label = a["label"].strip() or auto_label(a)
    return (label, [k.strip() for k in a["keys"].split("+") if k.strip()])


def apply_config(cfg):
    """Pushes a config into the running app (no restart needed)."""
    global ACTIONS, PAGES, HOLD_MS, DWELL_MS, STYLE, SIZE_MOUSE, SIZE_TOUCH, POINTER_MODE, STAIRS_RANK
    global INNER_MOUSE, INNER_TOUCH, ACT_BUTTON, STAY_ON, STAY_POS
    STAY_ON = bool(cfg.get("stay_on_screen", False))
    STAY_POS = (int(cfg.get("stay_x", -1)), int(cfg.get("stay_y", -1)))
    HOLD_MS = max(80, min(1000, int(cfg["hold_ms"])))
    DWELL_MS = max(0, min(1000, int(cfg["stairs_rest_ms"])))
    SIZE_MOUSE = max(30, min(300, int(cfg.get("size_mouse", 100))))
    SIZE_TOUCH = max(30, min(300, int(cfg.get("size_touchpad", 125))))
    INNER_MOUSE = max(0, min(INNER_MAX, int(cfg.get("inner_mouse", 0))))
    INNER_TOUCH = max(0, min(INNER_MAX, int(cfg.get("inner_touchpad", 0))))
    POINTER_MODE = cfg.get("pointer_mode", "auto")
    ACT_BUTTON = cfg.get("activation_button", 3) or (0 if STAY_ON else 3)   # 0 = null
    STAIRS_RANK = max(1, min(RING, int(cfg.get("stairs_slot", 1)))) - 1
    ACTIONS = build_tuples(cfg["actions"])
    PAGES = build_pages(ACTIONS)
    STYLE = Style(cfg)
    _label_cache.clear()


# ------------------------------------------------------- key recording
_SPECIAL = {
    Qt.Key.Key_Escape: "Escape", Qt.Key.Key_Return: "Return", Qt.Key.Key_Enter: "Return",
    Qt.Key.Key_Tab: "Tab", Qt.Key.Key_Backtab: "Tab", Qt.Key.Key_Backspace: "BackSpace",
    Qt.Key.Key_Delete: "Delete", Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Home: "Home",
    Qt.Key.Key_End: "End", Qt.Key.Key_PageUp: "Prior", Qt.Key.Key_PageDown: "Next",
    Qt.Key.Key_Left: "Left", Qt.Key.Key_Right: "Right", Qt.Key.Key_Up: "Up", Qt.Key.Key_Down: "Down",
    Qt.Key.Key_Space: "space", Qt.Key.Key_Print: "Print", Qt.Key.Key_Pause: "Pause",
    Qt.Key.Key_CapsLock: "Caps_Lock", Qt.Key.Key_NumLock: "Num_Lock",
    Qt.Key.Key_ScrollLock: "Scroll_Lock", Qt.Key.Key_Menu: "Menu",
}
_PUNCT = {"-": "minus", "=": "equal", "[": "bracketleft", "]": "bracketright",
          ";": "semicolon", "'": "apostrophe", ",": "comma", ".": "period",
          "/": "slash", "\\": "backslash", "`": "grave"}
# With Shift held Qt reports the shifted character ("+" for Shift+=), but X knows it as "plus".
_SHIFTED = {"+": "plus", "!": "exclam", "@": "at", "#": "numbersign", "$": "dollar",
            "%": "percent", "^": "asciicircum", "&": "ampersand", "*": "asterisk",
            "(": "parenleft", ")": "parenright", "_": "underscore", "{": "braceleft",
            "}": "braceright", ":": "colon", "\"": "quotedbl", "<": "less", ">": "greater",
            "?": "question", "~": "asciitilde", "|": "bar"}
_MODS_ONLY = (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta,
              Qt.Key.Key_AltGr, Qt.Key.Key_Super_L, Qt.Key.Key_Super_R)


def keysyms_from_event(ev):
    """Qt key event -> list of X keysym names, or None for a bare modifier."""
    k = ev.key()
    if k in _MODS_ONLY:
        return None
    if k in _SPECIAL:
        base = _SPECIAL[k]
    elif Qt.Key.Key_F1 <= k <= Qt.Key.Key_F35:
        base = "F%d" % (k - Qt.Key.Key_F1 + 1)
    elif 32 < k < 127:
        ch = chr(k).lower()
        base = _PUNCT.get(ch, _SHIFTED.get(ch, ch))
    else:
        return None
    mods = []
    m = ev.modifiers()
    if m & Qt.KeyboardModifier.ControlModifier:
        mods.append("Control_L")
    if m & Qt.KeyboardModifier.AltModifier:
        mods.append("Alt_L")
    if m & Qt.KeyboardModifier.ShiftModifier:
        mods.append("Shift_L")
    if m & Qt.KeyboardModifier.MetaModifier:
        mods.append("Super_L")
    return mods + [base]


# ---------------------------------------------------------- settings window
class ColorCircle(QPushButton):
    """A round colour swatch. Clicking opens a colour picker."""
    changed = pyqtSignal()

    def __init__(self, color, title="Pick a colour"):
        super().__init__()
        self.title = title
        self.color = QColor(color)
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self.pick)
        self.paint_style()

    def set_color(self, color):
        self.color = QColor(color)
        self.paint_style()

    def paint_style(self):
        self.setObjectName("colorCircle")
        self.setStyleSheet("QPushButton#colorCircle { background:%s; border:2px solid #888; "
                           "border-radius:17px; }" % self.color.name())

    def pick(self):
        c = QColorDialog.getColor(self.color, self.window(), self.title)
        if c.isValid():
            self.color = c
            self.paint_style()
            self.changed.emit()


class _Swatch:
    """Holds one stairs colour; the visible StairsPicker edits whichever stairs it shows."""
    def __init__(self, color):
        self.color = QColor(color)


class StairsPicker(QWidget):
    """The whole Stairs-colour control as one small block of fixed size:

            \u25b2
            \u25cf 4          colour circle + the number of the stairs shown
            \u25bc

    The arrows, or the mouse wheel over the block, step through the stairs one by one, so
    the settings window never gets bigger however many stairs there are."""
    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.items = []                   # [(label, _Swatch)]
        self.idx = 0
        self.up, self.down = QToolButton(), QToolButton()
        for b, arrow, tip in ((self.up, Qt.ArrowType.UpArrow, "Previous stairs"),
                              (self.down, Qt.ArrowType.DownArrow, "Next stairs")):
            b.setArrowType(arrow)
            b.setAutoRaise(True)
            b.setFixedSize(34, 18)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(350)
            b.setAutoRepeatInterval(120)
        self.up.clicked.connect(lambda: self.step(-1))
        self.down.clicked.connect(lambda: self.step(1))
        self.cc = ColorCircle("#808080", "Stairs colour")
        self.cc.changed.connect(self.circle_changed)
        self.num = QLabel("-")
        self.num.setMinimumWidth(28)
        f = self.num.font()
        f.setBold(True)
        self.num.setFont(f)
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(6)
        g.setVerticalSpacing(1)
        g.addWidget(self.up, 0, 0)
        g.addWidget(self.cc, 1, 0)
        g.addWidget(self.num, 1, 1)
        g.addWidget(self.down, 2, 0)
        self.setFixedSize(34 + 6 + 30, 18 + 34 + 18 + 2)
        self.show_current()

    def set_items(self, items):
        self.items = list(items)
        self.idx = max(0, min(self.idx, len(self.items) - 1))
        self.show_current()

    def show_current(self):
        n = len(self.items)
        self.cc.setEnabled(n > 0)
        self.up.setEnabled(n > 0 and self.idx > 0)
        self.down.setEnabled(n > 0 and self.idx < n - 1)
        if n:
            lb, sw = self.items[self.idx]
            self.cc.set_color(sw.color)
            self.cc.title = "Stairs colour " + lb
            self.num.setText("".join(ch for ch in lb if ch.isdigit()) or lb)
            self.setToolTip("%s  (%d of %d). The arrows or the mouse wheel switch stairs."
                            % (lb, self.idx + 1, n))
        else:
            self.cc.set_color("#808080")
            self.num.setText("-")
            self.setToolTip("Stairs appear when you have more than 6 slots.")

    def step(self, d):
        if not self.items:
            return
        i = max(0, min(len(self.items) - 1, self.idx + d))
        if i != self.idx:
            self.idx = i
            self.show_current()

    def circle_changed(self):
        if self.items:
            self.items[self.idx][1].color = QColor(self.cc.color)
        self.changed.emit()

    def wheelEvent(self, ev):
        dy = ev.angleDelta().y()
        if dy:
            self.step(-1 if dy > 0 else 1)        # wheel down = the next stairs
        ev.accept()


class TextureCircle(QPushButton):
    """Round button like the colour circles; shows the chosen globe texture (or a plain disc)."""

    def __init__(self, pm=None):
        super().__init__()
        self.pm = pm
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to choose a picture for the globe")

    def set_pixmap(self, pm):
        self.pm = pm
        self.update()

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(2, 2, 30, 30)
        path = QPainterPath()
        path.addEllipse(rect)
        if self.pm is not None:
            qp.setClipPath(path)
            qp.drawPixmap(rect, self.pm, QRectF(self.pm.rect()))
            qp.setClipping(False)
        else:
            qp.fillPath(path, QColor("#d4d7de"))
            qp.setPen(QPen(QColor("#777"), 2))
            qp.drawLine(QPointF(17, 11), QPointF(17, 23))
            qp.drawLine(QPointF(11, 17), QPointF(23, 17))
        qp.setBrush(Qt.BrushStyle.NoBrush)
        qp.setPen(QPen(QColor("#888"), 2))
        qp.drawEllipse(rect)
        qp.end()


class CropCanvas(QWidget):
    """Shows a picture with a circular crop overlay. Drag inside the circle to move it,
    drag its edge (or use the mouse wheel) to resize it."""

    def __init__(self, aspect=1.0):
        super().__init__()
        self.aspect = float(aspect)                 # 1 = circle, 1.5 = oval (width : height)
        self.setMinimumSize(480, 380)
        self.setMouseTracking(True)
        self.img = None
        self.cx = self.cy = self.r = 0.0
        self.drag = None
        self.grab_dx = self.grab_dy = 0.0
        self._disp = None
        self._disp_key = None

    def set_image(self, img):
        self.img = img
        self.r = min(img.width() / 2.0, img.height() * self.aspect / 2.0)   # r = half the width
        self.cx = img.width() / 2.0
        self.cy = img.height() / 2.0
        self._disp = None
        self.update()

    def has_image(self):
        return self.img is not None

    def _fit(self):
        W, H = self.width() - 20, self.height() - 20
        s = min(W / float(self.img.width()), H / float(self.img.height()))
        dw, dh = self.img.width() * s, self.img.height() * s
        return s, (self.width() - dw) / 2.0, (self.height() - dh) / 2.0

    def _clamp(self):
        w, h = self.img.width(), self.img.height()
        self.r = max(16.0, min(self.r, min(w / 2.0, h * self.aspect / 2.0)))
        ry = self.r / self.aspect
        self.cx = max(self.r, min(self.cx, w - self.r))
        self.cy = max(ry, min(self.cy, h - ry))

    def _to_img(self, pos):
        s, ox, oy = self._fit()
        return (pos.x() - ox) / s, (pos.y() - oy) / s

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        qp.fillRect(self.rect(), QColor(38, 40, 46))
        if self.img is None:
            qp.setPen(QColor(170, 175, 185))
            qp.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Press \u201cLoad image\u201d to choose a picture")
            qp.end()
            return
        s, ox, oy = self._fit()
        key = (round(s, 4), self.width(), self.height())
        if self._disp is None or self._disp_key != key:
            self._disp = QPixmap.fromImage(self.img).scaled(
                int(self.img.width() * s), int(self.img.height() * s),
                Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self._disp_key = key
        dr = QRectF(ox, oy, self.img.width() * s, self.img.height() * s)
        qp.drawPixmap(dr.topLeft(), self._disp)
        ry = self.r / self.aspect
        circ = QRectF(ox + (self.cx - self.r) * s, oy + (self.cy - ry) * s,
                      2 * self.r * s, 2 * ry * s)
        dim = QPainterPath()
        dim.addRect(dr)
        hole = QPainterPath()
        hole.addEllipse(circ)
        qp.fillPath(dim.subtracted(hole), QColor(0, 0, 0, 150))
        qp.setBrush(Qt.BrushStyle.NoBrush)
        qp.setPen(QPen(QColor(255, 255, 255), 2))
        qp.drawEllipse(circ)
        qp.setPen(QPen(QColor(0, 0, 0, 120), 1))
        qp.drawEllipse(circ.adjusted(-1.5, -1.5, 1.5, 1.5))
        k = math.radians(45)                           # resize grip
        gp = QPointF(circ.center().x() + math.cos(k) * circ.width() / 2,
                     circ.center().y() + math.sin(k) * circ.height() / 2)
        qp.setBrush(QColor(255, 255, 255))
        qp.setPen(QPen(QColor(0, 0, 0, 160), 1))
        qp.drawEllipse(gp, 5, 5)
        qp.end()

    def _hit(self, pos):
        s, ox, oy = self._fit()
        ix, iy = self._to_img(pos)
        d = math.hypot(ix - self.cx, (iy - self.cy) * self.aspect) * s
        rs = self.r * s
        if abs(d - rs) <= 10:
            return "resize"
        if d < rs:
            return "move"
        return None

    def mousePressEvent(self, ev):
        if self.img is None or ev.button() != Qt.MouseButton.LeftButton:
            return
        self.drag = self._hit(_pos(ev))
        if self.drag == "move":
            ix, iy = self._to_img(_pos(ev))
            self.grab_dx, self.grab_dy = self.cx - ix, self.cy - iy

    def mouseMoveEvent(self, ev):
        if self.img is None:
            return
        if self.drag is None:
            h = self._hit(_pos(ev))
            self.setCursor({"resize": Qt.CursorShape.SizeFDiagCursor, "move": Qt.CursorShape.SizeAllCursor}.get(h, Qt.CursorShape.ArrowCursor))
            return
        ix, iy = self._to_img(_pos(ev))
        if self.drag == "move":
            self.cx, self.cy = ix + self.grab_dx, iy + self.grab_dy
        else:
            self.r = math.hypot(ix - self.cx, (iy - self.cy) * self.aspect)
        self._clamp()
        self.update()

    def mouseReleaseEvent(self, ev):
        self.drag = None

    def wheelEvent(self, ev):
        if self.img is None:
            return
        self.r *= 1.06 if ev.angleDelta().y() > 0 else 1 / 1.06
        self._clamp()
        self.update()

    def crop(self):
        """The circle's square as a TEX_SIZE image with transparent corners (globe), or the
        oval's rectangle as a small SPH_TEX_W x SPH_TEX_H picture (sphere)."""
        if self.aspect != 1.0:
            ry = self.r / self.aspect
            part = self.img.copy(int(round(self.cx - self.r)), int(round(self.cy - ry)),
                                 int(round(2 * self.r)), int(round(2 * ry)))
            return part.scaled(SPH_TEX_W, SPH_TEX_H, Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_ARGB32)
        side = int(round(2 * self.r))
        sq = self.img.copy(int(round(self.cx - self.r)), int(round(self.cy - self.r)), side, side)
        sq = sq.scaled(TEX_SIZE, TEX_SIZE, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        out = QImage(TEX_SIZE, TEX_SIZE, QImage.Format.Format_ARGB32)
        out.fill(Qt.GlobalColor.transparent)
        qp = QPainter(out)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, TEX_SIZE, TEX_SIZE))
        qp.setClipPath(clip)
        qp.drawImage(0, 0, sq)
        qp.end()
        return out


class TextureDialog(QDialog):
    """Globe texture window: Load image, a circular crop overlay, OK."""

    def __init__(self, parent, existing=None, title="Globe texture", aspect=1.0):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.result_image = None
        self.removed = False
        self.btn_load = QPushButton("Load image")
        self.btn_load.clicked.connect(self.load_image)
        self.lb_file = QLabel("")
        self.lb_file.setStyleSheet("color:#888;")
        self.canvas = CropCanvas(aspect)
        hint = QLabel("Drag inside the %s to move it, drag its edge or scroll to resize." %
                      ("circle" if aspect == 1.0 else "oval"))
        hint.setStyleSheet("color:#888;")
        self.btn_remove = QPushButton("Remove texture")
        self.btn_remove.clicked.connect(self.remove_texture)
        self.btn_ok = QPushButton("OK")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.ok)
        top = QHBoxLayout()
        top.addWidget(self.btn_load)
        top.addWidget(self.lb_file, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(hint, 1)
        bottom.addWidget(self.btn_remove)
        bottom.addWidget(self.btn_ok)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.canvas, 1)
        lay.addLayout(bottom)
        self.had_texture = existing is not None
        if existing is not None:
            self.canvas.set_image(existing)
            self.lb_file.setText("Current texture")
        self.sync()

    def sync(self):
        self.btn_ok.setEnabled(self.canvas.has_image())
        self.btn_remove.setEnabled(self.had_texture or self.canvas.has_image())

    def load_image(self):
        start = os.path.expanduser("~/Pictures")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(
            self, "Load image", start,
            "Images (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff);;All files (*)")
        if not path:
            return
        rd = QImageReader(path)
        rd.setAutoTransform(True)
        img = rd.read()
        if img.isNull():
            QMessageBox.warning(self, "ClickersKey", "That file could not be opened as a picture.")
            return
        self.canvas.set_image(img.convertToFormat(QImage.Format.Format_ARGB32))
        self.lb_file.setText(os.path.basename(path))
        self.sync()

    def remove_texture(self):
        self.removed = True
        self.result_image = None
        self.accept()

    def ok(self):
        if self.canvas.has_image():
            self.result_image = self.canvas.crop()
            self.accept()


INFO_TEXT = ("The first time you set for picture 1 moves the whole theme. After that, each time "
             "a time you set only adds that picture there; other pictures keep their own times. "
             "Use \"Reset to auto\" to start again.")


class ScheduleDialog(TextureDialog):
    """Globe textures sharing 24 h. SL No picks one; Set time is when No. 1 starts."""

    def __init__(self, parent, entries):
        super().__init__(parent)
        self.start = entries[0][0] if entries else 9 * 60
        self.started = bool(entries and len(entries[0]) > 3 and entries[0][3])
        # one item per picture: [cropped file or None, new crop or None, original, geometry]
        self.items = []
        src = src_map(os.path.dirname(entries[0][1])) if entries else {}
        for e in entries:
            p = e[1]
            s = src.get(os.path.basename(p)) or [None, None]
            self.items.append([p, None, s[0], s[1], e[2] if len(e) > 2 else None])
        self.cur, self.view = 0, None
        self.btn_load.setText("Load texture")
        self.sp_no = QSpinBox()
        self.sp_no.setKeyboardTracking(False)
        self.sp_no.setRange(1, 99999999)
        self.sp_no.setFixedWidth(max(self.sp_no.sizeHint().width(),
                                     self.fontMetrics().horizontalAdvance("0" * 8) + 40))
        self.sp_time = QTimeEdit()
        self.sp_time.setLocale(QLocale.c())
        self.sp_time.setDisplayFormat("hh:mm:ss AP")
        self.sp_time.setFixedWidth(self.sp_time.sizeHint().width() + 8)
        self.shown = self.sp_time.time()
        self.ck_24 = QCheckBox("24H")
        self.ck_24.toggled.connect(self.set_24)
        self.ck_24.setChecked(not os.path.exists(ampm_flag()) and os.path.exists(ampm_flag() + "24"))
        top = self.layout().itemAt(0).layout()
        self.lb_file.hide()
        for w in (QLabel("SL No"), self.sp_no, QLabel("Set time"), self.sp_time, self.ck_24):
            top.addWidget(w)
        top.addStretch(1)
        W = __import__(QDialog.__module__, fromlist=["QToolButton"])
        info = W.QToolButton()
        info.setText("\u24d8")
        info.setAutoRaise(True)
        info.setToolTip(INFO_TEXT)
        info.clicked.connect(self.info)
        top.addWidget(info)
        self.btn_reset = QPushButton("Reset to auto")
        self.btn_reset.setAutoDefault(False)
        self.btn_reset.clicked.connect(self.reset_auto)
        bottom = self.layout().itemAt(2).layout()
        bottom.insertWidget(bottom.indexOf(self.btn_remove), self.btn_reset)
        self.btn_remove.setText("Remove this picture")
        self.sp_no.valueChanged.connect(self.go)
        self.show_entry(0)

    def set_24(self, on):
        self.sp_time.setDisplayFormat("HH:mm:ss" if on else "hh:mm:ss AP")
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            if on:
                open(ampm_flag() + "24", "w").close()
                if os.path.exists(ampm_flag()):
                    os.remove(ampm_flag())
            elif os.path.exists(ampm_flag() + "24"):
                os.remove(ampm_flag() + "24")
        except OSError:
            pass

    def show_time(self):
        pins = [it[4] for it in self.items] or [None]
        line = timeline(self.start, pins)
        pin = pins[self.cur] if self.cur < len(pins) else None
        if pin is not None:
            sec = pin % 86400
        else:
            sec = int(line[0] + self.cur * DAY / len(pins)) // 1000 % 86400 if self.cur < len(pins) else int(self.start * 60)
        self.sp_time.setTime(QTime(sec // 3600, sec // 60 % 60, sec % 60))
        self.shown = self.sp_time.time()

    def take_time(self):
        """Keeps an edited time."""
        t = self.sp_time.time()
        if self.cur >= len(self.items) or t == self.shown:
            return True
        sec = t.hour() * 3600 + t.minute() * 60 + t.second()
        if self.cur == 0 and not self.started:
            self.start = sec / 60
        else:
            order = max([it[4] // 86400 for it in self.items if it[4] is not None], default=0) + 1
            self.items[self.cur][4] = order * 86400 + sec
        self.started, self.shown = True, t
        return True

    def warn_lost(self):
        """OK still keeps the theme; this only says what will not be seen."""
        _, _, who = timeline(self.start, [it[4] for it in self.items])
        hidden = sorted(set(range(len(self.items))) - set(who))
        gone = [i for i, it in enumerate(self.items) if it[1] is None and not os.path.isfile(it[0])]
        text = []
        for title, lst in (("Never shown", hidden), ("File missing (blank globe)", gone)):
            if lst:
                text.append("%s: %d picture(s), No. %s" % (title, len(lst), ", ".join(
                    str(i + 1) for i in lst[:10]) + (" ..." if len(lst) > 10 else "")))
        if text:
            QMessageBox.warning(self, "ClickersKey", "Some pictures will not be seen.\n\n" + "\n".join(text))

    def reset_auto(self):
        self.items = [it for it in self.items if it[1] is not None or os.path.isfile(it[0])]
        for it in self.items:
            it[4] = None
        folder = os.path.dirname(self.items[0][0]) if self.items else ""
        if os.path.dirname(folder) == sched_dir():      # pictures put there by hand go last
            have = {it[0] for it in self.items}
            for name in sorted(os.listdir(folder), key=serial_key):
                p = os.path.join(folder, name)
                if p not in have and name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    self.items.append([p, None, None, None, None])
        self.started = False
        self.show_entry(max(0, min(self.cur, len(self.items) - 1)))

    def info(self):
        QMessageBox.information(self, "Set time", INFO_TEXT)

    def geometry_now(self):
        c = self.canvas
        return [c.cx, c.cy, c.r] if c.has_image() else None

    def store(self):
        g = self.geometry_now()
        if g and g != self.view and self.cur < len(self.items):
            self.items[self.cur][1] = self.canvas.crop()
            self.items[self.cur][3] = g
            self.view = g

    def show_entry(self, i):
        self.cur = i
        img, geo = QImage(), None
        if i < len(self.items):
            path, crop, orig, geo, _ = self.items[i]
            if orig and os.path.isfile(orig):
                img = read_picture(orig)
            else:
                img, geo = (crop if crop is not None else QImage(path)), None
        if img.isNull():
            self.canvas.img = None
        else:
            self.canvas.set_image(img.convertToFormat(QImage.Format.Format_ARGB32))
            if geo:
                self.canvas.cx, self.canvas.cy, self.canvas.r = geo
        self.canvas.update()
        self.view = self.geometry_now()
        self.sp_no.blockSignals(True)
        self.sp_no.setValue(i + 1)
        self.sp_no.blockSignals(False)
        self.show_time()
        self.sync()

    def sync(self):
        TextureDialog.sync(self)
        if hasattr(self, "sp_time"):
            n = len(self.items)
            self.sp_time.setEnabled(n > 1)
            self.btn_ok.setEnabled(n > 0)
            self.btn_remove.setEnabled(self.cur < n)

    def load_image(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Load texture", os.path.expanduser("~"),
            "Images (*.png *.jpg *.jpeg *.webp)")
        if not paths:
            return
        paths.sort(key=serial_key)
        W = __import__(QDialog.__module__, fromlist=["QProgressDialog"])
        bar = W.QProgressDialog("Loading pictures...", "Cancel", 0, len(paths), self)
        bar.setWindowModality(Qt.WindowModality.WindowModal)
        keep = os.path.join(CONFIG_DIR, "originals")
        os.makedirs(keep, exist_ok=True)
        tmp, got = new_folder(), []
        for k, p in enumerate(paths):
            bar.setValue(k)
            if bar.wasCanceled():
                return
            img = read_picture(p)
            if img.isNull():
                continue
            orig = os.path.join(keep, uuid.uuid4().hex + pic_ext(p))
            shutil.copyfile(p, orig)
            out = os.path.join(tmp, "%d%s" % (k + 1, pic_ext(p)))
            if save_pic(center_crop(img), out):
                got.append([out, None, orig, None, None])
        bar.setValue(len(paths))
        if not got:
            QMessageBox.warning(self, "ClickersKey", "No picture could be opened.")
            return
        self.store()
        at = self.cur
        if len(got) == 1:
            if at < len(self.items):
                got[0][4] = self.items[at][4]
            self.items[at:at + 1] = got
        elif at < len(self.items):
            self.items, at = got, 0
        else:
            self.items += got
        self.show_entry(at)

    def go(self, no):
        if not self.take_time():
            self.sp_no.blockSignals(True)
            self.sp_no.setValue(self.cur + 1)
            self.sp_no.blockSignals(False)
            return
        self.store()
        self.show_entry(max(0, min(no, len(self.items) + 1) - 1))

    def remove_texture(self):
        if self.cur < len(self.items):
            del self.items[self.cur]
            self.show_entry(max(0, min(self.cur, len(self.items) - 1)))

    def ok(self):
        if not self.take_time():
            return
        self.store()
        if self.items:
            self.warn_lost()
        folder, src, self.entries = new_folder(), {}, []
        for i, (path, crop, orig, geo, pin) in enumerate(self.items):
            name = "%d%s" % (i + 1, pic_ext(path))
            out = os.path.join(folder, name)
            if crop is not None:
                save_pic(crop, out)
            elif os.path.isfile(path):
                try:
                    os.link(path, out)
                except OSError:
                    shutil.copyfile(path, out)
            src[name] = [orig, geo]
            self.entries.append([self.start, out, pin, self.started])
        with open(os.path.join(folder, "src.json"), "w", encoding="utf-8") as f:
            json.dump(src, f)
        self.accept()


class GlobePreview(QWidget):
    """The real globe drawing, shown with the colours currently chosen."""
    def __init__(self):
        super().__init__()
        self.setFixedSize(250, 250)
        self.theme = ClassicTheme()
        self.theme.f = [0.7] * N
        self.ring = [None] * RING
        self.style = Style()
        self.pct = 100
        self.inner = 0

    def show_state(self, ring, style, pct=100, inner=0):
        self.ring, self.style, self.pct, self.inner = ring, style, pct, inner
        self.theme.cut = cut_for(inner) if inner > 0 else 0.0
        self.update()

    def paintEvent(self, _):
        qp = QPainter(self)
        qp.setRenderHint(QPainter.RenderHint.Antialiasing)
        qp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        qp.fillRect(self.rect(), QColor(200, 204, 212))
        vs = int(max(SIZE, 2 * (GLOBE_R + self.style.sphere_gap + 62)))
        k = self.width() / float(vs) * min(self.pct, 180) / 100.0 * 0.65 * (SIZE / 360.0)
        qp.translate(self.width() / 2.0, self.height() / 2.0)
        qp.scale(k, k)
        qp.translate(-vs / 2, -vs / 2)
        c = QPointF(vs / 2, vs / 2)
        self.theme.paint(qp, c, self.ring, 0, self.style)
        grow = max(self.pct / 100.0, LABEL_MIN) / (self.pct / 100.0)
        if grow > 1.0001:
            qp.translate(c)
            qp.scale(grow, grow)
            qp.translate(-c.x(), -c.y())
        draw_labels(qp, c, self.ring, 0.0, self.style)
        qp.end()


class SettingsWindow(QWidget):
    stairs_base = "#f59e0b"             # colour of every stairs switch without its own colour (per theme)

    def __init__(self, cfg, on_save, hotkey_pause=None):
        super().__init__()
        self.on_save = on_save
        self.on_import = lambda data: None
        self.hotkey_pause = hotkey_pause or (lambda paused: None)
        self.rec_target = None
        self._cfg_stairs = cfg.get("stairs_slot", 1)
        self.items = [dict(a) for a in cfg["actions"]]
        self.undo_stack, self.redo_stack = [], []
        self._undo_kind, self._undo_t = None, 0.0
        self.recorded = [clean_action(a) for a in cfg.get("recorded", [])]
        self.persist = lambda: None
        self.profile_name = cfg.get("profile", DEFAULT_PROFILE)
        self.pool = load_profile(self.profile_name)
        if self.pool is None:
            self.profile_name = DEFAULT_PROFILE
            self.pool = load_profile(DEFAULT_PROFILE)
        self.stairs_cols = dict(cfg.get("stairs_colors", {}))
        self.stairs_base = cfg.get("stairs_color", "#f59e0b")
        self.recording = False
        self._loading = False
        self.setWindowTitle("ClickersKey")
        self.resize(900, 720)

        tabs = QTabWidget()
        tabs.addTab(self.build_slots_tab(), "Slots")
        tabs.addTab(self.build_custom_tab(cfg), "Customization")
        tabs.currentChanged.connect(lambda _: self.update_preview())
        # far right of the tab row (under the window's close button): light / dark mode
        self.persist_ui = lambda dark: None
        self.profiles_changed = lambda: None
        self.ui_dark = cfg.get("ui_dark")
        apply_ui_mode(self.ui_dark)
        self.btn_mode = QPushButton()
        self.btn_mode.setFixedSize(38, 28)
        mf = self.btn_mode.font()
        mf.setPointSize(13)
        self.btn_mode.setFont(mf)
        self.btn_mode.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_mode.clicked.connect(self.toggle_ui_mode)
        tabs.setCornerWidget(self.btn_mode, Qt.Corner.TopRightCorner)
        self.refresh_mode_button()

        self.btn_save = QPushButton("Save && apply")
        self.btn_save.clicked.connect(self.save)
        self.btn_close = QPushButton("Close to tray")
        self.btn_close.clicked.connect(self.hide)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(self.btn_save)
        brow.addWidget(self.btn_close)
        main = QVBoxLayout(self)
        main.addWidget(tabs, 1)
        main.addLayout(brow)
        self.fit_to_screen(tabs, main)

        self.refresh_list(select=0)
        self.undo_shortcuts = []
        for seq, fn in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo)):
            sc = QShortcut(QKeySequence(seq), self)      # a text box keeps its own Ctrl+Z
            sc.activated.connect(fn)
            self.undo_shortcuts.append(sc)

    def fit_to_screen(self, tabs, main):
        """The tabs always sit in a scroll area, so a bigger system font (even one changed while
        the window is open) cannot push Save && apply off the screen or stop resizing."""
        if PYQT == 6:
            from PyQt6.QtWidgets import QFrame, QScrollArea
        else:
            from PyQt5.QtWidgets import QFrame, QScrollArea
        need = self.minimumSizeHint()                # taken before the tabs can shrink
        main.removeWidget(tabs)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setWidget(tabs)
        main.insertWidget(0, sa, 1)
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        avail = scr.availableGeometry()
        self.resize(min(max(need.width() + 4, 900), avail.width() - 12),
                    min(max(need.height() + 4, 720), avail.height() - 48))

    def is_dark_now(self):
        if self.ui_dark is not None:
            return bool(self.ui_dark)
        if PYQT == 6:
            from PyQt6.QtGui import QPalette
        else:
            from PyQt5.QtGui import QPalette
        return QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128

    def refresh_mode_button(self):
        if kvantum_active():
            self.btn_mode.setEnabled(False)
            self.btn_mode.setText("\U0001F3A8")
            self.btn_mode.setToolTip("Colours come from your Kvantum theme")
            return
        dark = self.is_dark_now()
        self.btn_mode.setText("\U0001F319" if dark else "\u2600\ufe0f")
        self.btn_mode.setToolTip("Dark mode (click for light mode)" if dark
                                 else "Light mode (click for dark mode)")

    def toggle_ui_mode(self):
        self.ui_dark = not self.is_dark_now()
        apply_ui_mode(self.ui_dark)
        self.refresh_mode_button()
        self.persist_ui(self.ui_dark)

    # ================= tab 1: slots
    def stairs_rank(self):
        return self.cb_stairs.currentData() - 1 if hasattr(self, "cb_stairs") else 0

    def build_slots_tab(self):
        w = QWidget()
        self.list = QListWidget()
        self.list.setItemDelegate(FixedRows(self.list))
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)   # Shift / Ctrl + click, Ctrl+A
        self.list.currentRowChanged.connect(self.load_row)
        self.btn_assign = QPushButton("Assign")
        self.btn_assign.setToolTip("Put the action selected in the Actions box into the selected slot.\n"
                                   "Several actions selected (Ctrl+A, Shift or Ctrl + click): with 2 or more "
                                   "slots selected they fill those slots in order, otherwise they are all "
                                   "added as new slots at the end.")
        self.btn_assign.clicked.connect(self.assign_item)
        self.btn_add = QPushButton("Add")
        self.btn_del = QPushButton("Remove")
        self.btn_del.setToolTip("Remove the selected slot (Shift / Ctrl + click or Ctrl+A to remove several)")
        self.btn_up = QPushButton("Up")
        self.btn_dn = QPushButton("Down")
        self.btn_add.clicked.connect(self.add_item)
        self.btn_del.clicked.connect(self.del_item)
        self.btn_up.clicked.connect(lambda: self.move_item(-1))
        self.btn_dn.clicked.connect(lambda: self.move_item(1))
        row = QHBoxLayout()
        for b in (self.btn_assign, self.btn_add, self.btn_del, self.btn_up, self.btn_dn):
            row.addWidget(b)
        self.counter = QLabel()
        self.cb_stairs = QComboBox()
        for i in range(1, RING + 1):
            self.cb_stairs.addItem("Slot %d" % i, i)
        self.cb_stairs.setCurrentIndex(max(0, min(RING - 1, int(self._cfg_stairs) - 1)))
        self.cb_stairs.currentIndexChanged.connect(lambda _: self.update_preview())
        srow2 = QHBoxLayout()
        srow2.addWidget(self.counter)
        srow2.addStretch(1)
        srow2.addWidget(QLabel("Stair slot"))
        srow2.addWidget(self.cb_stairs)
        shint = QLabel("With more than 6 actions, this slot becomes the stairs: flick onto "
                       "it to go to the next page. Slots are numbered clockwise from the "
                       "top-right. There is no way back: release and start again.")
        shint.setWordWrap(True)
        # Actions box (top half): the loaded profile's actions, with the profile buttons on its right
        self.act_list = QListWidget()
        self.act_list.setItemDelegate(FixedRows(self.act_list))
        self.act_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)   # Shift / Ctrl + click, Ctrl+A
        self.lb_profile = QLabel()
        self.btn_psave = QPushButton("Save profile\nor slots")
        self.btn_pload = QPushButton("Load profile")
        self.btn_pdel = QPushButton("Delete profile")
        self.btn_adel = QPushButton("Delete action")
        self.btn_adel.setToolTip("Remove the selected action from the Actions box")
        self.btn_adel.clicked.connect(self.action_delete)
        self.btn_psave.clicked.connect(self.profile_save)
        self.btn_pload.clicked.connect(self.profile_load)
        self.btn_pdel.clicked.connect(self.profile_delete)
        pbtns = QVBoxLayout()
        pbtns.addSpacing(self.lb_profile.sizeHint().height() + 14)   # level with the list, below the profile line
        w_small = max(b.sizeHint().width() for b in (self.btn_pload, self.btn_pdel, self.btn_adel))
        for b in (self.btn_psave, self.btn_pload, self.btn_pdel, self.btn_adel):
            b.setFixedWidth(w_small)        # same width for all four; Save is two lines, so it is taller
            pbtns.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)
        pbtns.addStretch(1)
        alist = QVBoxLayout()
        alist.addWidget(self.lb_profile)
        alist.addWidget(self.act_list, 1)
        self.act_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.act_list.customContextMenuRequested.connect(self.act_menu)
        abox = QGroupBox("Actions")
        al = QHBoxLayout(abox)
        al.addLayout(alist, 1)
        al.addLayout(pbtns)
        self.refresh_pool()

        left = QVBoxLayout()
        left.addWidget(abox, 1)
        left.addWidget(QLabel("Slots"))
        left.addWidget(self.list, 1)
        left.addLayout(row)
        left.addLayout(srow2)
        left.addWidget(shint)

        # right part: what the selected slot does
        self.ed_keys = QLineEdit()
        self.ed_keys.setPlaceholderText("Press Record, then the keys")
        self.btn_rec = QPushButton("Record")
        self.btn_rec.clicked.connect(lambda: self.toggle_record(self.ed_keys))
        self.ed_title_k = QLineEdit()
        self.ed_title_k.setPlaceholderText("Title (empty = key stroke)")
        krow = QHBoxLayout()
        krow.addWidget(self.ed_title_k, 1)
        krow.addWidget(self.ed_keys, 1)
        krow.addWidget(self.btn_rec)
        kbox = QGroupBox("Key stroke")
        kl = QVBoxLayout(kbox)
        kl.addLayout(krow)
        khint = QLabel("Some shortcuts (like Alt+Tab) belong to the system and cannot "
                       "be recorded. Type them instead: Alt_L+Tab")
        khint.setWordWrap(True)
        kl.addWidget(khint)

        self.ed_title = QLineEdit()
        self.ed_title.setPlaceholderText("Title")
        self.ed_cmd = QLineEdit()
        self.ed_cmd.setPlaceholderText("Command, e.g. gnome-system-monitor")
        crow = QHBoxLayout()
        crow.addWidget(self.ed_title, 1)
        crow.addWidget(self.ed_cmd, 2)
        cbox = QGroupBox("Custom command")
        cl = QVBoxLayout(cbox)
        cl.addLayout(crow)
        chint = QLabel("If a command is set, it runs instead of the key stroke. "
                       "The title is also the slot's label (left empty = automatic).")
        chint.setWordWrap(True)
        cl.addWidget(chint)

        # the two Title boxes are the same name for the slot: typing in one fills the other
        self.ed_title_k.textEdited.connect(lambda t: (self.ed_title.setText(t), self.form_changed()))
        self.ed_title.textEdited.connect(lambda t: (self.ed_title_k.setText(t), self.form_changed()))
        for e in (self.ed_keys, self.ed_cmd):
            e.textEdited.connect(self.form_changed)
        self.ck_clip = QCheckBox("Use the slot as clipboard")
        self.ck_clip.setToolTip("Clipboard slots are named Clipboard 1, 2, 3 ... in slot order. "
                                "Clipboard 1 shows the last copied text, Clipboard 2 the one "
                                "before it, and so on. Choosing one pastes that text. It "
                                "replaces the key stroke and command of this slot.")
        self.ck_clip.stateChanged.connect(self.form_changed)
        self.btn_add_act = QPushButton("Add to Actions")
        self.btn_add_act.setToolTip("Keep this slot's title, key stroke or command as an action in "
                                    "the Actions box, to use in other slots and profiles")
        self.btn_add_act.clicked.connect(self.add_to_actions)
        self.lb_click = QLabel()
        self.lb_click.setWordWrap(True)
        right = QVBoxLayout()
        right.addWidget(kbox)
        right.addWidget(cbox)
        clip_row = QHBoxLayout()
        clip_row.addWidget(self.ck_clip)
        clip_row.addStretch(1)
        clip_row.addWidget(self.btn_add_act)
        right.addLayout(clip_row)
        right.addWidget(self.lb_click)
        right.addStretch(1)
        self.preview_b = GlobePreview()                 # same preview as in Customization
        self.sp_page_b = QSpinBox()
        self.sp_page_b.setPrefix("Preview page ")
        self.sp_page_b.setRange(1, 1)
        right.addWidget(self.preview_b, 0, Qt.AlignmentFlag.AlignHCenter)
        right.addWidget(self.sp_page_b, 0, Qt.AlignmentFlag.AlignHCenter)
        right.addStretch(1)                             # equal space above and below the preview

        main = QHBoxLayout(w)
        main.addLayout(left, 1)
        main.addLayout(right, 1)
        return w

    def caption_block(self, cap, row):
        """A caption with its slider right under it, like Globe Transparency."""
        if PYQT == 6:
            from PyQt6.QtWidgets import QSizePolicy
        else:
            from PyQt5.QtWidgets import QSizePolicy
        cap.setSizePolicy(cap.sizePolicy().horizontalPolicy(), QSizePolicy.Policy.Fixed)
        blk = QVBoxLayout()
        blk.setSpacing(2)        # a little air, as under Globe Transparency
        blk.setContentsMargins(0, 0, 0, 0)
        blk.addWidget(cap)
        blk.addLayout(row)
        return blk

    def make_transp(self, value, tip, width=110):
        """A 0-100 % transparency slider with its % label; returns (slider, row layout)."""
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(0, 100)
        sl.setValue(int(value))
        sl.setFixedWidth(width)
        sl.setToolTip(tip)
        lb = QLabel("%d%%" % sl.value())
        lb.setMinimumWidth(36)

        def moved(v):
            lb.setText("%d%%" % v)
            self.update_preview()
        sl.valueChanged.connect(moved)
        row = QHBoxLayout()
        row.addWidget(sl)
        row.addWidget(lb)
        row.addStretch(1)
        return sl, row

    # ================= tab 2: customization
    def build_custom_tab(self, cfg):
        w = QWidget()
        self.c_start = ColorCircle(cfg["slot_start"], "Slot start colour")
        self.c_end = ColorCircle(cfg["slot_end"], "Slot end colour")
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Start"))
        srow.addWidget(self.c_start)
        srow.addSpacing(18)
        srow.addWidget(QLabel("End"))
        srow.addWidget(self.c_end)
        srow.addStretch(1)
        sbox = QGroupBox("Slot color")
        sl = QVBoxLayout(sbox)
        sl.addLayout(srow)
        fade = QLabel("Fades from start to end.")
        fade.setWordWrap(True)
        sl.addWidget(fade)
        cap1 = QLabel("Slot transparency")
        small_label(cap1)
        self.sl_slot_t, row1 = self.make_transp(cfg.get("slot_transparency", 0),
                                                "0% = as it looks now, 100% = invisible")
        sl.addStretch(1)
        sl.addLayout(self.caption_block(cap1, row1))
        sl.addStretch(3)

        self.stairs_box = QGroupBox("Stair color")
        sv = QVBoxLayout(self.stairs_box)
        self.stairs_picker = StairsPicker()          # one fixed-size block: arrows / wheel
        self.stairs_picker.changed.connect(self.update_preview)
        sv.addWidget(self.stairs_picker, 0, Qt.AlignmentFlag.AlignHCenter)
        cap2 = QLabel("Stair transparency")
        small_label(cap2)
        self.sl_stairs_t, row2 = self.make_transp(cfg.get("stairs_transparency", 0),
                                                  "0% = as it looks now, 100% = invisible", 90)
        sv.addStretch(1)
        sv.addLayout(self.caption_block(cap2, row2))
        sv.addStretch(3)
        self.stairs_widgets = []

        self.c_globe = ColorCircle(cfg["globe_color"], "Globe colour")
        grow = QHBoxLayout()
        grow.addWidget(self.c_globe)
        grow.addStretch(1)
        gbox = QGroupBox("Globe color")
        gbox.setLayout(grow)

        self.schedule = clean_schedule(cfg.get("globe_schedule"))
        self.tex_path = scheduled_path(self.schedule) or cfg.get("globe_texture", "") or ""
        self.tex_pixmap = load_texture(self.tex_path)
        self.tex_image = None                      # a new crop waiting to be saved
        self.tex_dirty = False
        self.c_tex = TextureCircle(self.tex_pixmap)
        self.c_tex.clicked.connect(self.pick_texture)
        self.sl_transp = QSlider(Qt.Orientation.Horizontal)
        self.sl_transp.setRange(0, 100)
        self.sl_transp.setValue(int(cfg.get("globe_transparency", 0)))
        self.sl_transp.setFixedWidth(110)
        self.sl_transp.setToolTip("0% = solid globe, 100% = invisible globe")
        self.lb_transp = QLabel("%d%%" % self.sl_transp.value())
        self.lb_transp.setMinimumWidth(36)
        self.sl_transp.valueChanged.connect(self.transp_moved)
        tvl = QHBoxLayout()
        tvl.addWidget(self.sl_transp)
        tvl.addWidget(self.lb_transp)
        tcol = QVBoxLayout()
        tcol.setSpacing(0)
        tcap = QLabel("Globe Transparency")
        small_label(tcap)
        tcol.addWidget(tcap)
        tcol.addLayout(tvl)
        trow = QHBoxLayout()
        trow.addWidget(self.c_tex)
        trow.addSpacing(6)
        trow.addLayout(tcol)
        trow.addStretch(1)
        tbox2 = QGroupBox("Globe texture")
        tbox2.setLayout(trow)
        grow2 = QHBoxLayout()
        grow2.addWidget(gbox)
        grow2.addWidget(tbox2, 1)

        self.sl_mouse = QSlider(Qt.Orientation.Horizontal)
        self.sl_touch = QSlider(Qt.Orientation.Horizontal)
        self.lb_mouse = QLabel()
        self.lb_touch = QLabel()
        for sl, val, lb, kind in ((self.sl_mouse, cfg["size_mouse"], self.lb_mouse, "mouse"),
                                  (self.sl_touch, cfg["size_touchpad"], self.lb_touch, "touchpad")):
            sl.setRange(30, 220)
            sl.setValue(val)
            lb.setMinimumWidth(48)
            lb.setText("%d%%" % val)
            sl.valueChanged.connect(lambda v, lb=lb, kind=kind: self.size_moved(kind, v, lb))
        self.sl_in_mouse = QSlider(Qt.Orientation.Horizontal)
        self.sl_in_touch = QSlider(Qt.Orientation.Horizontal)
        self.lb_in_mouse = QLabel()
        self.lb_in_touch = QLabel()
        for sl, val, lb, kind in ((self.sl_in_mouse, cfg["inner_mouse"], self.lb_in_mouse, "mouse"),
                                  (self.sl_in_touch, cfg["inner_touchpad"], self.lb_in_touch, "touchpad")):
            sl.setRange(0, INNER_MAX)
            sl.setValue(val)
            lb.setMinimumWidth(48)
            lb.setText("%d%%" % val)
            sl.valueChanged.connect(lambda v, lb=lb, kind=kind: self.size_moved(kind, v, lb))
        self.cb_mode = QComboBox()
        self.cb_mode.addItem("Auto (detect the device)", "auto")
        self.cb_mode.addItem("Always mouse size", "mouse")
        self.cb_mode.addItem("Always touchpad size", "touchpad")
        self.cb_mode.setCurrentIndex(max(0, self.cb_mode.findData(cfg["pointer_mode"])))
        zform = QGridLayout()                      # one line per device: outer and inner globe
        zform.addWidget(QLabel("Outer globe"), 0, 1)
        zform.addWidget(QLabel("Inner globe"), 0, 3)
        zform.addWidget(QLabel("Mouse"), 1, 0)
        zform.addWidget(self.sl_mouse, 1, 1)
        zform.addWidget(self.lb_mouse, 1, 2)
        zform.addWidget(self.sl_in_mouse, 1, 3)
        zform.addWidget(self.lb_in_mouse, 1, 4)
        zform.addWidget(QLabel("Touchpad"), 2, 0)
        zform.addWidget(self.sl_touch, 2, 1)
        zform.addWidget(self.lb_touch, 2, 2)
        zform.addWidget(self.sl_in_touch, 2, 3)
        zform.addWidget(self.lb_in_touch, 2, 4)
        zform.addWidget(QLabel("Mode"), 3, 0)
        zform.addWidget(self.cb_mode, 3, 1, 1, 4)
        zform.setColumnStretch(1, 1)
        zform.setColumnStretch(3, 1)
        zform.setVerticalSpacing(3)
        zbox = QGroupBox("Globe size (outer = whole globe, inner = dead zone)")
        zbox.setLayout(zform)
        self.preview_kind = "mouse"

        self.sp_hold = QSpinBox()
        self.sp_hold.setRange(80, 1000)
        self.sp_hold.setSuffix(" ms")
        self.sp_hold.setValue(cfg["hold_ms"])
        self.sp_dwell = QSpinBox()
        self.sp_dwell.setRange(0, 1000)
        self.sp_dwell.setSpecialValueText("instant")
        self.sp_dwell.setSuffix(" ms")
        self.sp_dwell.setValue(cfg["stairs_rest_ms"])
        tform = QFormLayout()
        tform.addRow("Hold before the globe appears", self.sp_hold)
        tform.addRow("Stairs change page after", self.sp_dwell)
        tbox = QGroupBox("Globe activation && Stair change timing")
        tbox.setLayout(tform)
        self.act_button = int(cfg.get("activation_button", 3))
        self.toggle_button = int(cfg.get("toggle_button", 0))
        self.tbtn_recorder = None
        self.btn_recorder = None
        self.ed_btn = QLineEdit(btn_name(self.act_button))
        self.ed_btn.setReadOnly(True)
        self.btn_btn_rec = QPushButton("Record")
        self.btn_btn_rec.clicked.connect(self.toggle_btn_record)
        self.btn_btn_reset = QPushButton("Reset")
        self.btn_btn_reset.setToolTip("Back to the default: Right click & hold.\n"
                                      "With 'Stays on screen' ticked it clears the mouse key instead "
                                      "(null): then only the on-screen globe is used.")
        self.ed_btn.setToolTip("Right click & hold = press and hold the right button.\n"
                               "Record to use another mouse button instead: the middle wheel "
                               "button or a side button.\n"
                               "The middle button cannot also turn ClickersKey on or off by a "
                               "long hold, so that tick goes off.")
        self.btn_btn_reset.clicked.connect(self.reset_btn)
        btn_row = QHBoxLayout()
        btn_row.addWidget(QLabel("Assign mouse key"))
        btn_row.addWidget(self.ed_btn, 1)
        btn_row.addWidget(self.btn_btn_rec)
        btn_row.addWidget(self.btn_btn_reset)
        self.ck_stay = QCheckBox("Stays on screen")
        self.ck_stay.setChecked(bool(cfg.get("stay_on_screen", False)))
        self.ck_stay.setToolTip("The globe stays on the screen without its spheres.\n"
                                "Hover it and the spheres appear (after 'Hold before the globe "
                                "appears'); left click fires one, the wheel hops the actions.\n"
                                "Press it and drag with the left button to move it anywhere.")
        act_row = QVBoxLayout()
        act_row.setSpacing(0)
        act_row.addLayout(btn_row)
        act_row.addWidget(self.ck_stay)
        self.ck_stay.toggled.connect(self.stay_toggled)
        act_box = QGroupBox("Activation")
        act_box.setLayout(act_row)

        # ---- Theme: one tick box per theme, only one can be on
        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_boxes = {}
        tgrid = QGridLayout()
        tgrid.setVerticalSpacing(1)
        tgrid.setHorizontalSpacing(10)
        for n, (tid, tname) in enumerate(THEME_LIST + USER_THEME_LIST):
            cb = QCheckBox(tname.replace("&", "&&"))
            self.theme_group.addButton(cb)
            self.theme_boxes[tid] = cb
            tgrid.addWidget(cb, n % 4, n // 4)       # 16 themes: 4 rows x 4 columns
        self.theme_file = cfg.get("theme_file", "") or ""
        self.theme_name = "My theme"
        self.btn_theme_save = QPushButton("Save theme")
        self.btn_theme_load = QPushButton("Load theme")
        self.btn_theme_reset = QPushButton("Reset")
        self.btn_theme_save.setToolTip("Save this look as a theme file")
        self.btn_theme_save.clicked.connect(self.save_theme_file)
        self.btn_theme_load.setToolTip("Choose a theme file")
        self.btn_theme_load.clicked.connect(self.load_theme)
        self.btn_theme_reset.setToolTip("Put the selected theme back to its original look")
        self.btn_theme_reset.clicked.connect(self.reset_theme)
        self.theme_group.buttonClicked.connect(lambda _b: self.theme_picked())
        self.lb_theme_file = QLabel("")
        self.lb_theme_file.setStyleSheet("color:#888; font-size:10px;")
        trow2 = QVBoxLayout()
        trow2.setSpacing(2)
        top2 = QHBoxLayout()
        top2.addWidget(self.btn_theme_save)
        top2.addWidget(self.btn_theme_load)
        mid2 = QHBoxLayout()
        mid2.addStretch(1)
        mid2.addWidget(self.btn_theme_reset)
        mid2.addStretch(1)
        trow2.addLayout(top2)
        trow2.addLayout(mid2)
        theme_box = QGroupBox("Theme")
        tl = QVBoxLayout(theme_box)
        tl.setSpacing(2)
        tl.addLayout(tgrid)
        tl.addLayout(trow2)
        tl.addWidget(self.lb_theme_file)
        cur = cfg.get("theme", "default")
        cur = "custom" if (cur == "custom" and self.theme_file) else \
            (cur if cur in self.theme_boxes else "default")
        self.set_theme(cur)
        # every theme remembers its own look; a theme nobody changed yet looks like the default
        self.cur_theme = cur
        saved = cfg.get("theme_settings") or {}
        self.theme_store = {tid: self.new_entry(saved.get(tid) or baked_look(tid))
                            for tid in THEME_IDS}
        self.theme_store[cur] = self.new_entry({k: cfg.get(k, DEFAULT_CONFIG[k]) for k in APPEAR_KEYS})

        left = QVBoxLayout()
        crow = QHBoxLayout()
        crow.addWidget(sbox, 0)
        crow.addWidget(self.stairs_box, 0)       # Stair color sits a little further left now
        crow.addWidget(theme_box, 1)
        left.addLayout(crow)
        left.addLayout(grow2)
        left.addWidget(zbox)
        self.c_sphere = ColorCircle(cfg.get("sphere_color", "#080a12"), "Sphere colour")
        self.c_sphere.changed.connect(self.update_preview)
        self.sl_gap = MarkedSlider(Qt.Orientation.Horizontal)
        self.sl_gap.setRange(SPHERE_GAP_MIN, SPHERE_GAP_MAX)
        self.sl_gap.setValue(int(cfg.get("sphere_gap", SPHERE_GAP_DEFAULT)))
        self.sl_gap.marks = [SPHERE_GAP_MIN, SPHERE_GAP_DEFAULT, SPHERE_GAP_MAX]   # near, default, far
        self.lb_gap = QLabel()
        self.lb_gap.setMinimumWidth(80)

        def gap_moved(v):
            d = v - SPHERE_GAP_DEFAULT
            self.lb_gap.setText("default" if d == 0 else ("%+d" % d))
            self.update_preview()
        self.sl_gap.valueChanged.connect(gap_moved)
        self.lb_gap.setText("default" if self.sl_gap.value() == SPHERE_GAP_DEFAULT else
                            "%+d" % (self.sl_gap.value() - SPHERE_GAP_DEFAULT))
        srow3 = QHBoxLayout()
        srow3.addWidget(self.c_sphere)
        sph_hint = QLabel("Label background")
        sph_hint.setToolTip("The stairs sphere keeps its own color, taken from Stair color.")
        srow3.addWidget(sph_hint)
        srow3.addSpacing(40)
        self.stex_path = cfg.get("sphere_texture", "") or ""
        self.stex_pixmap = load_texture(self.stex_path)
        self.stex_image = None                     # a new crop waiting to be saved
        self.stex_dirty = False
        self.c_stex = TextureCircle(self.stex_pixmap)
        self.c_stex.setToolTip("Click to choose a picture for the sphere")
        self.c_stex.clicked.connect(self.pick_sphere_texture)
        lb_stex = QLabel("Sphere Texture")
        srow3.addWidget(self.c_stex)
        srow3.addWidget(lb_stex)
        srow3.addStretch(1)
        drow = QHBoxLayout()
        lb_near = QLabel("Distance:  Near")
        lb_far = QLabel("Far")
        drow.addWidget(lb_near)
        drow.addWidget(self.sl_gap, 1)
        drow.addWidget(lb_far)
        drow.addWidget(self.lb_gap)
        self.sl_gap.setToolTip("The middle mark is the default distance")
        sph_box = QGroupBox("Sphere color and distance  (middle mark = default distance)")
        sph_lay = QVBoxLayout(sph_box)
        sph_lay.setSpacing(2)
        sph_lay.addLayout(srow3)
        sph_lay.addLayout(drow)
        self.sl_sphere_t, prow = self.make_transp(cfg.get("sphere_transparency", 0),
                                                  "0% = solid block, 100% = invisible", 130)
        prow.insertWidget(0, QLabel("Sphere transparency:"))
        sph_lay.addLayout(prow)
        self.rb_font_white = QRadioButton("White")
        self.rb_font_dark = QRadioButton("Dark")
        self.font_group = QButtonGroup(self)
        self.font_group.addButton(self.rb_font_white)
        self.font_group.addButton(self.rb_font_dark)
        (self.rb_font_dark if cfg.get("font_color") == "dark" else self.rb_font_white).setChecked(True)
        self.rb_font_white.toggled.connect(lambda _c: self.update_preview())
        frow = QHBoxLayout()
        frow.addWidget(QLabel("Font color:"))
        frow.addWidget(self.rb_font_white)
        frow.addWidget(self.rb_font_dark)
        frow.addSpacing(12)
        self.ck_spot = QCheckBox("Spotlight")
        self.ck_spot.setChecked(bool(cfg.get("sphere_spotlight", True)))
        self.ck_spot.setToolTip("Ticked = soft glowing edge on the spheres; unticked = plain crisp spheres")
        self.ck_spot.toggled.connect(lambda _c: self.update_preview())
        frow.addWidget(self.ck_spot)
        frow.addSpacing(12)
        self.ck_follow = QCheckBox("Follow system font")
        self.ck_follow.setChecked(bool(cfg.get("follow_system_font", False)))
        self.ck_follow.setToolTip("Use the system font and size on the spheres (with colour emoji)")
        self.ck_follow.toggled.connect(lambda _c: self.update_preview())
        frow.addWidget(self.ck_follow)
        frow.addStretch(1)
        sph_lay.addLayout(frow)
        left.addWidget(sph_box)
        left.addWidget(act_box)
        left.addStretch(1)

        self.ed_toggle = QLineEdit(cfg["toggle_key"])
        self.ed_toggle.setPlaceholderText("e.g. F9  (empty = no shortcut)")
        self.btn_rec_hot = QPushButton("Record")
        self.btn_rec_hot.clicked.connect(lambda: self.toggle_record(self.ed_toggle))
        hrow = QHBoxLayout()
        hrow.addWidget(self.ed_toggle, 1)
        hrow.addWidget(self.btn_rec_hot)
        self.ck_middle = QCheckBox("Hold the middle button")
        self.ck_middle.setChecked(cfg["middle_hold"])
        self.sp_middle = QSpinBox()
        self.sp_middle.setRange(600, 5000)
        self.sp_middle.setSingleStep(100)
        self.sp_middle.setSuffix(" ms")
        self.sp_middle.setValue(cfg["middle_hold_ms"])
        self.ed_tbtn = QLineEdit(btn_name(self.toggle_button) if self.toggle_button else "")
        self.ed_tbtn.setReadOnly(True)
        self.ed_tbtn.setPlaceholderText("none  (a side or gaming mouse button)")
        self.ed_tbtn.setToolTip("Turn ClickersKey on / off with an extra mouse button, for example a "
                                "side button or a gaming mouse button.\nThe button then does only "
                                "this. Left, right and middle cannot be used.")
        self.btn_rec_tbtn = QPushButton("Record")
        self.btn_rec_tbtn.clicked.connect(self.toggle_tbtn_record)
        self.btn_clr_tbtn = QPushButton("Clear")
        self.btn_clr_tbtn.clicked.connect(self.clear_tbtn)
        trow = QHBoxLayout()
        trow.addWidget(self.ed_tbtn, 1)
        trow.addWidget(self.btn_rec_tbtn)
        trow.addWidget(self.btn_clr_tbtn)
        oform = QFormLayout()
        oform.addRow("Shortcut key", hrow)
        oform.addRow("Mouse button", trow)
        oform.addRow(self.ck_middle)
        oform.addRow("Hold time", self.sp_middle)
        self.ck_chord = QCheckBox("Single Left+Right click at instant")
        self.ck_chord.setChecked(bool(cfg.get("chord_toggle", True)))
        self.ck_chord.setToolTip("Press the left and right mouse buttons together to turn "
                                 "ClickersKey on or off at once")
        oform.addRow(self.ck_chord)
        # the middle button cannot be both "turn on/off" (long hold) and the globe trigger:
        # ticking the hold box gives the trigger back to Right click & hold (right button)
        self.ck_middle.clicked.connect(self.middle_hold_clicked)
        self.ck_middle.toggled.connect(self.sp_middle.setEnabled)
        if self.act_button == 2:
            self.ck_middle.setChecked(False)
        self.sp_middle.setEnabled(self.ck_middle.isChecked())
        self.apply_act_rules()
        obox = QGroupBox("Turn on / off")
        obox.setLayout(oform)

        self.preview = GlobePreview()
        self.sp_page = QSpinBox()
        self.sp_page.setPrefix("Preview page ")
        self.sp_page.setRange(1, 1)
        self.sp_page.valueChanged.connect(lambda _: self.update_preview())
        self.sp_page.valueChanged.connect(self.mirror_page)
        self.sp_page_b.valueChanged.connect(lambda v: self.sp_page.setValue(v))
        right = QVBoxLayout()
        right.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignHCenter)
        right.addWidget(self.sp_page, 0, Qt.AlignmentFlag.AlignHCenter)
        right.addWidget(obox)
        right.addWidget(tbox)                 # Timing sits under Turn on / off
        self.btn_import = QPushButton("Import settings")
        self.btn_export = QPushButton("Export settings")
        self.btn_import.setToolTip("Load all settings (actions, looks, themes, profiles) from a file")
        self.btn_export.setToolTip("Save all settings (actions, looks, themes, profiles) to a file")
        self.btn_import.clicked.connect(self.import_settings)
        self.btn_export.clicked.connect(self.export_settings)
        ie_row = QHBoxLayout()
        ie_row.addWidget(self.btn_import)
        ie_row.addWidget(self.btn_export)
        right.addLayout(ie_row)
        self.btn_reset_all = QPushButton("Reset to default")
        self.btn_about = QPushButton("About")
        self.btn_reset_all.setToolTip("Put every setting on this tab back to its default")
        self.btn_reset_all.clicked.connect(self.reset_to_default)
        self.btn_about.clicked.connect(self.show_about)
        ra_row = QHBoxLayout()
        ra_row.addWidget(self.btn_reset_all)
        ra_row.addWidget(self.btn_about)
        right.addLayout(ra_row)
        right.addStretch(1)

        for cc in (self.c_start, self.c_end, self.c_globe):
            cc.changed.connect(self.update_preview)

        left.setSpacing(1)
        right.setSpacing(3)
        for g in w.findChildren(QGroupBox):
            if g.layout() is not None:
                g.layout().setContentsMargins(8, 3, 8, 5)
        act_box.layout().setContentsMargins(8, 3, 8, 1)
        main = QHBoxLayout(w)
        main.addLayout(left, 1)
        main.addLayout(right)
        return w

    def set_theme(self, tid):
        """Ticks one theme box ('custom' = a loaded file: no built-in box ticked)."""
        if tid == "custom":
            self.theme_group.setExclusive(False)
            for cb in self.theme_boxes.values():
                cb.setChecked(False)
            self.theme_group.setExclusive(True)
            self.lb_theme_file.setText("Loaded: " + os.path.basename(self.theme_file))
            self.lb_theme_file.setToolTip(self.theme_file)
            self.lb_theme_file.show()
        else:
            self.theme_boxes[tid].setChecked(True)
            self.lb_theme_file.setText("")
            self.lb_theme_file.hide()

    def theme_id(self):
        if self.theme_file:
            return "custom"
        for tid, cb in self.theme_boxes.items():
            if cb.isChecked():
                return tid
        return "default"

    @staticmethod
    def new_entry(d):
        path = d.get("globe_texture", "") or ""
        e = {k: d.get(k, DEFAULT_CONFIG[k]) for k in
             ("slot_start", "slot_end", "globe_color", "globe_transparency", "sphere_color",
              "sphere_gap") + EXTRA_LOOK_KEYS}
        spath = d.get("sphere_texture", "") or ""
        e["stex_path"] = spath
        e["globe_schedule"] = clean_schedule(d.get("globe_schedule"))
        if e["globe_schedule"]:
            path = scheduled_path(e["globe_schedule"])
        e["stex_pixmap"] = load_texture(spath)
        e["stex_image"] = None
        e["stex_dirty"] = False
        e["stairs_colors"] = dict(d.get("stairs_colors") or {})
        e["tex_path"] = path
        e["tex_pixmap"] = load_texture(path)
        e["tex_image"] = None
        e["tex_dirty"] = False
        return e

    def stash_theme(self, tid):
        """Remembers what the Customization widgets show as the look of theme `tid`."""
        e = self.theme_store[tid]
        e["slot_start"] = self.c_start.color.name()
        e["slot_end"] = self.c_end.color.name()
        e["globe_color"] = self.c_globe.color.name()
        e["globe_transparency"] = self.sl_transp.value()
        e["sphere_color"] = self.c_sphere.color.name()
        e["sphere_gap"] = self.sl_gap.value()
        e["slot_transparency"] = self.sl_slot_t.value()
        e["stairs_transparency"] = self.sl_stairs_t.value()
        e["sphere_transparency"] = self.sl_sphere_t.value()
        e["font_color"] = "dark" if self.rb_font_dark.isChecked() else "white"
        e["stairs_color"] = self.stairs_base
        sc = dict(self.stairs_cols)
        sc.update({lb: cc.color.name() for lb, cc in self.stairs_widgets})
        e["stairs_colors"] = sc
        e["tex_path"], e["tex_pixmap"] = self.tex_path, self.tex_pixmap
        e["tex_image"], e["tex_dirty"] = self.tex_image, self.tex_dirty
        e["globe_schedule"] = list(self.schedule)
        e["sphere_spotlight"] = self.ck_spot.isChecked()
        e["stex_path"], e["stex_pixmap"] = self.stex_path, self.stex_pixmap
        e["stex_image"], e["stex_dirty"] = self.stex_image, self.stex_dirty

    def apply_theme(self, tid):
        """Shows the look remembered for theme `tid` in the Customization widgets."""
        e = self.theme_store[tid]
        self.schedule = list(e["globe_schedule"])
        self.c_start.set_color(e["slot_start"])
        self.c_end.set_color(e["slot_end"])
        self.c_globe.set_color(e["globe_color"])
        self.c_sphere.set_color(e["sphere_color"])
        self.sl_transp.setValue(e["globe_transparency"])
        self.sl_gap.setValue(e["sphere_gap"])
        self.sl_slot_t.setValue(e["slot_transparency"])
        self.sl_stairs_t.setValue(e["stairs_transparency"])
        self.sl_sphere_t.setValue(e["sphere_transparency"])
        (self.rb_font_dark if e["font_color"] == "dark" else self.rb_font_white).setChecked(True)
        self.stairs_base = e["stairs_color"]
        self.stairs_cols = dict(e["stairs_colors"])
        self._stairs_built = False
        self.tex_path, self.tex_pixmap = e["tex_path"], e["tex_pixmap"]
        self.tex_image, self.tex_dirty = e["tex_image"], e["tex_dirty"]
        self.c_tex.set_pixmap(self.tex_pixmap)
        self.ck_spot.blockSignals(True)
        self.ck_spot.setChecked(bool(e.get("sphere_spotlight", True)))
        self.ck_spot.blockSignals(False)
        self.stex_path, self.stex_pixmap = e["stex_path"], e["stex_pixmap"]
        self.stex_image, self.stex_dirty = e["stex_image"], e["stex_dirty"]
        self.c_stex.set_pixmap(self.stex_pixmap)
        self.update_preview()

    def switch_theme(self, new):
        if new == self.cur_theme:
            return
        self.stash_theme(self.cur_theme)
        self.cur_theme = new
        self.apply_theme(new)

    def theme_picked(self):
        self.theme_file = ""                       # choosing a built-in theme drops a loaded file
        self.lb_theme_file.setText("")
        self.lb_theme_file.hide()
        self.switch_theme(self.theme_id())
        self.update_preview()

    def reset_theme(self):
        """Puts the selected theme back to the look it started with. Nothing else changes."""
        tid = self.cur_theme
        e = self.new_entry(baked_look(tid))
        e["tex_dirty"] = True                       # its texture (if any) goes too
        e["stex_dirty"] = True
        self.theme_store[tid] = e
        self.apply_theme(tid)

    def theme_dict(self, name):
        d = {"name": name,
             "slot_start": self.c_start.color.name(), "slot_end": self.c_end.color.name(),
             "globe_color": self.c_globe.color.name(),
             "globe_transparency": self.sl_transp.value(),
             "slot_transparency": self.sl_slot_t.value(),
             "stairs_transparency": self.sl_stairs_t.value(),
             "sphere_transparency": self.sl_sphere_t.value(),
             "font_color": "dark" if self.rb_font_dark.isChecked() else "white",
             "sphere_color": self.c_sphere.color.name(), "sphere_gap": self.sl_gap.value(),
             "sphere_spotlight": self.ck_spot.isChecked()}
        if self.stairs_widgets:                      # a theme file holds one colour for all stairs
            d["stairs_color"] = self.stairs_widgets[0][1].color.name()
        else:
            d["stairs_color"] = self.stairs_base
        d["globe_schedule"] = list(self.schedule)
        if self.tex_pixmap is not None and not self.schedule:
            import base64
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            self.tex_pixmap.save(buf, "PNG")
            d["texture_png"] = base64.b64encode(bytes(buf.data())).decode("ascii")
        if self.stex_pixmap is not None:
            import base64
            buf2 = QBuffer()
            buf2.open(QIODevice.OpenModeFlag.WriteOnly)
            self.stex_pixmap.save(buf2, "PNG")
            d["sphere_texture_png"] = base64.b64encode(bytes(buf2.data())).decode("ascii")
        return d

    def may_replace(self, path):
        return not os.path.exists(path) or QMessageBox.question(
            self, "ClickersKey", "This file already exists:\n%s\n\nReplace it?" % path) \
            == QMessageBox.StandardButton.Yes

    def save_theme_file(self):
        ext = "cktheme" if self.schedule else "json"
        title = "Save " + ext
        name, ok = QInputDialog.getText(self, title, "Theme name:", text=self.theme_name)
        if not ok or not name.strip():
            return
        self.theme_name = name.strip()
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", self.theme_name).strip("-").lower() or "theme"
        path, _ = QFileDialog.getSaveFileName(
            self, title, os.path.join(os.path.expanduser("~"), slug + "." + ext),
            "Theme files (*.%s)" % ext)
        if not path:
            return
        base = path
        for old in (".json", ".cktheme"):
            if base.lower().endswith(old):
                base = base[:-len(old)]
                break
        asked = path
        path = base + "." + ext
        try:
            if path != asked and not self.may_replace(path):
                return
            write_package(path, self.theme_dict(self.theme_name))
        except OSError as ex:
            QMessageBox.warning(self, "ClickersKey", "Could not write the file:\n%s" % ex)
            return
        QMessageBox.information(self, "ClickersKey", "Theme saved to:\n" + path)

    def load_theme(self):
        start = os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(self, "Load theme", start,
                                              "Theme files (*.json *.cktheme);;All files (*)")
        if not path:
            return
        try:
            look, img, name, simg = read_theme_file(path)
        except (OSError, ValueError):
            QMessageBox.warning(self, "ClickersKey", "That file is not a ClickersKey theme file.")
            return
        if self.cur_theme != "custom":
            self.stash_theme(self.cur_theme)
            self.cur_theme = "custom"
        e = self.new_entry(look)
        e["tex_dirty"] = True                       # the loaded look replaces any old texture
        if img is not None:
            e["tex_image"] = img
            e["tex_pixmap"] = QPixmap.fromImage(img)
        else:
            e["tex_pixmap"] = None
            e["tex_path"] = ""
        e["stex_dirty"] = True
        if simg is not None:
            e["stex_image"] = simg
            e["stex_pixmap"] = QPixmap.fromImage(simg)
        else:
            e["stex_pixmap"] = None
            e["stex_path"] = ""
        if e["globe_schedule"]:
            e["tex_path"] = scheduled_path(e["globe_schedule"])
            e["tex_pixmap"] = load_texture(e["tex_path"])
        self.theme_store["custom"] = e
        self.theme_file = path
        self.set_theme("custom")
        self.lb_theme_file.setText("Loaded: " + name)
        self.apply_theme("custom")

    def transp_moved(self, v):
        self.lb_transp.setText("%d%%" % v)
        self.update_preview()

    def pick_texture(self):
        entries = [list(x) for x in self.schedule]
        if not entries and self.tex_pixmap is not None:      # an existing single picture becomes SL 01
            path = save_sched_image(self.tex_pixmap.toImage())
            if path:
                entries = [[9 * 60, path]]
        dlg = ScheduleDialog(self, entries)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.schedule = clean_schedule(dlg.entries)
        if len(self.schedule) == 1:                      # one picture: a plain .json theme
            self.tex_pixmap = load_texture(self.schedule[0][1])
            self.tex_image, self.tex_dirty = self.tex_pixmap.toImage(), True
            self.schedule, self.tex_path = [], ""
            self.c_tex.set_pixmap(self.tex_pixmap)
            self.update_preview()
            return
        self.tex_path = scheduled_path(self.schedule)
        self.tex_pixmap = load_texture(self.tex_path)
        self.tex_image, self.tex_dirty = None, not self.schedule
        self.c_tex.set_pixmap(self.tex_pixmap)
        self.update_preview()

    def pick_sphere_texture(self):
        if self.stex_image is not None:
            existing = self.stex_image
        elif self.stex_pixmap is not None:
            existing = self.stex_pixmap.toImage()
        else:
            existing = None
        dlg = TextureDialog(self, existing, "Sphere texture", SPH_ASPECT)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.removed:
            self.stex_image, self.stex_pixmap = None, None
        else:
            self.stex_image = dlg.result_image
            self.stex_pixmap = QPixmap.fromImage(self.stex_image)
        self.stex_dirty = True
        self.c_stex.set_pixmap(self.stex_pixmap)
        self.update_preview()

    def persist_sphere_texture(self, tid, e):
        """Writes theme tid's sphere texture to the config folder if it changed; returns its path."""
        path = sphere_texture_path(tid)
        if e["stex_dirty"]:
            e["stex_dirty"] = False
            if e["stex_pixmap"] is None:
                try:
                    os.remove(path)
                except OSError:
                    pass
                e["stex_path"] = ""
            else:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                if e["stex_image"] is not None and e["stex_image"].save(path, "PNG"):
                    e["stex_path"] = path
            e["stex_image"] = None
            _tex_cache.clear()
        return e["stex_path"]

    def persist_texture(self, tid, e):
        """Writes theme tid's texture to the config folder if it changed; returns its path."""
        path = theme_texture_path(tid)
        if e["tex_dirty"]:
            e["tex_dirty"] = False
            if e["tex_pixmap"] is None:
                try:
                    os.remove(path)
                except OSError:
                    pass
                e["tex_path"] = ""
            else:
                os.makedirs(CONFIG_DIR, exist_ok=True)
                if e["tex_image"] is not None and e["tex_image"].save(path, "PNG"):
                    e["tex_path"] = path
            e["tex_image"] = None
            _tex_cache.clear()
        return e["tex_path"]

    def size_moved(self, kind, v, lb):
        lb.setText("%d%%" % v)
        self.preview_kind = kind
        self.update_preview()

    def rebuild_stairs_circles(self):
        labels = stairs_labels(len(self.items))
        if getattr(self, "_stairs_built", False) and \
                labels == [lb for lb, _ in self.stairs_widgets]:
            return
        if getattr(self, "_stairs_built", False):       # keep what was picked so far
            for lb0, cc0 in self.stairs_widgets:
                self.stairs_cols[lb0] = cc0.color.name()
        self._stairs_built = True
        self.stairs_widgets = [(lb, _Swatch(self.stairs_cols.get(lb, self.stairs_base)))
                               for lb in labels]
        self.stairs_picker.set_items(self.stairs_widgets)

    def current_style(self):
        cfg = {"slot_start": self.c_start.color.name(), "slot_end": self.c_end.color.name(),
               "globe_color": self.c_globe.color.name(),
               "globe_transparency": self.sl_transp.value(),
               "slot_transparency": self.sl_slot_t.value(),
               "stairs_transparency": self.sl_stairs_t.value(),
               "sphere_transparency": self.sl_sphere_t.value(),
               "font_color": "dark" if self.rb_font_dark.isChecked() else "white",
               "stairs_color": self.stairs_base,
               "sphere_color": self.c_sphere.color.name(), "sphere_gap": self.sl_gap.value(),
               "sphere_spotlight": self.ck_spot.isChecked(),
               "follow_system_font": self.ck_follow.isChecked(),
               "stairs_colors": {lb: cc.color.name() for lb, cc in self.stairs_widgets}}
        st = Style(cfg)
        st.tex = self.tex_pixmap
        st.stex = self.stex_pixmap
        return st

    def mirror_page(self, v):
        self.sp_page_b.blockSignals(True)
        self.sp_page_b.setValue(v)
        self.sp_page_b.blockSignals(False)

    def update_preview(self, *_):
        refresh_clip()
        self.rebuild_stairs_circles()
        acts = build_tuples(self.items)
        pages = build_pages(acts, self.stairs_rank())
        self.sp_page.setRange(1, len(pages))
        ring = pages[min(self.sp_page.value(), len(pages)) - 1]
        pct = self.sl_touch.value() if self.preview_kind == "touchpad" else self.sl_mouse.value()
        inner = self.sl_in_touch.value() if self.preview_kind == "touchpad" else self.sl_in_mouse.value()
        style = self.current_style()
        self.preview.show_state(ring, style, pct, inner)
        self.sp_page_b.blockSignals(True)
        self.sp_page_b.setRange(1, len(pages))
        self.sp_page_b.setValue(self.sp_page.value())
        self.sp_page_b.blockSignals(False)
        self.preview_b.show_state(ring, style, pct, inner)

    # ================= slot list handling
    def refresh_list(self, select=None):
        self.renumber_clips()
        self._loading = True
        self.list.clear()
        for i, a in enumerate(self.items, 1):
            self.list.addItem("%d   %s" % (i, a["label"].strip() or auto_label(a)))
        self._loading = False
        n = len(self.items)
        pages = len(build_pages([("x", [])] * n, self.stairs_rank()))
        self.counter.setText("%d slots  -  %d page%s" % (n, pages, "" if pages == 1 else "s"))
        if select is not None and n:
            self.list.setCurrentRow(max(0, min(select, n - 1)))
        elif not n:
            self.load_row(-1)
        self.update_preview()

    def load_row(self, row):
        if self._loading:
            return
        self._loading = True
        ok = 0 <= row < len(self.items)
        for w in (self.ed_keys, self.ed_title, self.ed_title_k, self.ed_cmd, self.btn_rec,
                  self.ck_clip, self.btn_add_act):
            w.setEnabled(ok)
        if ok:
            a = self.items[row]
            self.ed_keys.setText(a["keys"])
            self.ed_title.setText(a["label"])
            self.ed_title_k.setText(a["label"])
            self.ed_cmd.setText(a["cmd"])
            self.ck_clip.setChecked(bool(a.get("clip")))
            for e in (self.ed_keys, self.ed_title, self.ed_title_k, self.ed_cmd):
                e.setCursorPosition(0)               # long text starts at its beginning
            self.show_click_info(a)
        else:
            for w in (self.ed_keys, self.ed_title, self.ed_title_k, self.ed_cmd):
                w.setText("")
            self.ck_clip.setChecked(False)
            self.lb_click.setText("")
        self._loading = False

    def show_click_info(self, a):
        if a.get("click") and a["click"].get("here"):
            self.lb_click.setText("Built in: a middle-click right where the pointer is. In programs that "
                                  "have AutoScroll (Firefox: turn on general.autoScroll in about:config) "
                                  "it starts it, click again to stop. Typing a key stroke or command "
                                  "here replaces it.")
        elif a.get("click"):
            how = "found again by its name (accessibility)" if a["click"].get("ctl") \
                else "found again by its position in the window"
            self.lb_click.setText("Recorded: %s, %s. Typing a key stroke or command here "
                                  "replaces it." % (describe_click(a["click"]), how))
        else:
            self.lb_click.setText("")

    def form_changed(self, *_):
        row = self.list.currentRow()
        if self._loading or not (0 <= row < len(self.items)):
            return
        self.push_undo(("edit", row))
        a = self.items[row]
        was_clip = bool(a.get("clip"))
        a["keys"] = self.ed_keys.text()
        a["label"] = self.ed_title.text()
        a["cmd"] = self.ed_cmd.text()
        if self.ck_clip.isChecked():
            a["clip"] = True
            if not was_clip:
                a["label"] = ""                   # it renames itself: Clipboard 1, 2, 3 ...
        else:
            a.pop("clip", None)
        if a["cmd"].strip():
            a["type"] = "cmd"
            a.pop("click", None)
        elif a["keys"].strip():
            a["type"] = "keys"
            a.pop("click", None)
        else:
            a["type"] = "click" if a.get("click") else "keys"
        self.show_click_info(a)
        self.renumber_clips()
        self.sync_list_text()
        if self.ed_title.text() != a["label"]:
            self.ed_title.setText(a["label"])
            self.ed_title_k.setText(a["label"])
        self.update_preview()

    def renumber_clips(self):
        """Clipboard slots name themselves Clipboard 1, 2, 3 ... in slot order. A title you
        typed yourself is left alone; a slot that stops being a clipboard loses its number."""
        n = 0
        for a in self.items:
            lab = a["label"].strip()
            auto = (not lab) or re.fullmatch(r"Clipboard \d+", lab) is not None
            if a.get("clip"):
                n += 1
                if auto:
                    a["label"] = "Clipboard %d" % n
            elif re.fullmatch(r"Clipboard \d+", lab):
                a["label"] = ""

    def sync_list_text(self):
        for i, a in enumerate(self.items):
            it = self.list.item(i)
            if it is not None:
                it.setText("%d   %s" % (i + 1, a["label"].strip() or auto_label(a)))

    # ================= actions box and profiles
    def apply_act_rules(self):
        """The middle button as globe trigger rules out both other ways of using the buttons:
        the long middle hold, and Left+Right together (a touchpad reads that as a middle press)."""
        mid = (self.act_button == 2)
        if mid:
            self.ck_chord.setChecked(False)
        self.ck_chord.setEnabled(not mid)
        self.ck_chord.setToolTip(
            "Press the left and right mouse buttons together to turn ClickersKey on or off at once"
            + ("\nNot available while the middle wheel button opens the globe: a touchpad reads "
               "Left+Right as a middle press. Use the shortcut key or the tray icon." if mid else ""))

    def middle_hold_clicked(self, on):
        if on and self.act_button == 2:
            self.stop_btn_record()
            self.act_button = 3
            self.ed_btn.setText(btn_name(3))
            self.apply_act_rules()

    def stay_toggled(self, on):
        """Without "Stays on screen" the globe needs a mouse key, so "null" only exists with it."""
        if not on and self.act_button == 0:
            self.stop_btn_record()
            self.act_button = 3
            self.ed_btn.setText(btn_name(3))
            self.apply_act_rules()

    def reset_btn(self):
        self.stop_btn_record()
        self.act_button = 0 if self.ck_stay.isChecked() else 2   # null: only the on-screen globe
        self.ed_btn.setText(btn_name(self.act_button))
        self.apply_act_rules()

    def toggle_btn_record(self):
        global RECORDING_BTN
        if self.btn_recorder is not None:
            self.stop_btn_record()
            self.ed_btn.setText(btn_name(self.act_button))
            return
        RECORDING_BTN = True
        r = ButtonRecorder()
        r.got.connect(self.btn_got)
        r.note.connect(self.ed_btn.setText)
        r.cancelled.connect(self.btn_cancelled)
        self.btn_recorder = r
        self.btn_btn_rec.setText("Cancel")
        self.ed_btn.setText("Press the mouse button...")
        r.start()

    def toggle_tbtn_record(self):
        if self.tbtn_recorder is not None:
            self.stop_tbtn_record()
            return
        self.hotkey_pause(True)                 # let go of the button so it can be recorded
        r = ButtonRecorder(extra_only=True)
        r.got.connect(self.tbtn_got)
        r.note.connect(self.ed_tbtn.setText)
        r.cancelled.connect(lambda _t: self.stop_tbtn_record())
        self.tbtn_recorder = r
        self.btn_rec_tbtn.setText("Cancel")
        self.ed_tbtn.setText("Press the mouse button...")
        r.start()

    def stop_tbtn_record(self):
        if self.tbtn_recorder is not None:
            r, self.tbtn_recorder = self.tbtn_recorder, None
            r.stop()
            self.hotkey_pause(False)
        self.btn_rec_tbtn.setText("Record")
        self.ed_tbtn.setText(btn_name(self.toggle_button) if self.toggle_button else "")

    @pyqtSlot(int)
    def tbtn_got(self, n):
        if n == self.act_button:
            self.stop_tbtn_record()
            self.ed_tbtn.setText("Already opens the globe")
            QTimer.singleShot(2000, lambda: self.tbtn_recorder is None and self.ed_tbtn.setText(
                btn_name(self.toggle_button) if self.toggle_button else ""))
            return
        self.toggle_button = n
        self.stop_tbtn_record()

    def clear_tbtn(self):
        self.toggle_button = 0
        self.stop_tbtn_record()

    def stop_btn_record(self):
        global RECORDING_BTN
        RECORDING_BTN = False
        if self.btn_recorder is not None:
            r, self.btn_recorder = self.btn_recorder, None
            r.stop()
        self.btn_btn_rec.setText("Record")

    @pyqtSlot(int)
    def btn_got(self, n):
        self.stop_btn_record()
        if n == self.toggle_button:
            self.ed_btn.setText("Already turns on / off")
            QTimer.singleShot(2000, lambda: self.btn_recorder is None and
                              self.ed_btn.setText(btn_name(self.act_button)))
            return
        self.act_button = n
        self.ed_btn.setText(btn_name(n))
        if n == 2:                                  # the middle button now opens the globe
            self.ck_middle.setChecked(False)
        self.apply_act_rules()

    @pyqtSlot(str)
    def btn_cancelled(self, text):
        self.stop_btn_record()
        self.ed_btn.setText(btn_name(self.act_button))

    def all_actions(self):
        return self.pool + self.recorded

    def refresh_pool(self, select=0):
        self.lb_profile.setText("Profile: %s" % self.profile_name)
        self.act_list.setToolTip("Your own actions (recorded or added from a slot) are listed at the end")
        self.act_list.clear()
        for a in self.pool:
            self.act_list.addItem(a["label"].strip() or auto_label(a))
        for a in self.recorded:
            self.act_list.addItem((a["label"].strip() or auto_label(a)) + "   (yours)")
        if self.pool or self.recorded:
            self.act_list.setCurrentRow(max(0, min(select, self.act_list.count() - 1)))
        self.btn_pdel.setEnabled(self.profile_name != DEFAULT_PROFILE)

    def act_menu(self, pos):
        r = self.act_list.row(self.act_list.itemAt(pos)) if self.act_list.itemAt(pos) else -1
        if r < len(self.pool):
            return                                   # profile actions are removed via profiles
        m = QMenu(self)
        a = m.addAction("Remove this action")
        if m.exec(self.act_list.mapToGlobal(pos)) == a:
            del self.recorded[r - len(self.pool)]
            self.refresh_pool(select=r)
            self.persist()

    def action_delete(self):
        r = self.act_list.currentRow()
        if not (0 <= r < len(self.all_actions())):
            return
        if r >= len(self.pool):                       # a recorded action
            del self.recorded[r - len(self.pool)]
            self.refresh_pool(select=r)
            self.persist()
            return
        if self.profile_name == DEFAULT_PROFILE:
            QMessageBox.information(self, "ClickersKey",
                                    "The actions of the Default profile cannot be deleted.")
            return
        del self.pool[r]                              # an action of a saved profile
        try:
            save_profile(self.profile_name, self.pool)
        except OSError as e:
            QMessageBox.warning(self, "ClickersKey", "Could not update the profile: %s" % e)
        self.refresh_pool(select=r)

    def add_recorded(self, action):
        self.recorded.append(clean_action(action))
        self.refresh_pool(select=len(self.pool) + len(self.recorded) - 1)
        self.persist()

    def add_to_actions(self):
        row = self.list.currentRow()
        if not (0 <= row < len(self.items)):
            return
        a = clean_action(json.loads(json.dumps(self.items[row])))
        if not (a["keys"].strip() or a["cmd"].strip() or a["label"].strip()
                or a.get("click") or a.get("clip")):
            QMessageBox.information(self, "ClickersKey",
                                    "Nothing to add yet: type a title, a key stroke or a command.")
            return
        if not a["label"].strip():
            a["label"] = auto_label(a)
        allacts = self.all_actions()
        for i, x in enumerate(allacts):
            if clean_action(x) == a:
                self.act_list.setCurrentRow(i)
                QMessageBox.information(self, "ClickersKey",
                                        "\"%s\" is already in the Actions box." % a["label"])
                return
        self.add_recorded(a)                          # appended, saved, and selected in the box

    # ================= undo / redo of the slot list (Ctrl+Z, Ctrl+Y)
    def snap(self):
        return json.loads(json.dumps(self.items)), self.list.currentRow()

    def push_undo(self, kind=None):
        """Remember the slots as they are now, before a change. A burst of typing in one slot
        (same kind, under 1.5 s apart) counts as a single step."""
        now = time.monotonic()
        if kind is not None and kind == self._undo_kind and now - self._undo_t < 1.5:
            self._undo_t = now
            return
        self.undo_stack.append(self.snap())
        del self.undo_stack[:-100]
        self.redo_stack = []
        self._undo_kind, self._undo_t = kind, now

    def restore_slots(self, state):
        items, row = state
        self.items = items
        self._undo_kind = None
        self.refresh_list(select=row)
        self.load_row(self.list.currentRow())

    def undo(self):
        if self.undo_stack and not self.recording:
            self.redo_stack.append(self.snap())
            self.restore_slots(self.undo_stack.pop())

    def redo(self):
        if self.redo_stack and not self.recording:
            self.undo_stack.append(self.snap())
            self.restore_slots(self.redo_stack.pop())

    def selected_rows(self, lst):
        return sorted({lst.row(i) for i in lst.selectedItems()})

    def slot_is_typed(self, row, allacts):
        """True if the slot holds something typed that is not saved as an action (it would be lost)."""
        cur = clean_action(self.items[row])
        known = any(clean_action(x) == cur for x in allacts)
        empty = not (cur["keys"].strip() or cur["cmd"].strip() or cur["label"].strip()
                     or cur.get("click") or cur.get("clip"))
        return not known and not empty

    def assign_many(self, new, allacts):
        """Several actions selected in the Actions box. With 2 or more slots selected, they go
        into those slots in order (leftover actions are added at the end). Otherwise they all
        become new slots at the end."""
        srows = [r for r in self.selected_rows(self.list) if 0 <= r < len(self.items)]
        if len(srows) >= 2:
            pairs = list(zip(srows, new))
            lost = [row + 1 for row, _ in pairs if self.slot_is_typed(row, allacts)]
            if lost:
                ask = QMessageBox.question(
                    self, "ClickersKey",
                    "Replace %d slot%s (%s) that hold something you typed?\n\nTheir titles and "
                    "commands will be lost. Use \"Add to Actions\" first to keep them." %
                    (len(lost), "" if len(lost) == 1 else "s", ", ".join(str(n) for n in lost)))
                if ask != QMessageBox.StandardButton.Yes:
                    return
            self.push_undo()
            for row, a in pairs:
                self.items[row] = a
            self.items.extend(new[len(pairs):])
            rows = [row for row, _ in pairs] + list(range(len(self.items) - (len(new) - len(pairs)),
                                                           len(self.items)))
            show = rows                          # the filled slots stay selected
        else:
            self.push_undo()
            start = len(self.items)
            self.items.extend(new)
            rows = list(range(start, len(self.items)))
            show = rows[:1]                      # only the first new slot: Assign again adds again
        self.refresh_list(select=rows[0])
        for r in show:
            self.list.item(r).setSelected(True)
        self.load_row(rows[0])

    def assign_item(self):
        allacts = self.all_actions()
        arows = [r for r in self.selected_rows(self.act_list) if 0 <= r < len(allacts)]
        if len(arows) > 1:
            self.assign_many([json.loads(json.dumps(allacts[r])) for r in arows], allacts)
            return
        r = arows[0] if arows else self.act_list.currentRow()
        if not (0 <= r < len(allacts)):
            return
        new = json.loads(json.dumps(allacts[r]))
        row = self.list.currentRow()
        if 0 <= row < len(self.items):
            cur = clean_action(self.items[row])
            known = any(clean_action(x) == cur for x in allacts)
            empty = not (cur["keys"].strip() or cur["cmd"].strip() or cur["label"].strip()
                         or cur.get("click") or cur.get("clip"))
            if not known and not empty:               # the slot holds something you typed
                name = cur["label"].strip() or auto_label(cur)
                ask = QMessageBox.question(
                    self, "ClickersKey",
                    "Replace slot %d (%s) with \"%s\"?\n\nThe title and command in this slot "
                    "will be lost. Use \"Add to Actions\" first to keep them." %
                    (row + 1, name, allacts[r]["label"].strip() or auto_label(allacts[r])))
                if ask != QMessageBox.StandardButton.Yes:
                    return
            self.push_undo()
            self.items[row] = new                   # fills the selected slot
        else:
            self.push_undo()
            self.items.append(new)                  # no slot selected: becomes a new slot
            row = len(self.items) - 1
        self.refresh_list(select=row)
        self.load_row(row)                           # always show the assigned slot's fields

    def profile_save(self):
        used = [json.loads(json.dumps(a)) for a in self.items
                if a["keys"].strip() or a["cmd"].strip() or a.get("click") or a.get("clip")
                or a["label"].strip()]
        if not used:
            QMessageBox.information(self, "ClickersKey", "There are no slots in use to save.")
            return
        dlg = ProfileDialog(self, "save", self.profile_name)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.name:
            return
        if dlg.file_path:             # "Save to file": a copy anywhere; the saved profiles stay as they are
            try:
                write_profile_file(dlg.file_path, dlg.name, used)
            except OSError as e:
                QMessageBox.warning(self, "ClickersKey", "Could not save the file: %s" % e)
            return
        try:
            save_profile(dlg.name, used)
        except OSError as e:
            QMessageBox.warning(self, "ClickersKey", "Could not save the profile: %s" % e)
            return
        self.profile_name, self.pool = dlg.name, used
        self.refresh_pool()
        self.profiles_changed()

    def profile_load(self):
        dlg = ProfileDialog(self, "load", self.profile_name)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if dlg.file_path:
            name = import_profile_file(dlg.file_path)
            if name is None:
                QMessageBox.warning(self, "ClickersKey", "That file is not a readable profile.")
                return
            dlg.name = name
        if not dlg.name:
            return
        acts = load_profile(dlg.name)
        if acts is None:
            QMessageBox.warning(self, "ClickersKey", "That profile could not be read.")
            return
        self.profile_name, self.pool = dlg.name, acts
        self.refresh_pool()
        self.profiles_changed()

    def profile_delete(self):
        dlg = ProfileDialog(self, "delete", self.profile_name)
        if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.name or dlg.name == DEFAULT_PROFILE:
            return
        delete_profile(dlg.name)
        if dlg.name == self.profile_name:           # the loaded one is gone: back to Default
            self.profile_name = DEFAULT_PROFILE
            self.pool = load_profile(DEFAULT_PROFILE)
            self.refresh_pool()
        self.profiles_changed()

    def add_item(self):
        self.push_undo()
        self.items.append({"label": "", "type": "keys", "keys": "", "cmd": ""})
        self.refresh_list(select=len(self.items) - 1)
        self.ed_keys.setFocus()

    def del_item(self):
        rows = [r for r in self.selected_rows(self.list) if 0 <= r < len(self.items)]
        if not rows:
            rows = [self.list.currentRow()]
        rows = [r for r in rows if 0 <= r < len(self.items)]
        if not rows:
            return
        self.push_undo()
        for r in reversed(rows):                     # all the selected slots go at once
            del self.items[r]
        self.refresh_list(select=rows[0])

    def move_item(self, d):
        rows = [r for r in self.selected_rows(self.list) if 0 <= r < len(self.items)]
        if not rows:
            rows = [r for r in (self.list.currentRow(),) if 0 <= r < len(self.items)]
        if not rows:
            return
        if rows[0] + d < 0 or rows[-1] + d >= len(self.items):
            return                                   # the group is at the end already: stays put
        self.push_undo()
        for r in (rows if d < 0 else reversed(rows)):    # every selected slot moves one step together
            self.items[r], self.items[r + d] = self.items[r + d], self.items[r]
        self.refresh_list(select=rows[0] + d)
        for r in rows:
            self.list.item(r + d).setSelected(True)

    # ================= key recording
    def toggle_record(self, target=None):
        if self.recording:                      # stop
            was = self.rec_target
            self.recording = False
            for sc in self.undo_shortcuts:
                sc.setEnabled(True)
            self.rec_target = None
            self.releaseKeyboard()
            self.btn_rec.setText("Record")
            self.btn_rec_hot.setText("Record")
            if was is self.ed_toggle:
                self.hotkey_pause(False)
            return
        self.recording = True
        for sc in self.undo_shortcuts:
            sc.setEnabled(False)
        self.rec_target = target or self.ed_keys
        (self.btn_rec_hot if self.rec_target is self.ed_toggle else self.btn_rec).setText("Press keys...")
        if self.rec_target is self.ed_toggle:
            self.hotkey_pause(True)             # release the shortcut so it can be recorded
        self.grabKeyboard()

    def keyPressEvent(self, ev):
        if self.recording:
            ks = keysyms_from_event(ev)
            if ks:
                target = self.rec_target
                target.setText("+".join(ks))
                if target is self.ed_keys:
                    self.form_changed()
                self.toggle_record()
            return
        super().keyPressEvent(ev)

    # ================= save / close
    def save(self):
        cfg = self.collect_cfg()
        if cfg is not None:
            self.stairs_cols = dict(cfg["stairs_colors"])
            self.on_save(cfg)

    def collect_cfg(self):
        """Checks the window and returns the whole config (None if something is wrong)."""
        for a in self.items:
            name = a["label"] or auto_label(a)
            if a.get("clip") or a["cmd"].strip() or (a.get("type") == "click" and a.get("click")):
                continue
            if not a["keys"].strip() and a["label"].strip():
                continue                                  # a title alone is fine: the slot just has a name
            toks = [t.strip() for t in a["keys"].split("+") if t.strip()]
            bad = [t for t in toks if XK.string_to_keysym(t) == 0]
            if not toks or bad:
                QMessageBox.warning(self, "ClickersKey",
                                    "Slot \"%s\": unknown or empty key (%s)." %
                                    (name, ", ".join(bad) or "nothing set"))
                return None
        tk = self.ed_toggle.text().strip()
        if tk:
            toks = [t.strip() for t in tk.split("+") if t.strip()]
            bad = [t for t in toks if XK.string_to_keysym(t) == 0]
            if bad or all(t in _MOD_MASKS for t in toks):
                QMessageBox.warning(self, "ClickersKey",
                                    "Turn on/off shortcut: unknown or incomplete key (%s)." %
                                    (", ".join(bad) or tk))
                return None
        self.stash_theme(self.cur_theme)
        ts = {}
        for tid, e in self.theme_store.items():
            ts[tid] = {"slot_start": e["slot_start"], "slot_end": e["slot_end"],
                       "globe_color": e["globe_color"],
                       "globe_texture": "" if e["globe_schedule"] else self.persist_texture(tid, e),
                       "globe_schedule": e["globe_schedule"],
                       "globe_transparency": e["globe_transparency"],
                       "slot_transparency": e["slot_transparency"],
                       "stairs_transparency": e["stairs_transparency"],
                       "sphere_transparency": e["sphere_transparency"],
                       "font_color": e["font_color"], "stairs_color": e["stairs_color"],
                       "sphere_color": e["sphere_color"], "sphere_gap": e["sphere_gap"],
                       "sphere_texture": self.persist_sphere_texture(tid, e),
                       "sphere_spotlight": bool(e.get("sphere_spotlight", True)),
                       "stairs_colors": dict(e["stairs_colors"])}
        act = ts[self.cur_theme]
        self.tex_path, self.tex_image, self.tex_dirty = (scheduled_path(act["globe_schedule"])
                                                        or act["globe_texture"]), None, False
        self.stex_path, self.stex_image, self.stex_dirty = act["sphere_texture"], None, False
        cfg = {"look_rev": 1, "hold_ms": self.sp_hold.value(), "stairs_rest_ms": self.sp_dwell.value(),
               "stairs_slot": self.cb_stairs.currentData(),
               "slot_start": self.c_start.color.name(),
               "slot_end": self.c_end.color.name(),
               "globe_color": self.c_globe.color.name(),
               "globe_texture": act["globe_texture"], "globe_schedule": act["globe_schedule"],
               "sphere_texture": act["sphere_texture"],
               "sphere_spotlight": act["sphere_spotlight"],
               "theme": self.cur_theme, "theme_file": self.theme_file,
               "theme_settings": ts,
               "slot_transparency": act["slot_transparency"],
               "stairs_transparency": act["stairs_transparency"],
               "sphere_transparency": act["sphere_transparency"],
               "font_color": act["font_color"], "stairs_color": act["stairs_color"],
               "globe_transparency": self.sl_transp.value(),
               "sphere_color": self.c_sphere.color.name(), "sphere_gap": self.sl_gap.value(),
               "stairs_colors": {lb: cc.color.name() for lb, cc in self.stairs_widgets},
               "toggle_key": self.ed_toggle.text().strip(),
               "stay_on_screen": self.ck_stay.isChecked(),
               "follow_system_font": self.ck_follow.isChecked(),
               "middle_hold": self.ck_middle.isChecked() and self.act_button != 2,
               "chord_toggle": self.ck_chord.isChecked() and self.act_button != 2,
               "middle_hold_ms": self.sp_middle.value(),
               "size_mouse": self.sl_mouse.value(), "size_touchpad": self.sl_touch.value(),
               "inner_mouse": self.sl_in_mouse.value(), "inner_touchpad": self.sl_in_touch.value(),
               "pointer_mode": self.cb_mode.currentData(),
               "ui_dark": self.ui_dark,
               "profile": self.profile_name,
               "activation_button": self.act_button if (self.act_button or self.ck_stay.isChecked()) else 3,
               "toggle_button": self.toggle_button,
               "recorded": [json.loads(json.dumps(a)) for a in self.recorded],
               "actions": [dict(a) for a in self.items]}
        return cfg

    def reset_to_default(self):
        if QMessageBox.question(
                self, "ClickersKey",
                "Put every setting on this tab (looks, themes, sizes, timing, shortcut keys) "
                "back to its default?\n\nYour slots and actions are kept.") != QMessageBox.StandardButton.Yes:
            return
        cur = self.collect_cfg()
        if cur is None:
            return
        data = {k: cur[k] for k in ("actions", "stairs_slot", "recorded", "profile") if k in cur}
        for f in (glob.glob(os.path.join(CONFIG_DIR, "globe_texture*.png")) +
                  glob.glob(os.path.join(CONFIG_DIR, "sphere_texture*.png"))):
            try:
                os.remove(f)
            except OSError:
                pass
        _tex_cache.clear()
        self.on_import(data)

    def show_about(self):
        box = QMessageBox(self)
        box.setWindowTitle("About ClickersKey")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            "<b>Clicker'skey %s (Based on %s)</b><hr>"
            "<i>Hold right-click, flick, release.</i><br><br>"
            "Your few most-used keys, one flick away from the mouse.<br>"
            "<ul>"
            "<li><b>One gesture:</b> hold the right button, flick toward a slot on the globe, "
            "release to fire it. Release in the middle to cancel.</li>"
            "<li><b>Keys, shortcuts and commands:</b> F11, Esc, Alt+Tab, your own commands, "
            "or a recorded click.</li>"
            "<li><b>Clipboard history:</b> slots can paste your last copied items.</li>"
            "<li><b>More than six?</b> Use the stairs slot for the next page, "
            "or turn the mouse wheel to rotate the actions.</li>"
            "<li><b>Mouse or touchpad:</b> the globe size follows the device you use.</li>"
            "<li><b>Your look:</b> colours, transparency, textures and ready-made themes.</li>"
            "<li><b>Always at hand:</b> turn it on or off with a key, the middle button, "
            "or Left+Right together.</li>"
            "</ul>"
            "Made by Ibrahim.<br><br>"
            "Copyright &copy; 2026 Ibrahim<br>"
            "License: GNU General Public License v3 or later (GPL-3.0-or-later).<br>"
            "<small>This program comes with ABSOLUTELY NO WARRANTY. It is free software: "
            "you may redistribute and modify it under the terms of the GPL.</small>" % (APP_VERSION, QTimer.__module__.split(".")[0]))
        donate_btn = box.addButton("Donate", QMessageBox.ButtonRole.ActionRole)     # left of License
        lic_btn = box.addButton("License...", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.setDefaultButton(box.button(QMessageBox.StandardButton.Ok))
        box.setEscapeButton(box.button(QMessageBox.StandardButton.Ok))   # enables the X and Esc
        box.exec()
        if box.clickedButton() is donate_btn:
            self.open_donate_page()
        elif box.clickedButton() is lic_btn:
            self.show_license()

    def open_donate_page(self):
        url = "https://jackibrahim.itch.io/clickers-key"
        if PYQT == 6:
            from PyQt6.QtCore import QUrl
        else:
            from PyQt5.QtCore import QUrl
        if PYQT == 6:
            from PyQt6.QtGui import QDesktopServices
        else:
            from PyQt5.QtGui import QDesktopServices
        if not QDesktopServices.openUrl(QUrl(url)):
            import webbrowser
            webbrowser.open(url)

    def show_license(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("ClickersKey - License")
        dlg.resize(640, 520)
        lay = QVBoxLayout(dlg)
        view = QTextBrowser()
        view.setOpenExternalLinks(True)
        full = ""
        for path in ("/usr/share/common-licenses/GPL-3",
                     "/usr/share/doc/clickerskey/LICENSE"):
            try:
                with open(path, encoding="utf-8") as f:
                    full = f.read()
                break
            except OSError:
                pass
        if not full:
            full = ("The full text of the GNU General Public License, version 3, "
                    "is available at https://www.gnu.org/licenses/gpl-3.0.html")
        head = (
            "ClickersKey %s\n"
            "Copyright (C) 2026 Ibrahim\n\n"
            "This program is free software: you can redistribute it and/or modify "
            "it under the terms of the GNU General Public License as published by "
            "the Free Software Foundation, either version 3 of the License, or "
            "(at your option) any later version.\n\n"
            "This program is distributed in the hope that it will be useful, "
            "but WITHOUT ANY WARRANTY; without even the implied warranty of "
            "MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU "
            "General Public License for more details.\n\n"
            "You should have received a copy of the GNU General Public License "
            "along with this program. If not, see https://www.gnu.org/licenses/.\n\n"
            "Third-party components (installed separately, not bundled):\n"
            "  - PyQt6 / PyQt5 - GNU GPL v3 (Riverbank Computing)\n"
            "  - python-xlib - GNU LGPL v2.1 or later\n"
            "  - PyGObject (python3-gi) - GNU LGPL v2.1 or later\n"
            "  - AT-SPI (at-spi2-core) - GNU LGPL v2 or later\n\n"
            "-----------------------------------------------------------\n\n"
        ) % APP_VERSION
        view.setPlainText(head + full)
        lay.addWidget(view)
        btn = QPushButton("Close")
        btn.clicked.connect(dlg.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(btn)
        lay.addLayout(row)
        dlg.exec()

    def export_settings(self):
        cfg = self.collect_cfg()
        if cfg is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export settings", os.path.join(os.path.expanduser("~"), "clickerskey-settings.json"),
            "ClickersKey settings (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        try:
            data = export_data(cfg)
            if any(e.get("globe_schedule") for e in [data] + list(data.get("theme_settings", {}).values())):
                path = path[:-5] + ".ckset"
                if not self.may_replace(path):
                    return
            write_package(path, data)
        except OSError as ex:
            QMessageBox.warning(self, "ClickersKey", "Could not write the file:\n%s" % ex)
            return
        QMessageBox.information(self, "ClickersKey", "Settings exported to:\n" + path)

    def import_settings(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Import settings", os.path.expanduser("~"),
            "ClickersKey settings (*.json *.ckset);;All files (*)")
        if not path:
            return
        try:
            data = read_package(path)
            if not isinstance(data, dict) or not isinstance(data.get("actions"), list):
                raise ValueError("not a settings file")
        except (OSError, ValueError):
            QMessageBox.warning(self, "ClickersKey", "That file is not a ClickersKey settings file.")
            return
        if QMessageBox.question(self, "ClickersKey",
                                "Replace all current settings with the ones in this file?") != QMessageBox.StandardButton.Yes:
            return
        self.on_import(data)

    def closeEvent(self, ev):
        ev.ignore()               # closing only hides it: the app lives in the tray
        self.stop_btn_record()
        self.stop_tbtn_record()
        self.ed_btn.setText(btn_name(self.act_button))
        if self.recording:
            self.toggle_record()
        self.hide()


# ------------------------------------------------------------------ tray / app
SERVER_NAME = "clickerskey-single-instance"


def draw_icon(size, on=True):
    """The globe drawn for the tray - the same picture is the app icon."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    qp = QPainter(pm)
    qp.setRenderHint(QPainter.RenderHint.Antialiasing)
    qp.scale(size / 64.0, size / 64.0)
    qp.setPen(QPen(QColor(255, 255, 255, 200 if on else 90), 2))
    qp.setBrush(QColor(30, 34, 46) if on else QColor(90, 90, 96))
    qp.drawEllipse(QPointF(32, 32), 28, 28)
    qp.setPen(Qt.PenStyle.NoPen)
    for i in range(6):
        col = QColor.fromHsv(int(360 * i / 6), 190, 235) if on else QColor(150, 150, 156)
        qp.setBrush(col)
        a = -90 + 60 * i
        r = QRectF(8, 8, 48, 48)
        path = QPainterPath()
        path.arcMoveTo(r, -(a + 18))
        path.arcTo(r, -(a + 18), 36)
        path.arcTo(QRectF(24, 24, 16, 16), -(a - 18), -36)
        path.closeSubpath()
        qp.drawPath(path)
    qp.end()
    return pm


def make_icon(on):
    icon = QIcon()
    for sz in (16, 22, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(draw_icon(sz, on))
    return icon


def make_icon_files(root):
    """Writes the app icon as PNGs into <root>/<size>x<size>/apps/clickerskey.png (used by build.sh)."""
    for sz in (16, 22, 24, 32, 48, 64, 128, 256):
        d = os.path.join(root, "%dx%d" % (sz, sz), "apps")
        os.makedirs(d, exist_ok=True)
        draw_icon(sz, True).save(os.path.join(d, "clickerskey.png"), "PNG")


class ButtonRecorder(QObject):
    """Waits for the mouse button the person presses next (right or a side button)."""
    got = pyqtSignal(int)
    note = pyqtSignal(str)
    cancelled = pyqtSignal(str)

    def __init__(self, extra_only=False):
        super().__init__()
        self.extra_only = extra_only             # True: only side / gaming mouse buttons (8 and up)
        self.rpipe, self.wpipe = os.pipe()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        try:
            os.write(self.wpipe, b"x")
        except OSError:
            pass
        self.thread.join(1.5)
        for fd in (self.rpipe, self.wpipe):
            try:
                os.close(fd)
            except OSError:
                pass

    def run(self):
        try:
            d = xdisplay.Display()
        except Exception:
            self.cancelled.emit("No display.")
            return
        root = d.screen().root
        esc = 0
        try:
            try:
                xinput.query_version(d)
                xi_opcode = d.query_extension("XInputExtension").major_opcode
                xinput.select_events(root, [(xinput.AllMasterDevices, xinput.RawButtonPressMask)])
                d.sync()
            except Exception:
                self.cancelled.emit("Not available here.")
                return
            esc = d.keysym_to_keycode(XK.string_to_keysym("Escape"))
            for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
                root.grab_key(esc, extra, True, X.GrabModeAsync, X.GrabModeAsync)
            d.sync()
            end = time.monotonic() + 20
            while True:
                while d.pending_events():
                    e = d.next_event()
                    if e.type == X.KeyPress and e.detail == esc:
                        self.cancelled.emit("Cancelled.")
                        return
                    if e.type == 35 and e.extension == xi_opcode and e.evtype == xinput.RawButtonPress:
                        _, _, detail, _ = struct.unpack_from("<HIIH", bytes(e.data), 0)
                        if self.extra_only and detail < 8:
                            self.note.emit("null")
                        elif detail == 1:
                            self.note.emit("Left cannot be used. Press another button.")
                        elif detail in (2, 3) or detail >= 8:
                            self.got.emit(detail)
                            return
                left = end - time.monotonic()
                if left <= 0:
                    self.cancelled.emit("Timed out.")
                    return
                ready, _, _ = select.select([d.fileno(), self.rpipe], [], [], left)
                if self.rpipe in ready:
                    return
        finally:
            try:
                if esc:
                    for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
                        root.ungrab_key(esc, extra)
                d.close()
            except Exception:
                pass


class ActionRecorder(QObject):
    """Waits for ONE mouse click anywhere (left or middle; the click still goes through),
    notes where it landed, and watches for ~1.6 s whether a new application window opened."""
    done = pyqtSignal(object)
    cancelled = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.rpipe, self.wpipe = os.pipe()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        try:
            os.write(self.wpipe, b"x")
        except OSError:
            pass
        self.thread.join(1.5)
        for fd in (self.rpipe, self.wpipe):
            try:
                os.close(fd)
            except OSError:
                pass

    def run(self):
        try:
            d = xdisplay.Display()
        except Exception:
            self.cancelled.emit("Could not connect to the display.")
            return
        esc = 0
        root = d.screen().root
        try:
            try:
                xinput.query_version(d)
                xi_opcode = d.query_extension("XInputExtension").major_opcode
                xinput.select_events(root, [(xinput.AllMasterDevices, xinput.RawButtonPressMask)])
                d.sync()
            except Exception:
                self.cancelled.emit("Mouse recording is not available on this system.")
                return
            esc = d.keysym_to_keycode(XK.string_to_keysym("Escape"))
            for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
                root.grab_key(esc, extra, True, X.GrabModeAsync, X.GrabModeAsync)
            d.sync()
            before = {w.id for w in x_clients(d, root)}

            def poll(timeout):
                end = time.monotonic() + timeout
                while True:
                    while d.pending_events():
                        e = d.next_event()
                        if e.type == X.KeyPress and e.detail == esc:
                            return ("esc", 0)
                        if e.type == 35 and e.extension == xi_opcode and e.evtype == xinput.RawButtonPress:
                            _, _, detail, _ = struct.unpack_from("<HIIH", bytes(e.data), 0)
                            if detail in (1, 2, 3):
                                return ("press", detail)
                    left = end - time.monotonic()
                    if left <= 0:
                        return None
                    ready, _, _ = select.select([d.fileno(), self.rpipe], [], [], left)
                    if self.rpipe in ready:
                        return ("stop", 0)

            deadline = time.monotonic() + 45
            r = poll(45)
            while r and r[0] == "press" and r[1] == ACT_BUTTON:   # the globe trigger button
                r = poll(max(0.1, deadline - time.monotonic()))
            if r is None:
                self.cancelled.emit("Recording timed out.")
                return
            if r[0] == "stop":
                return
            if r[0] == "esc":
                self.cancelled.emit("Recording cancelled.")
                return
            button = r[1]
            q = root.query_pointer()
            x, y = q.root_x, q.root_y
            spec = {"button": button, "double": False, "cls": "", "title": "",
                    "ax": "L", "ay": "T", "dx": 0, "dy": 0, "abs": [x, y]}
            w = x_window_at(d, root, x, y)
            rect = x_rect(d, root, w) if w is not None else None
            if w is not None and rect:
                spec["cls"] = x_class(w)
                spec["title"] = x_title(d, w)
                rx, ry, rw, rh = rect
                spec["ax"] = "L" if x - rx <= rw / 2.0 else "R"
                spec["ay"] = "T" if y - ry <= rh / 2.0 else "B"
                spec["dx"] = (x - rx) if spec["ax"] == "L" else (x - (rx + rw))
                spec["dy"] = (y - ry) if spec["ay"] == "T" else (y - (ry + rh))
            ctl = None
            try:
                atspi_enable()
                ctl = atspi_at(x, y, spec["title"])
            except Exception:
                ctl = None
            if ctl:
                spec["ctl"] = ctl
            r2 = poll(0.4)
            if r2 and r2[0] == "press" and r2[1] == button:
                spec["double"] = True
            elif r2 and r2[0] == "stop":
                return
            elif r2 and r2[0] == "esc":
                self.cancelled.emit("Recording cancelled.")
                return
            launch = None
            t_end = time.monotonic() + 1.6
            while time.monotonic() < t_end and launch is None:
                ready, _, _ = select.select([self.rpipe], [], [], 0.2)
                if ready:
                    return
                for c in x_clients(d, root):
                    if c.id in before:
                        continue
                    pid = x_pid(d, c)
                    if not pid or pid == os.getpid():
                        continue
                    cmd = cmdline_of(pid)
                    if cmd:
                        launch = {"cmd": cmd, "cls": x_class(c), "title": x_title(d, c)}
                        break
            self.done.emit({"click": spec, "launch": launch})
        finally:
            try:
                if esc:
                    for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
                        root.ungrab_key(esc, extra)
                d.close()
            except Exception:
                pass


class RecordDialog(QDialog):
    """Shows what was recorded and lets the user name it before it joins the Actions box."""

    def __init__(self, result):
        super().__init__()
        self.setWindowTitle("Record action")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.spec = result["click"]
        self.launch = result["launch"]
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Recorded. What should this action do?"))
        self.rb_click = QRadioButton(
            ("Control:  %s" % describe_click(self.spec)) if self.spec.get("ctl")
            else ("Click again:  %s" % describe_click(self.spec)))
        self.rb_launch = QRadioButton()
        if self.launch:
            self.rb_launch.setText("Open the program:  %s" % self.launch["cmd"])
            self.rb_launch.setChecked(True)
            lay.addWidget(self.rb_launch)
        else:
            self.rb_click.setChecked(True)
        lay.addWidget(self.rb_click)
        self.ed = QLineEdit()
        self.ed.setPlaceholderText("Title")
        self._default = ""
        self.rb_click.toggled.connect(self.set_default_title)
        self.set_default_title()
        row = QHBoxLayout()
        row.addWidget(QLabel("Title"))
        row.addWidget(self.ed, 1)
        lay.addLayout(row)
        if self.spec.get("ctl"):
            htxt = ("The program shares its controls with the system, so this control is found "
                    "again by its name and role, even if the window moved or its layout changed. "
                    "A control inside a menu that is closed cannot be found.")
        else:
            htxt = ""
        if htxt:
            hint = QLabel(htxt)
            hint.setWordWrap(True)
            lay.addWidget(hint)
        ok = QPushButton("Add to Actions")
        ok.setDefault(True)
        cancel = QPushButton("Cancel")
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(ok)
        brow.addWidget(cancel)
        lay.addLayout(brow)

    def set_default_title(self, *_):
        if self.ed.text().strip() not in ("", self._default):
            return                                   # the user typed their own title
        if self.launch and not self.rb_click.isChecked():
            first = shlex.split(self.launch["cmd"])[0] if self.launch["cmd"] else ""
            name = os.path.basename(first) or self.launch.get("cls") or "Program"
            self._default = name[:1].upper() + name[1:]
        else:
            ctl = self.spec.get("ctl")
            if ctl and ctl.get("name"):
                self._default = ctl["name"][:24]
            else:
                c = self.spec.get("cls") or "Desktop"
                self._default = c[:1].upper() + c[1:] + " click"
        self.ed.setText(self._default)

    def action(self):
        title = self.ed.text().strip() or self._default
        if self.launch and self.rb_launch.isChecked():
            return {"label": title, "type": "cmd", "keys": "", "cmd": self.launch["cmd"]}
        return clean_action({"label": title, "type": "click", "keys": "", "cmd": "",
                             "click": self.spec})


class Toast(QWidget):
    """A small message at the top of the screen: 'ClickersKey ON / OFF'."""
    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool |
                            Qt.WindowType.X11BypassWindowManagerHint | Qt.WindowType.WindowTransparentForInput |
                            Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.label = QLabel(self)
        self.label.setStyleSheet("background: rgba(20,22,30,225); color: white; "
                                 "padding: 10px 20px; border-radius: 12px; "
                                 "font-size: 15px; font-weight: bold;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.label)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_text(self, text, ms=1500):
        self.label.setText(text)
        self.adjustSize()
        geo = QApplication.primaryScreen().geometry()
        self.move(geo.x() + (geo.width() - self.width()) // 2, geo.y() + 70)
        self.show()
        self.timer.start(ms)


class App(QObject):
    def __init__(self, hidden, server):
        super().__init__()
        self.cfg = load_config()
        apply_config(self.cfg)
        self.server = server
        refresh_clip()
        QApplication.clipboard().dataChanged.connect(refresh_clip)    # keeps the clipboard history
        self.server.newConnection.connect(self.on_other_instance)
        self.ctrl = Controller()
        self.ctrl.pin_saver = self.save_pin
        self.toast = Toast()
        self.watcher = None
        self.win = SettingsWindow(self.cfg, self.save_cfg, self.pause_hotkey)
        self.win.persist = self.persist_recorded
        self.win.persist_ui = self.persist_ui
        self.win.on_import = self.import_settings
        self.recorder = None

        self.icon_on = make_icon(True)
        self.icon_off = make_icon(False)
        self.tray = QSystemTrayIcon(self.icon_on)
        self.tray.setToolTip("ClickersKey")
        self.menu = QMenu()
        self.act_toggle = QAction("Turn off", self.menu)
        self.act_toggle.triggered.connect(self.toggle)
        self.act_record = QAction("Record action", self.menu)
        self.act_record.triggered.connect(self.record_action)
        act_settings = QAction("Settings...", self.menu)
        act_settings.triggered.connect(self.show_settings)
        act_restart = QAction("Restart", self.menu)
        act_restart.triggered.connect(self.restart)
        act_quit = QAction("Quit", self.menu)
        act_quit.triggered.connect(self.quit)
        self.profile_menu = QMenu("Profile", self.menu)
        prune_schedule_images(self.cfg)
        self.picked_profile = self.cfg.get("profile", DEFAULT_PROFILE)
        self.menu.addAction(self.act_toggle)
        self.menu.addMenu(self.profile_menu)
        for a in (self.act_record, act_settings, act_restart, act_quit):
            self.menu.addAction(a)
        self.menu.aboutToShow.connect(self.fill_profiles)
        self.win.profiles_changed = self.fill_profiles
        self.fill_profiles()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.on_tray)
        self.tray.show()
        # started by login / Restart (hidden): tray icon only, already activated
        self.start_watcher()
        if not hidden:
            self.show_settings()
        elif not QSystemTrayIcon.isSystemTrayAvailable():
            # at login the panel's tray may not be ready yet: never pop the window up for that,
            # just keep trying to put the icon in the tray for a while
            self._tray_tries = 0
            self._tray_timer = QTimer(self)
            self._tray_timer.timeout.connect(self._retry_tray)
            self._tray_timer.start(1000)

    def _retry_tray(self):
        self._tray_tries += 1
        if QSystemTrayIcon.isSystemTrayAvailable() or self._tray_tries >= 60:
            self._tray_timer.stop()
            self.tray.hide()
            self.tray.show()

    @staticmethod
    def used_slots(actions):
        """Slots in use, in one common form, so two slot lists can be compared."""
        out = [clean_action(a) for a in actions]
        return [a for a in out if a.get("keys") or a.get("cmd") or a.get("click")
                or a.get("clip") or a.get("label")]

    def slot_profile(self):
        """The profile whose functions are in the slots now, or None."""
        now = self.used_slots(self.cfg.get("actions", []))
        names = list_profiles()
        names.sort(key=lambda n: n != self.picked_profile)      # the picked one wins a tie
        for n in names:
            acts = load_profile(n)
            if acts is not None and self.used_slots(acts) == now:
                return n
        return None

    def fill_profiles(self):
        current = self.slot_profile()
        self.profile_menu.clear()
        for name in list_profiles():
            a = QAction(name.replace("&", "&&"), self.profile_menu)   # full name, never shortened
            a.setCheckable(True)
            a.setChecked(name == current)
            a.triggered.connect(lambda _=False, n=name: self.pick_profile(n))
            self.profile_menu.addAction(a)

    def pick_profile(self, name):
        """Replaces every slot with the functions of the chosen profile."""
        acts = load_profile(name)
        if acts is None:
            self.toast.show_text("That profile could not be read")
            return
        if self.slot_profile() is None and self.used_slots(self.cfg.get("actions", [])):
            # the slots are not saved in any profile: keep them before they are replaced
            keep, k = "Unsaved slots", 2
            while keep in list_profiles():
                keep, k = "Unsaved slots %d" % k, k + 1
            try:
                save_profile(keep, self.used_slots(self.cfg["actions"]))
            except OSError:
                self.toast.show_text("Could not keep the current slots, nothing changed", 3000)
                return
        self.picked_profile = name
        cfg = json.loads(json.dumps(self.cfg))
        cfg["actions"] = [dict(a) for a in acts]
        cfg["profile"] = name
        self.save_cfg(cfg)
        w = self.win
        w.push_undo()
        w.items = [dict(a) for a in acts]
        w.profile_name, w.pool = name, [dict(a) for a in acts]
        w.refresh_pool()
        w.refresh_list(select=0)
        self.toast.show_text("Profile: " + name)
        QTimer.singleShot(0, self.fill_profiles)    # not while its own menu item is firing

    def persist_ui(self, dark):
        self.cfg["ui_dark"] = dark
        try:
            save_config(self.cfg)
        except OSError:
            pass

    def persist_recorded(self):
        self.cfg["recorded"] = [json.loads(json.dumps(a)) for a in self.win.recorded]
        try:
            save_config(self.cfg)
        except OSError:
            pass

    def end_recorder(self):
        if self.recorder is not None:
            r, self.recorder = self.recorder, None
            r.stop()
        self.act_record.setText("Record action")
        self.toast.hide()

    @pyqtSlot()
    def record_action(self):
        if self.recorder is not None:                # pressed again: cancel
            self.end_recorder()
            self.toast.show_text("Recording cancelled")
            return
        r = ActionRecorder()
        r.done.connect(self.on_recorded)
        r.cancelled.connect(self.on_record_cancel)
        self.recorder = r
        self.act_record.setText("Cancel recording")
        self.toast.show_text("Recording: click once anywhere  (Esc cancels)", 46000)
        QTimer.singleShot(250, lambda: r.start() if self.recorder is r else None)

    @pyqtSlot(str)
    def on_record_cancel(self, text):
        self.end_recorder()
        self.toast.show_text(text, 2500)

    @pyqtSlot(object)
    def on_recorded(self, result):
        self.end_recorder()
        dlg = RecordDialog(result)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.win.add_recorded(dlg.action())
            self.show_settings()
            self.toast.show_text("Added to Actions")

    def on_tray(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:        # single left click
            self.menu.popup(QCursor.pos())

    def on_other_instance(self):
        sock = self.server.nextPendingConnection()
        if sock:
            sock.close()
        self.show_settings()

    def show_settings(self):
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()

    def watcher_args(self):
        mid = self.cfg.get("middle_hold_ms", 1500) if (self.cfg.get("middle_hold", True)
              and self.cfg.get("activation_button", 3) != 2) else 0
        chord = bool(self.cfg.get("chord_toggle", True)) and self.cfg.get("activation_button", 3) != 2
        return (self.cfg.get("toggle_key", "F9"), mid, chord, self.cfg.get("toggle_button", 0))

    def start_watcher(self):
        if self.watcher is not None:
            return
        w = Watcher(*self.watcher_args())
        w.toggle.connect(self.toggle)
        w.chord_hit.connect(self.on_chord)
        w.problem.connect(self.on_problem)
        w.start()
        self.watcher = w

    def stop_watcher(self):
        if self.watcher is not None:
            w, self.watcher = self.watcher, None
            for sig in (w.toggle, w.chord_hit, w.problem):
                try:
                    sig.disconnect()               # an old watcher can never toggle again
                except TypeError:
                    pass
            w.stop()

    @pyqtSlot()
    def on_chord(self):
        # the saved setting decides, every single time
        if self.cfg.get("chord_toggle", True) and self.cfg.get("activation_button", 3) != 2:
            self.toggle()

    @pyqtSlot(bool)
    def pause_hotkey(self, paused):
        if paused:
            self.stop_watcher()
        else:
            self.start_watcher()

    @pyqtSlot(str)
    def on_problem(self, text):
        self.toast.show_text(text, 3500)

    def save_pin(self, x, y):
        self.cfg["stay_x"], self.cfg["stay_y"] = x, y
        save_config(self.cfg)

    def save_cfg(self, cfg):
        changed = (cfg.get("toggle_key"), cfg.get("middle_hold"), cfg.get("middle_hold_ms"),
                   cfg.get("activation_button"), cfg.get("toggle_button")) != \
                  (self.cfg.get("toggle_key"), self.cfg.get("middle_hold"), self.cfg.get("middle_hold_ms"),
                   self.cfg.get("activation_button"), self.cfg.get("toggle_button"))
        cfg["stay_x"] = self.cfg.get("stay_x", -1)       # the globe's place is kept
        cfg["stay_y"] = self.cfg.get("stay_y", -1)
        self.cfg = cfg
        save_config(cfg)
        apply_config(cfg)
        self.ctrl.refresh_pin()
        if self.watcher is not None:
            self.watcher.chord = (bool(cfg.get("chord_toggle", True))
                                  and cfg.get("activation_button", 3) != 2)   # takes effect at once
        if changed:
            self.stop_watcher()
            self.start_watcher()
        QTimer.singleShot(0, self.fill_profiles)

    @pyqtSlot()
    def toggle(self):
        if self.ctrl.enabled:
            self.ctrl.turn_off()
            self.act_toggle.setText("Turn on")
            self.tray.setIcon(self.icon_off)
            self.tray.setToolTip("ClickersKey (off)")
            self.toast.show_text("ClickersKey  OFF")
        else:
            self.ctrl.turn_on()
            self.act_toggle.setText("Turn off")
            self.tray.setIcon(self.icon_on)
            self.tray.setToolTip("ClickersKey")
            self.toast.show_text("ClickersKey  ON")

    def shutdown(self):
        self.end_recorder()
        self.stop_watcher()
        self.ctrl.turn_off()
        self.server.close()
        self.tray.hide()

    def import_settings(self, data):
        """Replaces everything with an imported settings file and reopens the settings window."""
        cfg = import_data(data)
        self.save_cfg(cfg)
        old = self.win
        self.win = SettingsWindow(self.cfg, self.save_cfg, self.pause_hotkey)
        self.win.persist = self.persist_recorded
        self.win.persist_ui = self.persist_ui
        self.win.on_import = self.import_settings
        self.win.profiles_changed = self.fill_profiles
        old.hide()
        old.deleteLater()
        self.show_settings()
        self.toast.show_text("Settings imported")

    def restart(self):
        self.shutdown()
        cmd = " ".join(shlex.quote(x) for x in
                       [sys.executable, os.path.abspath(sys.argv[0]), "--hidden"])
        QProcess.startDetached("sh", ["-c", "sleep 0.7; exec " + cmd])
        QApplication.quit()

    def quit(self):
        self.shutdown()
        QApplication.quit()


def main():
    # keep Qt5's pixel mapping: the globe shares screen coordinates with Xlib
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    # a scale factor set by the desktop moved the globe away from the pointer (more so towards
    # the bottom right). Hidden while Qt starts, then given back for the programs we launch.
    scaling = {k: os.environ.pop(k) for k in ("QT_SCALE_FACTOR", "QT_SCREEN_SCALE_FACTORS",
                                              "QT_AUTO_SCREEN_SCALE_FACTOR", "QT_USE_PHYSICAL_DPI")
               if k in os.environ}
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    os.environ.update(scaling)
    use_kvantum(app)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("ClickersKey")
    if "--font-info" in sys.argv:
        print_font_info()
        return 0
    if "--make-icons" in sys.argv:
        make_icon_files(sys.argv[sys.argv.index("--make-icons") + 1])
        return 0
    app.setDesktopFileName("clickerskey")
    app.setWindowIcon(make_icon(True))

    # only one copy: a second launch just shows the first one's window
    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.flush()
        probe.disconnectFromServer()
        if probe.state() != QLocalSocket.LocalSocketState.UnconnectedState:
            probe.waitForDisconnected(300)
        return 0
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    hidden = "--hidden" in sys.argv[1:]
    keep = App(hidden, server)  # noqa: F841 (kept alive)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

