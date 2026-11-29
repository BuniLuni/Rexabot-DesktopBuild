"""Desktop widgets (live stats, clock, sticky note, timer, top processes), her speech bubble,
and the bridge that lets the agent thread control them.

Everything Qt lives on the GUI thread. The agent's tools run on a worker thread, so they go through
GUI.call(fn), which runs fn on the GUI thread and hands the result back.
"""
import html
import logging
import math
import os
import random
import shutil
import threading
import time
from collections import deque

import psutil
from PySide6.QtCore import QEasingCurve, QObject, QPoint, QPropertyAnimation, QRect, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen, QPolygonF, QTextDocument
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QMenu, QPlainTextEdit, QPushButton, QWidget

log = logging.getLogger("rexa.widgets")

GUI = None      # GuiCaller, set by rexa.pyw once the GUI thread exists
MANAGER = None  # WidgetManager, set by rexa.pyw

ACCENTS = {
    "purple": "#7c5cff", "blue": "#4aa8ff", "green": "#3ddc97", "amber": "#ffb02e",
    "pink": "#ff6fb5", "red": "#ff5c5c", "white": "#e8e8f0",
}


# ----------------------------------------------------------------------------
# thread bridge
# ----------------------------------------------------------------------------
class GuiCaller(QObject):
    """Create this on the GUI thread. call(fn) from any thread runs fn on the GUI thread."""
    _sig = Signal(object)

    def __init__(self):
        super().__init__()
        self._sig.connect(self._run)

    @Slot(object)
    def _run(self, job):
        try:
            job["result"] = job["fn"]()
        except Exception as e:  # handed back to the caller thread
            job["error"] = e
        finally:
            job["event"].set()

    def call(self, fn, timeout: float = 10.0):
        if threading.current_thread() is threading.main_thread():
            return fn()
        job = {"fn": fn, "event": threading.Event()}
        self._sig.emit(job)
        if not job["event"].wait(timeout):
            raise TimeoutError("the desktop UI didn't answer in time")
        if "error" in job:
            raise job["error"]
        return job.get("result")


# ----------------------------------------------------------------------------
# screen helpers
# ----------------------------------------------------------------------------
def primary_geo() -> QRect:
    return QGuiApplication.primaryScreen().availableGeometry()


def physical_to_logical(x, y):
    """Win32 gives real pixels; Qt works in scaled pixels. Good enough for a single-DPI setup."""
    dpr = QGuiApplication.primaryScreen().devicePixelRatio() or 1.0
    return int(x / dpr), int(y / dpr)


