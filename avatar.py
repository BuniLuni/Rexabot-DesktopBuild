"""Rexa's on-desktop avatar: a draggable picture with a changeable image and shape."""
import base64
import logging
import math
import random
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QEasingCurve, QIODevice, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QActionGroup, QColor, QFont, QGuiApplication, QIcon, QImage, QPainter, QPainterPath,
    QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import QFileDialog, QMenu, QMessageBox, QWidget

from settings import DATA_DIR, DEFAULT_AVATAR
from widgets import clamp_to_screens

log = logging.getLogger("rexa.avatar")

MARGIN = 10  # room around the shape for the border, shadow and "working" glow

SHAPES = {
    "circle": "Circle",
    "rounded": "Rounded square",
    "squircle": "Squircle",
    "square": "Square",
    "diamond": "Diamond",
    "hexagon": "Hexagon",
    "star": "Star",
    "heart": "Heart",
}


# ----------------------------------------------------------------------------
# shapes + drawing
# ----------------------------------------------------------------------------
def _poly(points) -> QPainterPath:
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    path.closeSubpath()
    return path


def shape_path(shape: str, r: QRectF) -> QPainterPath:
    cx, cy = r.center().x(), r.center().y()
    rad = min(r.width(), r.height()) / 2

    if shape == "rounded":
        p = QPainterPath()
        p.addRoundedRect(r, r.width() * 0.22, r.height() * 0.22)
        return p
    if shape == "square":
        p = QPainterPath()
        p.addRect(r)
        return p
    if shape == "squircle":  # superellipse |x|^4 + |y|^4 = 1
        pts = []
        for i in range(240):
            t = 2 * math.pi * i / 240
            c, s = math.cos(t), math.sin(t)
            pts.append((cx + rad * math.copysign(abs(c) ** 0.5, c), cy + rad * math.copysign(abs(s) ** 0.5, s)))
        return _poly(pts)
    if shape == "diamond":
        return _poly([(cx, cy - rad), (cx + rad, cy), (cx, cy + rad), (cx - rad, cy)])
    if shape == "hexagon":
        return _poly([
            (cx + rad * math.cos(math.radians(-90 + 60 * i)), cy + rad * math.sin(math.radians(-90 + 60 * i)))
            for i in range(6)
        ])
    if shape == "star":
        pts = []
        for i in range(10):
            a = math.radians(-90 + 36 * i)
            k = rad if i % 2 == 0 else rad * 0.48
            pts.append((cx + k * math.cos(a), cy + k * math.sin(a)))
        return _poly(pts)
    if shape == "heart":
        s = rad / 16.0
        pts = []
        for i in range(160):
            t = 2 * math.pi * i / 160
            x = 16 * math.sin(t) ** 3
            y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
            pts.append((cx + x * s, cy - (y + 2.8) * s))
        return _poly(pts)

    p = QPainterPath()  # circle (default)
    p.addEllipse(r)
    return p


def image_path(s) -> str:
    """The picture to show: her chosen one, else the default picture shipped in assets/, else '' (purple R)."""
    chosen = s["avatar_image"]
    if chosen and Path(chosen).is_file():
        return chosen
    return str(DEFAULT_AVATAR) if DEFAULT_AVATAR.is_file() else ""


def load_image(path: str):
    if not path or not Path(path).is_file():
        return None
    img = QImage(path)
    return None if img.isNull() else img


def load_square(img, px: int):
    """Center-crop an image to a square of px x px (like a profile picture)."""
    if img is None or px < 1:
        return None
    scaled = img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation)
    x = (scaled.width() - px) // 2
    y = (scaled.height() - px) // 2
    return QPixmap.fromImage(scaled.copy(x, y, px, px))


_BLOB = {"key": None, "b64": ""}


