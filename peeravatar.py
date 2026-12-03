"""The OTHER bot's picture on your desktop while the two of them chat.

It shows the picture and shape that bot is actually using right now (kept in sync through the network), a green dot
in the corner while that bot is online (grey when it isn't), and its name underneath. Drag it anywhere.
"""
import logging

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QWidget

import theme
from avatar import MARGIN, paint_avatar

log = logging.getLogger("rexa.peer")

LABEL_H = 22


class PeerAvatar(QWidget):
    open_net = Signal()            # right-click: the connections window
    disconnect_requested = Signal()
    block_requested = Signal(str)
    moved = Signal()               # so its speech bubble follows

    def __init__(self, settings):
        super().__init__()
        self.s = settings
        self.name = ""
        self.online = True
        self._image = None          # QImage from the network, or None (then a coloured letter is drawn)
        self._shape = "circle"
        self._pm = None
        self._press = None
        self._origin = None
        self._moved = False
        self.user_moved = False     # once you drag it, it stops following her around

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._resize()

    # ---------- what it shows ----------
    def side(self) -> int:
        return max(56, int(max(60, min(int(self.s["avatar_size"]), 400)) * 0.88))

    def _resize(self):
        side = self.side()
        self.setFixedSize(side + 2 * MARGIN, side + 2 * MARGIN + LABEL_H)
        self._rebuild_pixmap()

    def _rebuild_pixmap(self):
        side = self.side()
        if self._image is None:
            self._pm = None
        else:
            px = int(side * self.devicePixelRatioF())
            scaled = self._image.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                        Qt.TransformationMode.SmoothTransformation)
            self._pm = QPixmap.fromImage(scaled.copy((scaled.width() - px) // 2, (scaled.height() - px) // 2, px, px))

    def set_peer(self, name: str):
        self.name = name
        self.setToolTip(f"{name}'s rexabot: right-click for options")
        self.update()

    def set_profile(self, image, shape: str):
        """The picture and shape that bot is using now. Called again whenever it changes them."""
        self._image = image
        self._shape = shape or "circle"
        self._resize()
        self.update()

    def set_online(self, online: bool):
        if online != self.online:
            self.online = online
            self.update()

    def refresh_size(self):
        self._resize()

    # ---------- placing ----------
    def place_next_to(self, anchor: QWidget):
        """Stand beside her picture: on its left if there is room, else on its right."""
        a = anchor.frameGeometry()
        scr = QGuiApplication.screenAt(a.center()) or QGuiApplication.primaryScreen()
        geo = scr.availableGeometry()
        gap = 6
        x = a.left() - self.width() - gap
        if x < geo.left():
            x = a.right() + gap
        x = max(geo.left(), min(x, geo.right() - self.width()))
        y = max(geo.top(), min(a.bottom() - self.height() + LABEL_H, geo.bottom() - self.height()))
        self.move(int(x), int(y))

    def moveEvent(self, e):
        super().moveEvent(e)
        self.moved.emit()

    # ---------- drawing ----------
    def paintEvent(self, _e):
        p = QPainter(self)
        side = self.width() - 2 * MARGIN
        rect = QRectF(MARGIN, MARGIN, side, side)
        paint_avatar(p, rect, self._shape, self._pm, QColor("#ffffff"), 3.0, None, True)
        if self._pm is None:   # nobody's picture yet (or they hide it): a quiet placeholder letter
            p.setPen(QColor("#ffffff"))
            p.setFont(QFont(theme.FONT, max(10, int(side * 0.4)), QFont.Weight.Bold))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, (self.name[:1] or "?").upper())

        # the status dot, on the bottom-right corner
        r = max(7.0, side * 0.13)
        cx = rect.center().x() + side * 0.5 * 0.74
        cy = rect.center().y() + side * 0.5 * 0.74
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor("#13131b"), 3))
        p.setBrush(QColor(theme.GOOD) if self.online else QColor("#6b6b80"))
        p.drawEllipse(QPointF(cx, cy), r, r)

        # the name under the picture
        text = f"{self.name}'s rexabot"
        font = QFont(theme.FONT, 8)
        p.setFont(font)
        text = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, self.width() - 6)
        tw = QFontMetrics(font).horizontalAdvance(text) + 14
        pill = QRectF((self.width() - tw) / 2, rect.bottom() + 5, tw, LABEL_H - 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(19, 19, 27, 215))
        p.drawRoundedRect(pill, 8, 8)
        p.setPen(QColor("#ececf5"))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
        p.end()

    # ---------- mouse ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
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
        self.user_moved = True
        self.move(self._origin + delta)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if not self._moved:
                self.open_net.emit()
            self._press = None

    def contextMenuEvent(self, e):
        m = QMenu(self)
        m.addAction("Connections window...").triggered.connect(self.open_net.emit)
        m.addAction("Disconnect").triggered.connect(self.disconnect_requested.emit)
        m.addAction(f"Block {self.name}").triggered.connect(lambda: self.block_requested.emit(self.name))
        m.addSeparator()
        m.addAction("Hide for now").triggered.connect(self.hide)
        m.exec(e.globalPos())