def anchor_point(name: str, w: int, h: int, margin: int = 24):
    """Named spot -> top-left QPoint for a w x h thing, or None if the name isn't known."""
    geo = primary_geo()
    n = (name or "").lower().strip().replace("_", "-").replace(" ", "-")
    if n == "random":
        x = random.randint(geo.left(), max(geo.left(), geo.right() - w))
        y = random.randint(geo.top(), max(geo.top(), geo.bottom() - h))
        return QPoint(x, y)
    xs = {"left": geo.left() + margin, "center": geo.center().x() - w // 2, "right": geo.right() - w - margin}
    ys = {"top": geo.top() + margin, "middle": geo.center().y() - h // 2, "bottom": geo.bottom() - h - margin}
    table = {
        "top-left": ("left", "top"), "top-right": ("right", "top"),
        "bottom-left": ("left", "bottom"), "bottom-right": ("right", "bottom"),
        "top": ("center", "top"), "bottom": ("center", "bottom"),
        "left": ("left", "middle"), "right": ("right", "middle"),
        "center": ("center", "middle"), "middle": ("center", "middle"),
    }
    if n in table:
        cx, cy = table[n]
        return QPoint(xs[cx], ys[cy])
    return None


def clamp_to_screens(x: int, y: int, w: int, h: int):
    """Keep at least a good chunk of a w x h window on some screen."""
    c = QPoint(x + w // 2, y + h // 2)
    for scr in QGuiApplication.screens():
        if scr.availableGeometry().contains(c):
            g = scr.availableGeometry()
            return (max(g.left(), min(x, g.right() - w)), max(g.top(), min(y, g.bottom() - h)))
    g = primary_geo()
    return (max(g.left(), min(x, g.right() - w)), max(g.top(), min(y, g.bottom() - h)))


def set_click_through(widget: QWidget, on: bool):
    try:
        import win32con
        import win32gui

        hwnd = int(widget.winId())
        ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        ex = (ex | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_LAYERED) if on else (ex & ~win32con.WS_EX_TRANSPARENT)
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex)
    except Exception:
        log.exception("couldn't toggle click-through")


def animate_to(widget: QWidget, x: int, y: int, ms: int = 600):
    x, y = clamp_to_screens(int(x), int(y), widget.width(), widget.height())
    anim = QPropertyAnimation(widget, b"pos", widget)
    anim.setDuration(ms)
    anim.setStartValue(widget.pos())
    anim.setEndValue(QPoint(x, y))
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.finished.connect(lambda w=widget: getattr(w, "changed", None) and w.changed.emit())
    widget._move_anim = anim  # keep a reference alive
    anim.start()


# ----------------------------------------------------------------------------
# live numbers
# ----------------------------------------------------------------------------
class Sampler:
    """One place that reads system stats, so ten widgets don't each poll psutil."""

    def __init__(self):
        self.ncpu = psutil.cpu_count() or 1
        self.procs = {}
        self._net = psutil.net_io_counters()
        self._net_t = time.monotonic()
        psutil.cpu_percent(None)
        self._top = []
        self._top_t = 0.0

    def sample(self, want_top: bool) -> dict:
        s = {"now": time.time(), "cpu": psutil.cpu_percent(None)}
        vm = psutil.virtual_memory()
        s["ram"], s["ram_used"], s["ram_total"] = vm.percent, vm.used / 2**30, vm.total / 2**30
        try:
            du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            s["disk"] = du.used / du.total * 100
            s["disk_text"] = f"{du.used / 2**30:.0f}/{du.total / 2**30:.0f} GB"
        except Exception:
            s["disk"], s["disk_text"] = 0.0, ""
        try:
            b = psutil.sensors_battery()
            s["battery"] = (b.percent, b.power_plugged) if b else None
        except Exception:
            s["battery"] = None
        try:
            net, now = psutil.net_io_counters(), time.monotonic()
            dt = max(0.2, now - self._net_t)
            s["down"] = (net.bytes_recv - self._net.bytes_recv) / dt
            s["up"] = (net.bytes_sent - self._net.bytes_sent) / dt
            self._net, self._net_t = net, now
        except Exception:
            s["down"] = s["up"] = 0.0
        if want_top and time.monotonic() - self._top_t >= 2.0:
            self._top, self._top_t = self._top_procs(), time.monotonic()
        s["top"] = self._top
        return s

    def _top_procs(self, n: int = 5):
        rows, alive = [], set()
        for p in psutil.process_iter(["pid", "name"]):
            pid = p.info["pid"]
            if pid == 0:
                continue
            alive.add(pid)
            known = self.procs.get(pid)
            if known is None:
                self.procs[pid] = p
                try:
                    p.cpu_percent(None)  # first call only primes the counter
                except Exception:
                    pass
                continue
            try:
                rows.append((known.cpu_percent(None) / self.ncpu, p.info["name"] or "?",
                             known.memory_info().rss / 2**20))
            except Exception:
                continue
        for pid in [k for k in self.procs if k not in alive]:
            del self.procs[pid]
        rows.sort(reverse=True)
        return rows[:n]


def _rate(bps: float) -> str:
    for unit in ("B/s", "KB/s", "MB/s"):
        if bps < 1024 or unit == "MB/s":
            return f"{bps:.0f} {unit}" if unit == "B/s" else f"{bps:.1f} {unit}"
        bps /= 1024
    return ""


def _level(pct: float, accent: QColor) -> QColor:
    if pct >= 90:
        return QColor("#ff5c5c")
    if pct >= 70:
        return QColor("#ffb02e")
    return accent


# ----------------------------------------------------------------------------
# widget base class
# ----------------------------------------------------------------------------
class DesktopWidget(QWidget):
    changed = Signal()       # moved / edited: please save
    closed = Signal(str)
    alert = Signal(str)      # something worth saying out loud

    TITLE = "Widget"
    SIZE = (220, 150)
    HEADER = 24
    GRIP = 14

    def __init__(self, cfg: dict, on_top: bool = True):
        super().__init__()
        self.cfg = cfg
        self.wid = cfg["id"]
        self.kind = cfg["kind"]
        self._on_top = on_top
        self._press = self._origin = None
        self._mode = None            # "drag" or "resize"
        self._moved = False
        self._flash = 0
        self._move_anim = None
        self._shake_timer = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(500)
        self._save_timer.timeout.connect(self.changed.emit)

        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMinimumSize(150, 90)
        self.resize(int(cfg.get("w") or self.SIZE[0]), int(cfg.get("h") or self.SIZE[1]))
        self.build()

    # ---- hooks for subclasses ----
    def build(self):
        pass

    def paint_body(self, p: QPainter, r: QRectF):
        pass

    def update_data(self, s: dict):
        self.update()

    def extra_menu(self, menu: QMenu):
        pass

    # ---- common ----
    def title(self) -> str:
        return self.cfg.get("title") or self.TITLE

    def accent(self) -> QColor:
        c = QColor(self.cfg.get("color") or ACCENTS["purple"])
        return c if c.isValid() else QColor(ACCENTS["purple"])

    def to_cfg(self) -> dict:
        out = dict(self.cfg)
        out.update(x=self.x(), y=self.y(), w=self.width(), h=self.height())
        return out

    def set_on_top(self, on: bool):
        if on == self._on_top:
            return
        self._on_top = on
        pos, vis = self.pos(), self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.move(pos)
        if vis:
            self.show()

    def set_color(self, name_or_hex: str) -> bool:
        c = ACCENTS.get(str(name_or_hex).lower().strip(), str(name_or_hex).strip())
        if not QColor(c).isValid():
            return False
        self.cfg["color"] = QColor(c).name()
        self.update()
        self.changed.emit()
        return True

    # ---- little animations ----
    def flash(self, times: int = 6):
        self._flash = times * 2
        timer = QTimer(self)
        timer.setInterval(220)

        def step():
            self._flash -= 1
            if self._flash <= 0:
                timer.stop()
            self.update()

        timer.timeout.connect(step)
        timer.start()

    def shake(self):
        origin = self.pos()
        offsets = [(9, 0), (-9, 0), (7, 3), (-7, -3), (5, 0), (-5, 0), (3, 2), (0, 0)]
        i = [0]
        timer = QTimer(self)
        timer.setInterval(40)

        def step():
            if i[0] >= len(offsets):
                timer.stop()
                self.move(origin)
                return
            dx, dy = offsets[i[0]]
            self.move(origin.x() + dx, origin.y() + dy)
            i[0] += 1

        timer.timeout.connect(step)
        timer.start()
        self._shake_timer = timer

    def bounce(self):
        start = self.pos()
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(750)
        anim.setStartValue(start)
        anim.setKeyValueAt(0.35, QPoint(start.x(), start.y() - 46))
        anim.setEndValue(start)
        anim.setEasingCurve(QEasingCurve.Type.OutBounce)
        self._move_anim = anim
        anim.start()

    # ---- painting ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, QColor(23, 23, 31, 232))
        if self._flash > 0 and self._flash % 2 == 0:
            glow = self.accent()
            glow.setAlpha(70)
            p.fillPath(path, glow)
        p.setPen(QPen(self.accent(), 1.5))
        p.drawPath(path)

        p.setPen(self.accent())
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(QRectF(12, 4, self.width() - 24, self.HEADER - 4),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title().upper())
        self.paint_body(p, QRectF(10, self.HEADER + 2, self.width() - 20, self.height() - self.HEADER - 10))

        # resize grip
        p.setPen(QPen(QColor(255, 255, 255, 60), 1.2))
        w, h = self.width(), self.height()
        for k in (4, 8, 12):
            p.drawLine(w - k - 2, h - 3, w - 3, h - k - 2)
        p.end()

    # ---- mouse: drag anywhere, resize from the bottom-right corner ----
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self._press = e.globalPosition().toPoint()
        self._moved = False
        if self._move_anim is not None:
            self._move_anim.stop()
        corner = e.position().x() > self.width() - self.GRIP and e.position().y() > self.height() - self.GRIP
        self._mode = "resize" if corner else "drag"
        self._origin = self.size() if corner else self.pos()

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        delta = e.globalPosition().toPoint() - self._press
        if not self._moved and delta.manhattanLength() < 4:
            return
        self._moved = True
        if self._mode == "resize":
            self.resize(max(150, self._origin.width() + delta.x()), max(90, self._origin.height() + delta.y()))
        else:
            self.move(self._origin + delta)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if self._moved:
                self.changed.emit()
            self._press = None

    def contextMenuEvent(self, e):
        m = QMenu(self)
        colors = m.addMenu("Color")
        for name in ACCENTS:
            colors.addAction(name.capitalize()).triggered.connect(lambda _=False, n=name: self.set_color(n))
        self.extra_menu(m)
        m.addSeparator()
        m.addAction("Close widget").triggered.connect(lambda: self.closed.emit(self.wid))
        m.exec(e.globalPos())


# ----------------------------------------------------------------------------
# the widgets
# ----------------------------------------------------------------------------
def _bar(p: QPainter, x, y, w, frac, color: QColor, label: str, value: str):
    p.setFont(QFont("Segoe UI", 8))
    p.setPen(QColor("#a0a0b8"))
    p.drawText(QRectF(x, y, 38, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
    track = QRectF(x + 38, y + 3, max(10, w - 38 - 64), 8)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 28))
    p.drawRoundedRect(track, 4, 4)
    p.setBrush(color)
    p.drawRoundedRect(QRectF(track.x(), track.y(), track.width() * max(0.0, min(1.0, frac)), track.height()), 4, 4)
    p.setPen(QColor("#e8e8f0"))
    p.drawText(QRectF(track.right() + 4, y, 60, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, value)


class StatsWidget(DesktopWidget):
    TITLE = "System"
    SIZE = (250, 182)

    def build(self):
        self.s = {}
        self.cpu_hist = deque(maxlen=60)

    def update_data(self, s):
        self.s = s
        self.cpu_hist.append(s.get("cpu", 0.0))
        self.update()

    def paint_body(self, p, r):
        s = self.s
        if not s:
            return
        acc = self.accent()
        # CPU with a sparkline behind the number
        spark = QRectF(r.x(), r.y(), r.width(), 40)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 14))
        p.drawRoundedRect(spark, 6, 6)
        if len(self.cpu_hist) > 1:
            pts = []
            n = self.cpu_hist.maxlen
            for i, v in enumerate(self.cpu_hist):
                x = spark.right() - (len(self.cpu_hist) - 1 - i) * spark.width() / (n - 1)
                pts.append(QPointF(x, spark.bottom() - 3 - (spark.height() - 8) * v / 100.0))
            p.setPen(QPen(_level(s["cpu"], acc), 1.6))
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
        p.setPen(QColor("#e8e8f0"))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.drawText(spark.adjusted(8, 2, -8, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, f"CPU {s['cpu']:.0f}%")

        y = spark.bottom() + 8
        _bar(p, r.x(), y, r.width(), s["ram"] / 100, _level(s["ram"], acc), "RAM",
             f"{s['ram_used']:.1f}/{s['ram_total']:.0f}G")
        y += 20
        _bar(p, r.x(), y, r.width(), s["disk"] / 100, _level(s["disk"], acc), "Disk", s["disk_text"])
        y += 20
        if s.get("battery"):
            pct, plugged = s["battery"]
            low = QColor("#ff5c5c") if (pct < 20 and not plugged) else acc
            _bar(p, r.x(), y, r.width(), pct / 100, low, "Batt", f"{pct:.0f}%{' +' if plugged else ''}")
            y += 20
        p.setPen(QColor("#a0a0b8"))
        p.setFont(QFont("Segoe UI", 8))
        p.drawText(QRectF(r.x(), y, r.width(), 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"down {_rate(s['down'])}   up {_rate(s['up'])}")


class ClockWidget(DesktopWidget):
    TITLE = "Clock"
    SIZE = (200, 104)

    def build(self):
        self.now = time.time()

    def update_data(self, s):
        self.now = s["now"]
        self.update()

    def paint_body(self, p, r):
        t = time.localtime(self.now)
        p.setPen(QColor("#f2f2f8"))
        p.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
        p.drawText(QRectF(r.x(), r.y(), r.width(), 40), Qt.AlignmentFlag.AlignCenter,
                   time.strftime("%I:%M", t).lstrip("0") + time.strftime(" %p", t))
        p.setPen(QColor("#a0a0b8"))
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(QRectF(r.x(), r.y() + 40, r.width(), 20), Qt.AlignmentFlag.AlignCenter,
                   time.strftime("%A, %b ", t) + str(t.tm_mday))


class NoteWidget(DesktopWidget):
    TITLE = "Note"
    SIZE = (250, 190)

    def build(self):
        self.edit = QPlainTextEdit(self)
        self.edit.setPlaceholderText("type here, or ask rexa to write on it")
        self.edit.setStyleSheet(
            "QPlainTextEdit { background: transparent; border: none; color: #f2f2f8; "
            "font-family: 'Segoe UI'; font-size: 12px; selection-background-color: #7c5cff; }")
        self.edit.setPlainText(self.cfg.get("text", ""))
        self.edit.textChanged.connect(self._edited)

    def _edited(self):
        self.cfg["text"] = self.edit.toPlainText()
        self._save_timer.start()

    def resizeEvent(self, e):
        if not hasattr(self, "edit"):
            return super().resizeEvent(e)
        self.edit.setGeometry(10, self.HEADER + 2, self.width() - 20, self.height() - self.HEADER - 16)
        super().resizeEvent(e)

    def set_text(self, text: str, append: bool = False):
        if append and self.edit.toPlainText():
            text = self.edit.toPlainText().rstrip("\n") + "\n" + text
        self.edit.setPlainText(text)

    def extra_menu(self, menu):
        menu.addAction("Clear note").triggered.connect(lambda: self.edit.clear())


class TimerWidget(DesktopWidget):
    TITLE = "Timer"
    SIZE = (230, 134)

    def build(self):
        self.total = int(self.cfg.get("total") or 300)
        self.remaining = float(self.total)
        self.running = False
        self.end = 0.0
        style = ("QPushButton { background: #2a2a3c; color: #e8e8f0; border: none; border-radius: 6px; "
                 "padding: 4px; font-size: 11px; } QPushButton:hover { background: #38384f; }")
        self.btn = QPushButton("Start", self)
        self.reset_btn = QPushButton("Reset", self)
        self.plus_btn = QPushButton("+5 min", self)
        for b in (self.btn, self.reset_btn, self.plus_btn):
            b.setStyleSheet(style)
        self.btn.clicked.connect(lambda: self.pause() if self.running else self.start())
        self.reset_btn.clicked.connect(self.reset)
        self.plus_btn.clicked.connect(lambda: self.add_minutes(5))

    def resizeEvent(self, e):
        if not hasattr(self, "btn"):
            return super().resizeEvent(e)
        w, y = (self.width() - 20) // 3, self.height() - 34
        for i, b in enumerate((self.btn, self.reset_btn, self.plus_btn)):
            b.setGeometry(10 + i * w, y, w - 4, 24)
        super().resizeEvent(e)

    def start(self, minutes=None):
        if minutes:
            self.total = max(1, int(float(minutes) * 60))
            self.cfg["total"] = self.total
            self.remaining = float(self.total)
        if self.remaining <= 0:
            self.remaining = float(self.total)
        self.end = time.monotonic() + self.remaining
        self.running = True
        self.btn.setText("Pause")
        self.changed.emit()
        self.update()

    def pause(self):
        if self.running:
            self.remaining = max(0.0, self.end - time.monotonic())
            self.running = False
        self.btn.setText("Start")
        self.update()

    def reset(self):
        self.running = False
        self.remaining = float(self.total)
        self.btn.setText("Start")
        self.update()

    def add_minutes(self, m: int):
        self.total += m * 60
        self.cfg["total"] = self.total
        self.remaining += m * 60
        if self.running:
            self.end += m * 60
        self.update()

    def update_data(self, s):
        if self.running:
            self.remaining = max(0.0, self.end - time.monotonic())
            if self.remaining <= 0:
                self.running = False
                self.btn.setText("Start")
                self.flash(10)
                self.alert.emit(f"your {self.title().lower()} is done")
        self.update()

    def paint_body(self, p, r):
        secs = int(math.ceil(self.remaining))
        text = f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}" if secs >= 3600 else f"{secs // 60:02d}:{secs % 60:02d}"
        p.setPen(QColor("#f2f2f8") if self.running or self.remaining > 0 else QColor("#ffb02e"))
        p.setFont(QFont("Segoe UI", 26, QFont.Weight.Bold))
        p.drawText(QRectF(r.x(), r.y(), r.width(), 44), Qt.AlignmentFlag.AlignCenter, text)


class TopWidget(DesktopWidget):
    TITLE = "Top processes"
    SIZE = (260, 160)

    def build(self):
        self.rows = []

    def update_data(self, s):
        self.rows = s.get("top", [])
        self.update()

    def paint_body(self, p, r):
        p.setFont(QFont("Segoe UI", 9))
        fm = QFontMetrics(p.font())
        for i, (cpu, name, mem) in enumerate(self.rows):
            y = r.y() + i * 22
            p.setPen(QColor("#e8e8f0"))
            p.drawText(QRectF(r.x(), y, r.width() - 110, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(name, Qt.TextElideMode.ElideRight, int(r.width() - 112)))
            p.setPen(_level(cpu * 2, self.accent()))
            p.drawText(QRectF(r.right() - 108, y, 44, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{cpu:.0f}%")
            p.setPen(QColor("#a0a0b8"))
            p.drawText(QRectF(r.right() - 60, y, 60, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{mem:.0f} MB")

    def extra_menu(self, menu):
        menu.addAction("Open Task Manager").triggered.connect(lambda: os.startfile("taskmgr"))


KINDS = {"stats": StatsWidget, "clock": ClockWidget, "note": NoteWidget, "timer": TimerWidget, "top": TopWidget}
KIND_LABELS = {"stats": "system stats", "clock": "clock", "note": "sticky note", "timer": "timer", "top": "top processes"}
_ALIASES = {
    "system": "stats", "cpu": "stats", "ram": "stats", "usage": "stats", "performance": "stats",
    "sticky": "note", "notes": "note", "stickynote": "note", "todo": "note",
    "countdown": "timer", "pomodoro": "timer", "stopwatch": "timer",
    "processes": "top", "process": "top", "tasks": "top", "taskmanager": "top",
}


def norm_kind(kind: str):
    k = str(kind or "").lower().strip().replace(" ", "").replace("-", "").replace("_", "")
    k = _ALIASES.get(k, k)
    return k if k in KINDS else None


# ----------------------------------------------------------------------------
# manager
# ----------------------------------------------------------------------------
class WidgetManager(QObject):
    alert = Signal(str)

    def __init__(self, settings, avatar):
        super().__init__()
        self.s = settings
        self.avatar = avatar
        self.items: dict[str, DesktopWidget] = {}
        self.sampler = Sampler()
        self._working = False
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(400)
        self._save_timer.timeout.connect(self._save)
        self._restore()

    # ---- lifecycle ----
    def _restore(self):
        for cfg in list(self.s["widgets"] or []):
            try:
                if isinstance(cfg, dict) and norm_kind(cfg.get("kind")) and cfg.get("id"):
                    self._create(cfg, show=True)
            except Exception:
                log.exception("couldn't restore a widget")

    def _next_id(self, kind: str) -> str:
        i = 1
        while f"{kind}{i}" in self.items:
            i += 1
        return f"{kind}{i}"

    def _create(self, cfg: dict, show: bool = True) -> DesktopWidget:
        w = KINDS[cfg["kind"]](cfg, bool(self.s["widgets_on_top"]))
        if cfg.get("x") is not None and cfg.get("y") is not None:
            x, y = clamp_to_screens(int(cfg["x"]), int(cfg["y"]), w.width(), w.height())
            w.move(x, y)
        w.changed.connect(self.schedule_save)
        w.closed.connect(self.remove)
        w.alert.connect(self.alert)
        self.items[cfg["id"]] = w
        if show:
            w.show()
            if self._working and self.s["widgets_click_through_when_working"]:
                set_click_through(w, True)
        if not self._tick_timer.isActive():
            self._tick_timer.start()
        return w

    def schedule_save(self):
        self._save_timer.start()

    def _save(self):
        self.s["widgets"] = [w.to_cfg() for w in self.items.values()]

    def _default_pos(self, w: int, h: int):
        geo = primary_geo()
        for col in range(6):
            x = geo.right() - w - 24 - col * (w + 16)
            y = geo.top() + 24
            while y + h <= geo.bottom():
                r = QRect(x, y, w, h)
                if not any(r.intersects(it.geometry()) for it in self.items.values()):
                    return x, y
                y += 16
        return geo.right() - w - 24, geo.top() + 24

    # ---- operations (all run on the GUI thread) ----
    def add(self, kind, position="", text="", minutes=None, color="", title="") -> str:
        k = norm_kind(kind)
        if k is None:
            raise ValueError(f"unknown widget kind {kind!r}. options: {', '.join(KINDS)}")
        cfg = {"id": self._next_id(k), "kind": k, "title": str(title or "")[:30], "text": str(text or "")}
        if color:
            c = ACCENTS.get(str(color).lower().strip(), str(color))
            if QColor(c).isValid():
                cfg["color"] = QColor(c).name()
        w, h = KINDS[k].SIZE
        pt = anchor_point(position, w, h) if position else None
        if pt is not None:
            cfg["x"], cfg["y"] = pt.x(), pt.y()
        else:
            cfg["x"], cfg["y"] = self._default_pos(w, h)
        widget = self._create(cfg)
        if k == "timer" and minutes:
            widget.start(minutes)
        self.schedule_save()
        return (f"added {cfg['id']} ({k}) at {widget.x()},{widget.y()}. "
                f"control it with widget_change using widget='{cfg['id']}'")

    def get(self, ident) -> DesktopWidget:
        key = str(ident or "").strip().lower()
        if key in self.items:
            return self.items[key]
        k = norm_kind(key)
        matches = [w for w in self.items.values() if w.kind == k] if k else []
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"several {k} widgets: {[w.wid for w in matches]}. use one of those ids")
        raise ValueError(f"no widget {ident!r}. current widgets: {list(self.items) or 'none'}")

    def remove(self, ident) -> str:
        if str(ident).lower() == "all":
            n = len(self.items)
            for w in list(self.items.values()):
                w.hide()
                w.deleteLater()
            self.items.clear()
            self._tick_timer.stop()
            self.schedule_save()
            return f"removed {n} widget(s)"
        w = self.get(ident)
        self.items.pop(w.wid, None)
        w.hide()
        w.deleteLater()
        if not self.items:
            self._tick_timer.stop()
        self.schedule_save()
        return f"removed {w.wid}"

    def describe(self):
        out = []
        for w in self.items.values():
            d = {"id": w.wid, "kind": w.kind, "x": w.x(), "y": w.y(), "width": w.width(), "height": w.height(),
                 "title": w.title()}
            if isinstance(w, NoteWidget):
                d["text"] = w.edit.toPlainText()[:300]
            if isinstance(w, TimerWidget):
                d["remaining_seconds"] = int(w.remaining)
                d["running"] = w.running
            out.append(d)
        return out

    def change(self, ident, action, value="", position="", x=None, y=None, width=None, height=None) -> str:
        action = str(action or "").lower().strip()
        if str(ident).lower() == "all":
            targets = list(self.items.values())
            if not targets:
                raise ValueError("there are no widgets on screen")
            if action == "scatter":
                for w in targets:
                    pt = anchor_point("random", w.width(), w.height())
                    animate_to(w, pt.x(), pt.y(), 800)
            elif action in ("shake", "bounce", "flash"):
                for w in targets:
                    getattr(w, action)()
            else:
                raise ValueError("with widget='all' only shake, bounce, flash and scatter work")
            self.schedule_save()
            return f"{action}: done on {len(targets)} widget(s)"

        w = self.get(ident)
        if action == "move":
            if x is not None and y is not None:
                lx, ly = physical_to_logical(x, y)
                animate_to(w, lx, ly)
            else:
                pt = anchor_point(position or value, w.width(), w.height())
                if pt is None:
                    raise ValueError("give a position (top-left, top-right, bottom-left, bottom-right, center, left, "
                                     "right, top, bottom, random) or x and y")
                animate_to(w, pt.x(), pt.y())
        elif action in ("write", "append", "clear"):
            if not isinstance(w, NoteWidget):
                raise ValueError(f"{w.wid} is not a note, only notes hold text")
            if action == "clear":
                w.set_text("")
            else:
                w.set_text(str(value), append=(action == "append"))
        elif action == "color":
            if not w.set_color(value):
                raise ValueError(f"{value!r} isn't a color. try {', '.join(ACCENTS)} or a hex like #ff8800")
        elif action == "title":
            w.cfg["title"] = str(value)[:30]
            w.update()
        elif action == "resize":
            w.resize(max(150, int(width or w.width())), max(90, int(height or w.height())))
        elif action in ("start", "pause", "reset"):
            if not isinstance(w, TimerWidget):
                raise ValueError(f"{w.wid} is not a timer")
            if action == "start":
                w.start(float(value) if str(value).strip() else None)
            else:
                getattr(w, action)()
        elif action in ("shake", "bounce", "flash"):
            getattr(w, action)()
        elif action == "hide":
            w.hide()
        elif action == "show":
            w.show()
        else:
            raise ValueError("unknown action. use move, write, append, clear, color, title, resize, start, pause, "
                             "reset, shake, bounce, flash, hide, show")
        self.schedule_save()
        return f"{action} done on {w.wid}"

    def move_avatar(self, where="", x=None, y=None, rect=None) -> str:
        av = self.avatar
        if not self.s["avatar_enabled"]:
            raise ValueError("her picture is hidden right now (the user can turn it back on with /avatar show)")
        w, h = av.width(), av.height()
        dpr = QGuiApplication.primaryScreen().devicePixelRatio() or 1.0
        if rect:  # perch on a window's title bar (rect is in real pixels)
            l, t, r, _b = [v / dpr for v in rect]
            tx, ty = int(r - w - 12), int(t - h + 30)
            if ty < primary_geo().top():
                ty = int(t + 6)
        elif x is not None and y is not None:
            lx, ly = physical_to_logical(x, y)
            tx, ty = lx - w // 2, ly - h // 2
        else:
            pt = anchor_point(where or "random", w, h)
            if pt is None:
                raise ValueError(f"I don't know the spot {where!r}. use top-left, top-right, bottom-left, bottom-right, "
                                 "center, left, right, top, bottom, random, window:<name>, or x and y")
            tx, ty = pt.x(), pt.y()
        av.walk_to(tx, ty)
        return "walking there now"

    # ---- ticking ----
    def _tick(self):
        want_top = any(isinstance(w, TopWidget) for w in self.items.values())
        try:
            s = self.sampler.sample(want_top)
        except Exception:
            log.exception("sampling failed")
            return
        for w in list(self.items.values()):
            if w.isVisible():
                w.update_data(s)

    def set_working(self, on: bool):
        self._working = on
        flag = on and bool(self.s["widgets_click_through_when_working"])
        for w in self.items.values():
            set_click_through(w, flag)

    def apply_settings(self):
        on_top = bool(self.s["widgets_on_top"])
        for w in self.items.values():
            w.set_on_top(on_top)
        if not self.s["widgets_click_through_when_working"]:
            self.set_working(False)

    def hide_all(self):
        for w in self.items.values():
            w.hide()


# ----------------------------------------------------------------------------
# speech bubble
# ----------------------------------------------------------------------------
class Bubble(QWidget):
    """A little speech bubble that sits next to her picture and follows her around."""
    MAXW = 300
    TAIL = 10

    def __init__(self, avatar):
        super().__init__()
        self.avatar = avatar
        self._below = False
        self._tail_x = 30
        self._doc = QTextDocument()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def say(self, text: str, ms: int = 0):
        text = " ".join(str(text).split())
        if not text:
            return
        if len(text) > 260:
            text = text[:257] + "..."
        font = QFont("Segoe UI", 10)
        self._doc.setDefaultFont(font)
        self._doc.setHtml(f'<div style="color:#f2f2f8">{html.escape(text)}</div>')
        self._doc.setTextWidth(self.MAXW - 28)
        self._doc.setTextWidth(min(self._doc.idealWidth(), self.MAXW - 28) + 2)
        size = self._doc.size()
        self.resize(int(size.width()) + 28, int(size.height()) + 20 + self.TAIL)
        self.show()
        self.reposition()
        self.raise_()
        self._timer.start(ms or max(4500, min(16000, 2500 + 55 * len(text))))

    def reposition(self):
        if not self.isVisible():
            return
        a = self.avatar.frameGeometry()
        scr = QGuiApplication.screenAt(a.center()) or QGuiApplication.primaryScreen()
        geo = scr.availableGeometry()
        from avatar import MARGIN  # local import: avatar imports this module too

        x = a.center().x() - self.width() // 2
        x = max(geo.left() + 4, min(x, geo.right() - self.width() - 4))
        above = a.top() + MARGIN - self.height() + 2
        self._below = above < geo.top()
        y = (a.bottom() - MARGIN - 2) if self._below else above
        self._tail_x = max(18, min(self.width() - 18, a.center().x() - x))
        self.move(int(x), int(y))
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        top = self.TAIL if self._below else 0
        body = QRectF(1, top + 1, self.width() - 2, self.height() - self.TAIL - 2)
        path = QPainterPath()
        path.addRoundedRect(body, 12, 12)
        tx = self._tail_x
        if self._below:
            tail = QPolygonF([QPointF(tx - 8, body.top() + 1), QPointF(tx, 1), QPointF(tx + 8, body.top() + 1)])
        else:
            tail = QPolygonF([QPointF(tx - 8, body.bottom() - 1), QPointF(tx, self.height() - 1),
                              QPointF(tx + 8, body.bottom() - 1)])
        tail_path = QPainterPath()
        tail_path.addPolygon(tail)
        tail_path.closeSubpath()
        path = path.united(tail_path)
        p.fillPath(path, QColor(23, 23, 31, 242))
        p.setPen(QPen(QColor("#7c5cff"), 1.5))
        p.drawPath(path)
        p.translate(14, top + 10)
        self._doc.drawContents(p)
        p.end()