def profile_blob(s):
    """(base64 JPEG of the picture she is using RIGHT NOW, her shape name): what other bots on the network see.

    Only touches QImage (not QPixmap), so it is fine to call from the network thread. The result is cached until
    the picture file changes, so calling it every few seconds is cheap.
    """
    shape = str(s["avatar_shape"])
    path = image_path(s)
    if not path:
        return "", shape
    try:
        st = Path(path).stat()
    except OSError:
        return "", shape
    key = (path, st.st_mtime_ns, st.st_size)
    if _BLOB["key"] == key:
        return _BLOB["b64"], shape
    img = load_image(path)
    if img is None:
        return "", shape
    px = 128
    scaled = img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation)
    square = scaled.copy((scaled.width() - px) // 2, (scaled.height() - px) // 2, px, px)
    flat = QImage(px, px, QImage.Format.Format_RGB32)   # JPEG has no transparency: flatten onto white
    flat.fill(QColor("white"))
    p = QPainter(flat)
    p.drawImage(0, 0, square)
    p.end()
    b64 = ""
    for quality in (85, 70, 55, 40):
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        flat.save(buf, "JPG", quality)
        buf.close()
        b64 = base64.b64encode(bytes(data)).decode("ascii")
        if len(b64) <= 40000:
            break
    _BLOB.update(key=key, b64=b64)
    return b64, shape


def paint_avatar(p: QPainter, rect: QRectF, shape: str, pm, border_color=None,
                 border_w: float = 3.0, glow=None, shadow: bool = True):
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    path = shape_path(shape, rect)

    if shadow:
        p.save()
        p.translate(0, 3)
        p.fillPath(path, QColor(0, 0, 0, 70))
        p.restore()

    p.save()
    p.setClipPath(path)
    if pm is not None:
        p.drawPixmap(rect, pm, QRectF(0, 0, pm.width(), pm.height()))
    else:  # no picture chosen yet: purple with an R
        p.fillPath(path, QColor("#7c5cff"))
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI", max(8, int(rect.height() * 0.45)), QFont.Weight.Bold))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "R")
    p.restore()

    pen = None
    if glow is not None:  # pulsing amber ring while she's working
        pen = QPen(QColor(255, 176, 46, int(110 + 145 * glow)), (border_w or 3) + 3)
    elif border_color is not None and border_w > 0:
        pen = QPen(border_color, border_w)
    if pen is not None:
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


def render_pixmap(s, side: int = 64) -> QPixmap:
    """Her picture in her shape on a transparent square (tray icon, chat header, home banner)."""
    pm = QPixmap(side, side)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    m = side / 16.0
    sq = load_square(load_image(image_path(s)), side * 2)
    paint_avatar(p, QRectF(m, m, side - 2 * m, side - 2 * m), s["avatar_shape"], sq, None, 0, None, False)
    p.end()
    return pm


def render_icon(s) -> QIcon:
    """Her picture in her shape, as a tray / window icon."""
    return QIcon(render_pixmap(s, 64))


def choose_avatar_image(parent, settings) -> bool:
    """Ask for a picture, keep a private copy of it, and remember it. True if it changed."""
    path, _ = QFileDialog.getOpenFileName(
        parent, "Choose her picture", str(Path.home() / "Pictures"),
        "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)",
    )
    if not path:
        return False
    if QImage(path).isNull():
        QMessageBox.warning(parent, "Rexa", "I couldn't read that image. Try a PNG or JPG.")
        return False
    for old in DATA_DIR.glob("avatar_*"):
        try:
            old.unlink()
        except OSError:
            pass
    dest = DATA_DIR / f"avatar_{int(time.time())}{Path(path).suffix.lower() or '.png'}"
    shutil.copyfile(path, dest)
    settings["avatar_image"] = str(dest)
    return True


def clear_avatar_image(settings):
    """Go back to her default picture and delete the private copy of the chosen one."""
    for old in DATA_DIR.glob("avatar_*"):
        try:
            old.unlink()
        except OSError:
            pass
    settings["avatar_image"] = ""


# ----------------------------------------------------------------------------
# the floating avatar
# ----------------------------------------------------------------------------
class AvatarWidget(QWidget):
    clicked = Signal()            # plain click: quick chat bubble (or the full chat, see settings)
    open_chat = Signal()          # right-click menu: the full chat window
    open_settings = Signal()
    stop_requested = Signal()
    changed = Signal()            # look or visibility changed (refresh tray icon etc.)
    moved = Signal()              # she moved (the speech bubble follows)

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self._img = None
        self._img_path = None
        self._pm = None
        self._on_top = None
        self._working = False
        self._phase = 0.0
        self._press = None
        self._origin = None
        self._moved = False
        self._walk = None

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Rexa: click to talk, drag to move, right-click for options")

        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)

        self._wander_timer = QTimer(self)
        self._wander_timer.setSingleShot(True)
        self._wander_timer.timeout.connect(self._wander_tick)

        self._place()
        self.reload()

    # ---------- look ----------
    def reload(self):
        size = max(60, min(int(self.s["avatar_size"]), 400))
        total = size + 2 * MARGIN
        self.setFixedSize(total, total)

        path = image_path(self.s)
        if path != self._img_path:
            self._img_path = path
            self._img = load_image(path)
        dpr = self.devicePixelRatioF()
        self._pm = load_square(self._img, int(size * dpr))

        self.setWindowOpacity(max(30, min(int(self.s["avatar_opacity"]), 100)) / 100.0)

        on_top = bool(self.s["avatar_on_top"])
        if on_top != self._on_top:
            self._apply_flags(on_top)

        if self.s["avatar_enabled"]:
            if not self.isVisible():
                self.show()
            self._apply_click_through()
        else:
            self.hide()
        self.apply_wander()
        self.update()
        self.changed.emit()

    def _apply_flags(self, on_top: bool):
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        visible, pos = self.isVisible(), self.pos()
        self.setWindowFlags(flags)
        self._on_top = on_top
        if visible:
            self.move(pos)
            self.show()

    def _place(self):
        """Restore the saved spot, or start in the bottom-right corner."""
        total = max(60, min(int(self.s["avatar_size"]), 400)) + 2 * MARGIN
        saved = self.s["avatar_pos"]
        if isinstance(saved, (list, tuple)) and len(saved) == 2:
            centre = QPointF(saved[0] + total / 2, saved[1] + total / 2)
            if any(scr.availableGeometry().contains(centre.toPoint()) for scr in QGuiApplication.screens()):
                self.move(int(saved[0]), int(saved[1]))
                return
        geo = QGuiApplication.primaryScreen().availableGeometry()
        self.move(geo.right() - total - 24, geo.bottom() - total - 24)

    # ---------- walking around ----------
    def moveEvent(self, e):
        super().moveEvent(e)
        self.moved.emit()

    def walk_to(self, x, y, ms=None):
        """Glide to a new top-left position (animated) and remember the spot."""
        x, y = clamp_to_screens(int(x), int(y), self.width(), self.height())
        start = self.pos()
        dist = math.hypot(x - start.x(), y - start.y())
        if dist < 2:
            return
        if self._walk is not None:
            self._walk.stop()
        anim = QPropertyAnimation(self, b"pos", self)
        anim.setDuration(int(ms or min(4500, 350 + dist * 1.1)))
        anim.setStartValue(start)
        anim.setEndValue(QPoint(x, y))
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad)
        anim.finished.connect(self._walk_done)
        self._walk = anim
        anim.start()

    def _walk_done(self):
        self.s["avatar_pos"] = [self.x(), self.y()]

    def apply_wander(self):
        """Start or stop strolling around on her own, depending on the setting."""
        if self.s["avatar_wander"] and self.s["avatar_enabled"]:
            if not self._wander_timer.isActive():
                self._wander_timer.start(random.randint(15000, 45000))
        else:
            self._wander_timer.stop()

    def _wander_tick(self):
        self._wander_timer.start(random.randint(30000, 100000))
        if self._working or self._press is not None or not self.isVisible():
            return
        scr = random.choice(QGuiApplication.screens())
        g = scr.availableGeometry()
        self.walk_to(random.randint(g.left(), max(g.left(), g.right() - self.width())),
                     random.randint(g.top(), max(g.top(), g.bottom() - self.height())))

    def paintEvent(self, _event):
        p = QPainter(self)
        size = self.width() - 2 * MARGIN
        rect = QRectF(MARGIN, MARGIN, size, size)
        glow = (0.5 + 0.5 * math.sin(self._phase)) if self._working else None
        border = QColor(self.s["avatar_border_color"]) if self.s["avatar_border"] else None
        paint_avatar(p, rect, self.s["avatar_shape"], self._pm, border, 3.0, glow, True)
        p.end()

    # ---------- working state ----------
    def set_working(self, on: bool):
        if on == self._working:
            return
        self._working = on
        if on:
            self._timer.start()
        else:
            self._timer.stop()
        self._apply_click_through()
        self.update()

    def _tick(self):
        self._phase += 0.35
        self.update()

    def _apply_click_through(self):
        """While she works, let real mouse clicks pass through the picture so it never blocks her."""
        if not self.isVisible():
            return
        on = self._working and bool(self.s["avatar_click_through_when_working"])
        try:
            import win32con
            import win32gui

            hwnd = int(self.winId())
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex = (ex | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_LAYERED) if on else (ex & ~win32con.WS_EX_TRANSPARENT)
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex)
        except Exception:
            log.exception("couldn't toggle click-through")

    # ---------- mouse ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            if self._walk is not None:
                self._walk.stop()
            self._press = e.globalPosition().toPoint()
            self._origin = self.pos()
            self._moved = False

    def mouseMoveEvent(self, e):
        if self._press is None:
            return
        delta = e.globalPosition().toPoint() - self._press
        if not self._moved and delta.manhattanLength() < 5:
            return
        self._moved = True
        self.move(self._origin + delta)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        if self._moved:
            self.s["avatar_pos"] = [self.x(), self.y()]
        else:
            self.clicked.emit()
        self._press = None

    # ---------- right-click menu ----------
    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction("Quick chat").triggered.connect(lambda: self.clicked.emit())
        m.addAction("Open full chat window").triggered.connect(lambda: self.open_chat.emit())
        m.addAction("Change image...").triggered.connect(self.pick_image)
        m.addAction("Use the default picture").triggered.connect(self._use_default)

        shape_menu = m.addMenu("Shape")
        group = QActionGroup(shape_menu)
        for key, label in SHAPES.items():
            act = shape_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(key == self.s["avatar_shape"])
            group.addAction(act)
            act.triggered.connect(lambda _=False, k=key: self._set("avatar_shape", k))

        size_menu = m.addMenu("Size")
        for label, px in (("Small", 80), ("Medium", 120), ("Large", 180), ("Huge", 260)):
            size_menu.addAction(label).triggered.connect(lambda _=False, v=px: self._set("avatar_size", v))

        wander = m.addAction("Wander on her own")
        wander.setCheckable(True)
        wander.setChecked(bool(self.s["avatar_wander"]))
        wander.triggered.connect(lambda on: self._set("avatar_wander", bool(on)))
        m.addAction("Go somewhere else").triggered.connect(lambda: self._hop_somewhere())
        m.addSeparator()
        m.addAction("Settings...").triggered.connect(lambda: self.open_settings.emit())
        m.addAction("Stop everything").triggered.connect(lambda: self.stop_requested.emit())
        m.addAction("Hide her").triggered.connect(lambda: self._set("avatar_enabled", False))
        m.exec(e.globalPos())

    def _set(self, key, value):
        self.s[key] = value
        self.reload()

    def _hop_somewhere(self):
        g = self.screen().availableGeometry()
        self.walk_to(random.randint(g.left(), max(g.left(), g.right() - self.width())),
                     random.randint(g.top(), max(g.top(), g.bottom() - self.height())))

    def reset_position(self):
        self.s["avatar_pos"] = None
        self._place()
        self.reload()

    def pick_image(self):
        if choose_avatar_image(self, self.s):
            self.reload()

    def _use_default(self):
        clear_avatar_image(self.s)
        self.reload()


# ----------------------------------------------------------------------------
# small preview used in the settings window
# ----------------------------------------------------------------------------
class AvatarPreview(QWidget):
    def __init__(self, settings, side: int = 120):
        super().__init__()
        self.s = settings
        self._path = None
        self._img = None
        self._pm = None
        self.setFixedSize(side, side)
        self.refresh()

    def refresh(self):
        path = image_path(self.s)
        if path != self._path:
            self._path = path
            self._img = load_image(path)
        self._pm = load_square(self._img, int((self.width() - 16) * self.devicePixelRatioF()))
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        rect = QRectF(8, 8, self.width() - 16, self.height() - 16)
        border = QColor(self.s["avatar_border_color"]) if self.s["avatar_border"] else None
        paint_avatar(p, rect, self.s["avatar_shape"], self._pm, border, 3.0, None, True)
        p.end()
