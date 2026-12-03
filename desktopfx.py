"""Her window powers: hopping to your active window, sitting on top of windows (and riding them when you move
them), and dragging a window around by its title bar. Each one has its own switch in settings and is OFF by default.

All of this runs on the GUI thread. The Stop hotkey / button cancels whatever she is doing right away.
She never touches maximized, minimized or full-screen windows, and she backs off while a mouse button is held down.
"""
from __future__ import annotations

import ctypes
import logging
import random
import time

import win32con
import win32gui
from PySide6.QtCore import QEasingCurve, QObject, QPoint, QTimer, QVariantAnimation
from PySide6.QtGui import QGuiApplication

import tools
from avatar import MARGIN
from widgets import anchor_point, primary_geo

log = logging.getLogger("rexa.fx")

POWERS = None  # WindowPowers instance, set by rexa.pyw

_SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
FOLLOW_GAP = 10.0  # seconds between "hop to the new active window" jumps


def _dpr() -> float:
    return QGuiApplication.primaryScreen().devicePixelRatio() or 1.0


def _mouse_down() -> bool:
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
    except Exception:
        return False


class WindowPowers(QObject):
    def __init__(self, settings, avatar, is_busy):
        super().__init__()
        self.s = settings
        self.avatar = avatar
        self.is_busy = is_busy
        self._perched = 0
        self._last_pt = None
        self._anim = None
        self._dragging = False
        self._last_jump = 0.0
        self._last_fg = 0

        self._follow_timer = QTimer(self)      # keeps her glued to the window she's sitting on
        self._follow_timer.setInterval(40)
        self._follow_timer.timeout.connect(self._ride)
        self._watch_timer = QTimer(self)       # notices when your active window changes
        self._watch_timer.setInterval(1500)
        self._watch_timer.timeout.connect(self._watch)
        self._auto_timer = QTimer(self)        # now and then she picks a window to sit on / drag
        self._auto_timer.setSingleShot(True)
        self._auto_timer.timeout.connect(self._auto)
        self.apply()

    # ---------- settings ----------
    def apply(self):
        if self.s["fx_follow_active"] and self.s["avatar_enabled"]:
            if not self._watch_timer.isActive():
                self._watch_timer.start()
        else:
            self._watch_timer.stop()
        if (self.s["fx_perch"] or self.s["fx_drag"]) and self.s["avatar_enabled"]:
            if not self._auto_timer.isActive():
                self._arm()
        else:
            self._auto_timer.stop()
        if not self.s["avatar_enabled"]:
            self.cancel()

    def _arm(self):
        avg = max(10, int(self.s["fx_seconds"]))
        self._auto_timer.start(int(random.uniform(0.5, 1.5) * avg * 1000))

    def cancel(self):
        """Stop whatever she's doing to windows (Stop button / hotkey)."""
        if self._anim is not None:
            self._anim.stop()
            self._anim = None
        self._dragging = False
        self._unperch()

    # ---------- window helpers ----------
    def _usable(self, hwnd) -> bool:
        try:
            if not hwnd or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
                return False
            if win32gui.IsIconic(hwnd) or not win32gui.GetWindowText(hwnd).strip():
                return False
            if win32gui.GetClassName(hwnd) in _SHELL or tools._cloaked(hwnd):
                return False
            pid, _app = tools._proc(hwnd)
            return pid != tools.OWN_PID
        except Exception:
            return False

    def _fullscreen(self, hwnd) -> bool:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        scr = QGuiApplication.primaryScreen().geometry()
        d = _dpr()
        return (r - l) >= scr.width() * d - 2 and (b - t) >= scr.height() * d - 2 and not win32gui.IsZoomed(hwnd)

    def _perch_point(self, hwnd):
        l, t, r, _b = [v / _dpr() for v in win32gui.GetWindowRect(hwnd)]
        w, h = self.avatar.width(), self.avatar.height()
        x, y = int(r - w - 12), int(t - h + 30)
        if y < primary_geo().top():
            y = int(t + 6)
        return QPoint(x, y)

    def _glide(self, point: QPoint, ms: int, done=None, on_step=None):
        if self._anim is not None:
            self._anim.stop()
        walk = getattr(self.avatar, "_walk", None)
        if walk is not None:
            walk.stop()  # her wandering animation would fight this one
        start = self.avatar.pos()
        anim = QVariantAnimation(self)
        anim.setStartValue(start)
        anim.setEndValue(point)
        anim.setDuration(max(200, ms))
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad)

        def step(value):
            self.avatar.move(value)
            if on_step:
                on_step(value)

        anim.valueChanged.connect(step)

        def finished():
            self._anim = None
            self.avatar.move(point)
            self._last_pt = self.avatar.pos()
            self.avatar.s["avatar_pos"] = [self.avatar.x(), self.avatar.y()]
            if done:
                done()

        anim.finished.connect(finished)
        self._anim = anim
        anim.start()

    # ---------- perching ----------
    def perch(self, hwnd) -> str:
        if not self.s["avatar_enabled"]:
            return "her picture is hidden"
        if not self._usable(hwnd):
            return "that window isn't there or is minimized"
        self._unperch()
        target = self._perch_point(hwnd)
        dist = (target - self.avatar.pos()).manhattanLength()

        def landed():
            if self._usable(hwnd):
                self._perched = hwnd
                self._last_pt = self.avatar.pos()
                self._follow_timer.start()

        self._glide(target, int(350 + dist * 0.9), done=landed)
        return f"hopping onto {win32gui.GetWindowText(hwnd)[:60]!r}"

    def _unperch(self):
        self._perched = 0
        self._follow_timer.stop()

    def _ride(self):
        """While she sits on a window she moves with it; if you pick her up or the window goes, she lets go."""
        if self._dragging or self._anim is not None:
            return
        hwnd = self._perched
        if not hwnd or not self._usable(hwnd):
            return self._unperch()
        if self._last_pt is not None and (self.avatar.pos() - self._last_pt).manhattanLength() > 30:
            return self._unperch()  # something else moved her (you, wandering, a tool)
        pt = self._perch_point(hwnd)
        if pt != self.avatar.pos():
            self.avatar.move(pt)
            self._last_pt = pt

    # ---------- hop to the active window ----------
    def _watch(self):
        if self.is_busy() or self._dragging or self._anim is not None or _mouse_down():
            return
        hwnd = win32gui.GetForegroundWindow()
        if hwnd == self._last_fg or hwnd == self._perched:
            return
        if not self._usable(hwnd) or time.monotonic() - self._last_jump < FOLLOW_GAP:
            return
        self._last_fg = hwnd
        self._last_jump = time.monotonic()
        self.perch(hwnd)

    # ---------- dragging a window by its title bar ----------
    def drag(self, hwnd, where: str = "random") -> str:
        if self._dragging:
            return "she's already dragging something"
        if not self.s["avatar_enabled"]:
            return "her picture is hidden"
        if not self._usable(hwnd):
            return "that window isn't there or is minimized"
        if win32gui.IsZoomed(hwnd) or self._fullscreen(hwnd):
            return "that window is maximized or full screen, so there's nothing to drag"
        if _mouse_down():
            return "a mouse button is held down, so I'm leaving it alone"
        self._unperch()
        d = _dpr()
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        w, h = r - l, b - t
        grab = self._perch_point(hwnd)
        pt = anchor_point(where or "random", int(w / d), int(h / d))
        if pt is None:
            pt = anchor_point("random", int(w / d), int(h / d))
        tx, ty = int(pt.x() * d), int(pt.y() * d)          # new top-left of the window, real pixels
        shift = QPoint(int((tx - l) / d), int((ty - t) / d))   # how far both of them travel, Qt pixels
        end = grab + shift
        title = win32gui.GetWindowText(hwnd)[:60]
        self._dragging = True

        def grab_done():
            if not self._usable(hwnd):
                self._dragging = False
                return
            start = self.avatar.pos()
            ms = int(700 + shift.manhattanLength() * 1.2)

            def step(value):
                if not win32gui.IsWindow(hwnd):
                    return
                nx = l + int((value.x() - start.x()) * d)
                ny = t + int((value.y() - start.y()) * d)
                win32gui.SetWindowPos(hwnd, 0, nx, ny, 0, 0,
                                      win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)

            def dropped():
                self._dragging = False
                if self._usable(hwnd):
                    self._perched = hwnd
                    self._last_pt = self.avatar.pos()
                    self._follow_timer.start()

            self._glide(end, ms, done=dropped, on_step=step)

        self._glide(grab, int(400 + (grab - self.avatar.pos()).manhattanLength() * 0.9), done=grab_done)
        return f"grabbing {title!r} by the title bar"

    # ---------- doing it on her own ----------
    def _candidates(self, need_normal: bool):
        out = []
        for w in tools._list_windows():
            if w["state"] == "minimized" or w["id"] == self._perched and need_normal:
                continue
            if need_normal and (w["state"] != "normal" or (w["width"] or 0) < 220 or (w["height"] or 0) < 140):
                continue
            if self._usable(w["id"]) and not self._fullscreen(w["id"]):
                out.append(w["id"])
        return out

    def _auto(self):
        self._arm()
        if (self.is_busy() or self._dragging or self._anim is not None or _mouse_down()
                or not self.s["avatar_enabled"]):
            return
        acts = [n for n, key in (("perch", "fx_perch"), ("drag", "fx_drag")) if self.s[key]]
        if not acts:
            return
        act = random.choice(acts)
        wins = self._candidates(need_normal=(act == "drag"))
        if not wins:
            return
        hwnd = random.choice(wins)
        if act == "perch":
            self.perch(hwnd)
        else:
            self.drag(hwnd, "random")
