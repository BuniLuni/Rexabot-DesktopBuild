"""The quick-chat bubble: click her picture, type a short message, read her answer right there.

It sits next to her picture (above it, or below if there's no room) and follows her when she moves.
The full chat window is still there (right-click her > Open chat, the tray icon, or the expand button here).
"""
import logging

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from widgets import set_click_through

log = logging.getLogger("rexa.quickchat")

STYLE = """
QLabel { background: transparent; color: #f2f2f8; font-family: 'Segoe UI'; font-size: 13px; }
QLabel#status { color: #9a8aff; font-size: 12px; }
QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QLineEdit { background: #0f0f15; color: #ececf5; border: 1px solid #2e2e44; border-radius: 16px;
            padding: 6px 12px; font-family: 'Segoe UI'; font-size: 13px; }
QLineEdit:focus { border: 1px solid #7c5cff; }
QPushButton { background: #7c5cff; color: white; border: none; border-radius: 16px; padding: 0; font-size: 14px; }
QPushButton:hover { background: #8d70ff; }
QPushButton#quiet { background: #222232; }
QPushButton#quiet:hover { background: #2d2d42; }
QPushButton#rec { background: #e5484d; }
"""


class QuickChat(QWidget):
    submitted = Signal(str)
    open_chat = Signal()
    mic_clicked = Signal()

    W = 340
    TAIL = 10
    PAD = 12
    MAX_REPLY = 220

    def __init__(self, avatar, settings):
        super().__init__()
        self.avatar = avatar
        self.s = settings
        self._busy = False
        self._below = False
        self._tail_x = 30

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(STYLE)
        self.setFixedWidth(self.W)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.hide()

        self.reply = QLabel("")
        self.reply.setWordWrap(True)
        self.reply.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.reply.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.reply)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.hide()

        self.input = QLineEdit()
        self.input.setPlaceholderText("message rexa...")
        self.mic = QPushButton("\U0001F3A4")
        self.mic.setObjectName("quiet")
        self.mic.setFixedSize(32, 32)
        self.mic.setToolTip("Talk to her (microphone)")
        self.send = QPushButton("\u2191")
        self.send.setFixedSize(32, 32)
        self.send.setToolTip("Send")
        self.expand = QPushButton("\u2922")
        self.expand.setObjectName("quiet")
        self.expand.setFixedSize(32, 32)
        self.expand.setToolTip("Open the full chat window")

        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.input, 1)
        row.addWidget(self.mic)
        row.addWidget(self.send)
        row.addWidget(self.expand)

        self.lay = QVBoxLayout(self)
        self.lay.setSpacing(6)
        self.lay.addWidget(self.status)
        self.lay.addWidget(self.scroll)
        self.lay.addLayout(row)
        self._set_margins(False)

        self.input.returnPressed.connect(self._submit)
        self.send.clicked.connect(self._submit)
        self.mic.clicked.connect(self.mic_clicked.emit)
        self.expand.clicked.connect(self._expand)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._auto_hide)

        self.sync_mic()
        self.avatar.moved.connect(self.reposition)

    # ---------- showing / hiding ----------
    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.open()

    def open(self):
        """Show it and put the cursor in the box (this is what clicking her does)."""
        self._hide_timer.stop()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.sync_mic()
        self._refit()
        self.show()
        self.reposition()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def _expand(self):
        self.hide()
        self.open_chat.emit()

    def _auto_hide(self):
        if self._busy or self.input.text().strip() or self.input.hasFocus():
            return
        self.hide()

    def _arm_hide(self, ms: int):
        if not self.input.hasFocus() and not self._busy:
            self._hide_timer.start(ms)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.ActivationChange and self.isVisible():
            if self.isActiveWindow():
                self._hide_timer.stop()
            elif not self._busy:
                self._hide_timer.start(15000 if self.scroll.isVisible() else 6000)

    # ---------- content ----------
    def sync_mic(self):
        self.mic.setVisible(bool(self.s["mic_enabled"]))

    def _submit(self):
        text = self.input.text().strip()
        if not text or self._busy:
            return
        self.input.clear()
        self.reply.setText("")
        self.scroll.hide()
        self.submitted.emit(text)

    def set_busy(self, on: bool, status: str = "thinking..."):
        """While she works the bubble ignores clicks (like her picture does), so it can't get in her way."""
        self._busy = on
        self.input.setEnabled(not on)
        self.send.setEnabled(not on)
        if on:
            self._hide_timer.stop()
            self.status.setText(status)
            self.status.show()
        else:
            self.status.hide()
            self.input.setEnabled(True)
        if self.isVisible():
            set_click_through(self, on and bool(self.s["avatar_click_through_when_working"]))
            self._refit()
            self.reposition()
            if not on and self.isActiveWindow():
                self.input.setFocus()

    def set_status(self, text: str):
        if self._busy and text:
            self.status.setText(text[:60])

    def set_listening(self, on: bool):
        self.mic.setObjectName("rec" if on else "quiet")
        self.mic.style().unpolish(self.mic)  # re-apply the stylesheet for the new object name
        self.mic.style().polish(self.mic)
        self.mic.setToolTip("Listening... click to stop" if on else "Talk to her (microphone)")
        self.input.setPlaceholderText("listening..." if on else "message rexa...")
        if on and not self.isVisible():
            self.open()

    def show_reply(self, text: str, done: bool = True):
        """Show her answer. If the bubble was closed meanwhile it pops up again without stealing focus.
        done=False leaves the 'working' state alone (for side notices while she's still busy)."""
        if done:
            self.set_busy(False)
        text = str(text).strip()
        if not text:
            return
        self.reply.setText(text)
        self.scroll.show()
        if not self.isVisible():
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self._refit()
            self.show()
            self.reposition()
            self.raise_()
        else:
            self._refit()
            self.reposition()
        self._arm_hide(max(9000, min(40000, 3000 + 70 * len(text))))

    def _refit(self):
        if self.scroll.isVisible() or self.reply.text():
            inner = self.W - 2 * self.PAD - 8
            self.reply.setFixedWidth(inner)
            need = self.reply.heightForWidth(inner) + 4
            self.scroll.setFixedHeight(max(24, min(need, self.MAX_REPLY)))
        self.lay.activate()
        self.adjustSize()

    # ---------- placement + look ----------
    def _set_margins(self, below: bool):
        p = self.PAD
        self.lay.setContentsMargins(p, p + (self.TAIL if below else 0), p, p + (0 if below else self.TAIL))

    def reposition(self):
        if not self.isVisible():
            return
        from avatar import MARGIN  # local import: avatar imports widgets, not this module

        a = self.avatar.frameGeometry()
        scr = QGuiApplication.screenAt(a.center()) or QGuiApplication.primaryScreen()
        geo = scr.availableGeometry()
        above = a.top() + MARGIN - self.height() + 2
        below = above < geo.top()
        if below != self._below:
            self._below = below
            self._set_margins(below)
            self._refit()
        x = a.center().x() - self.width() // 2
        x = max(geo.left() + 4, min(x, geo.right() - self.width() - 4))
        y = (a.bottom() - MARGIN - 2) if below else a.top() + MARGIN - self.height() + 2
        y = max(geo.top() + 2, min(y, geo.bottom() - self.height() - 2))
        self._tail_x = max(18, min(self.width() - 18, a.center().x() - x))
        self.move(int(x), int(y))
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        top = self.TAIL if self._below else 0
        body = QRectF(1, top + 1, self.width() - 2, self.height() - self.TAIL - 2)
        path = QPainterPath()
        path.addRoundedRect(body, 14, 14)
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
        p.fillPath(path, QColor(23, 23, 31, 248))
        p.setPen(QPen(QColor("#7c5cff"), 1.5))
        p.drawPath(path)
        p.end()
