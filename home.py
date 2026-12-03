"""Rexa's home screen: a big greeting banner and rows of large, rounded tiles.

Quick actions (ask her to do a common thing), desktop widgets (add one with a click) and switches (voice,
microphone, chatter...). Tiles grow and glow when you hover them or move to them with the keyboard (Tab, then
Enter or Space), so it works nicely with a mouse, a touch screen or no mouse at all.
"""
import time

from PySide6.QtCore import (
    Property, QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal,
)
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient,
)
from PySide6.QtWidgets import (
    QAbstractButton, QFrame, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget,
)

from widgets import KIND_LABELS

# gradient pairs for the tiles (a mix, so the rows don't look like one flat block)
VIOLET = ("#8b6cff", "#4b2fd1")
BLUE = ("#3b82f6", "#1e45b8")
TEAL = ("#14b8a6", "#0b6b66")
PINK = ("#ec4899", "#a3174f")
AMBER = ("#f59e0b", "#a8480a")
GREEN = ("#22c55e", "#127436")
SLATE = ("#64748b", "#334155")

QUICK = [
    ("\U0001F441", "What's on screen", "Look and tell me", "ask",
     "Look at my screen and tell me what I'm doing, and anything useful or interesting about it.", VIOLET),
    ("\U0001F4CA", "System check", "CPU, RAM, battery", "ask",
     "Give me a quick system check: cpu, ram, disk and battery.", BLUE),
    ("\U0001FA9F", "Tidy windows", "Arrange what's open", "ask",
     "List my open windows and arrange them neatly on the screen without closing anything.", TEAL),
    ("\U0001F4C1", "Downloads", "Open the folder", "ask", "Open my downloads folder.", AMBER),
    ("\U0001F50D", "Search the web", "Ask her anything", "fill", "search the web for ", PINK),
    ("\u23F1", "10 minute timer", "Start counting", "ask",
     "Put a timer widget on my desktop and start a 10 minute timer.", GREEN),
]

WIDGET_GLYPHS = {"stats": "\U0001F4C8", "clock": "\U0001F552", "note": "\U0001F4DD", "timer": "\u23F3",
                 "top": "\U0001F4CB"}
WIDGET_COLORS = {"stats": BLUE, "clock": VIOLET, "note": AMBER, "timer": GREEN, "top": PINK}

SWITCHES = [
    ("tts", "\U0001F50A", "Voice replies"),
    ("mic_enabled", "\U0001F3A4", "Microphone"),
    ("avatar_enabled", "\U0001F9D1", "On my desktop"),
    ("chatter", "\U0001F4AC", "Random chatter"),
    ("screen_opinions", "\U0001F5A5", "Screen comments"),
    ("avatar_wander", "\U0001F43E", "Wander around"),
    ("fx_follow_active", "\U0001F3AF", "Follow my window"),
    ("fx_perch", "\U0001F426", "Sit on windows"),
    ("fx_drag", "\u270B", "Drag windows"),
    ("net_enabled", "\U0001F310", "RexaBot network"),
]


# ----------------------------------------------------------------------------
# tile
# ----------------------------------------------------------------------------
class Tile(QAbstractButton):
    W, H, PAD = 176, 116, 8

    def __init__(self, glyph, title, sub="", colors=VIOLET, toggle=False):
        super().__init__()
        self.glyph, self.title, self.sub, self.colors = glyph, title, sub, colors
        self._toggle = toggle
        self._pop = 0.0
        self.setCheckable(toggle)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedSize(self.W + 2 * self.PAD, self.H + 2 * self.PAD)
        self._anim = QPropertyAnimation(self, b"pop", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    # animated 0..1 "lifted" amount
    def _get_pop(self):
        return self._pop

    def _set_pop(self, value):
        self._pop = float(value)
        self.update()

    pop = Property(float, _get_pop, _set_pop)

    def _go(self, target: float):
        self._anim.stop()
        self._anim.setStartValue(self._pop)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, e):
        self._go(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._go(1.0 if self.hasFocus() else 0.0)
        super().leaveEvent(e)

    def focusInEvent(self, e):
        self._go(1.0)
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self._go(1.0 if self.underMouse() else 0.0)
        super().focusOutEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        pop = self._pop
        inset = self.PAD * (1 - pop) + (2 if self.isDown() else 0)
        r = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        path = QPainterPath()
        path.addRoundedRect(r, 22, 22)

        if pop > 0.02:  # soft drop shadow under a lifted tile
            shadow = QPainterPath()
            shadow.addRoundedRect(r.translated(0, 7), 22, 22)
            p.fillPath(shadow, QColor(0, 0, 0, int(110 * pop)))

        on = (not self._toggle) or self.isChecked()
        c1, c2 = (QColor(self.colors[0]), QColor(self.colors[1])) if on else (QColor("#2b2b41"), QColor("#1c1c2b"))
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0, c1)
        grad.setColorAt(1, c2)
        p.fillPath(path, grad)
        sheen = QLinearGradient(r.topLeft(), QPointF(r.left(), r.bottom()))
        sheen.setColorAt(0, QColor(255, 255, 255, int(30 + 32 * pop)))
        sheen.setColorAt(0.65, QColor(255, 255, 255, 0))
        p.fillPath(path, sheen)
        if pop > 0.05:  # focus ring
            p.setPen(QPen(QColor(255, 255, 255, int(220 * pop)), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        x, w = r.left() + 16, r.width() - 30
        p.setPen(QColor("white"))
        p.setFont(QFont("Segoe UI Emoji", 20))
        p.drawText(QRectF(x, r.top() + 12, 50, 40), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.glyph)

        title_font = QFont("Segoe UI", 11)
        title_font.setWeight(QFont.Weight.DemiBold)
        p.setFont(title_font)
        title = QFontMetrics(title_font).elidedText(self.title, Qt.TextElideMode.ElideRight, int(w))
        p.drawText(QRectF(x, r.bottom() - 52, w, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        if self.sub:
            sub_font = QFont("Segoe UI", 9)
            p.setFont(sub_font)
            p.setPen(QColor(255, 255, 255, 175 if on else 125))
            sub = QFontMetrics(sub_font).elidedText(self.sub, Qt.TextElideMode.ElideRight, int(w))
            p.drawText(QRectF(x, r.bottom() - 30, w, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub)

        if self._toggle:  # ON / OFF pill in the corner
            pill = QRectF(r.right() - 56, r.top() + 14, 42, 22)
            pp = QPainterPath()
            pp.addRoundedRect(pill, 11, 11)
            p.fillPath(pp, QColor(255, 255, 255, 60 if on else 24))
            pf = QFont("Segoe UI", 8)
            pf.setWeight(QFont.Weight.Bold)
            p.setFont(pf)
            p.setPen(QColor("white") if on else QColor(255, 255, 255, 130))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "ON" if on else "OFF")
        p.end()


# ----------------------------------------------------------------------------
# a horizontal row of tiles (scrolls sideways with the mouse wheel when it doesn't fit)
# ----------------------------------------------------------------------------
class HRow(QScrollArea):
    def __init__(self, tiles):
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(Tile.H + 2 * Tile.PAD + 8)
        self.viewport().setAutoFillBackground(False)
        body = QWidget()
        body.setObjectName("rowbody")
        body.setStyleSheet("#rowbody { background: transparent; }")
        lay = QHBoxLayout(body)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(2)
        for t in tiles:
            lay.addWidget(t)
        lay.addStretch(1)
        self.setWidget(body)
        self.viewport().installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.viewport() and event.type() == QEvent.Type.Wheel:
            bar = self.horizontalScrollBar()
            if bar.maximum() > 0:
                bar.setValue(bar.value() - event.angleDelta().y())
                return True
        return super().eventFilter(obj, event)


# ----------------------------------------------------------------------------
# hero banner
# ----------------------------------------------------------------------------
class Hero(QFrame):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(190)
        self.greet = QLabel()
        self.greet.setStyleSheet("color: white; font-size: 32px; font-weight: 800;")
        self.line = QLabel("Ready when you are.")
        self.line.setStyleSheet("color: rgba(255,255,255,0.88); font-size: 15px;")
        self.clock = QLabel()
        self.clock.setStyleSheet("color: rgba(255,255,255,0.65); font-size: 13px;")
        self.face = QLabel()
        self.face.setFixedSize(112, 112)

        col = QVBoxLayout()
        col.setSpacing(4)
        col.addStretch(1)
        col.addWidget(self.greet)
        col.addWidget(self.line)
        col.addWidget(self.clock)
        col.addStretch(1)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(32, 20, 32, 20)
        lay.addLayout(col, 1)
        lay.addWidget(self.face)

        self._tick()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(20000)

    def _tick(self):
        hour = time.localtime().tm_hour
        self.greet.setText("Still up?" if hour < 5 else "Good morning" if hour < 12
                           else "Good afternoon" if hour < 18 else "Good evening")
        self.clock.setText(time.strftime("%A, %B %d   \u00b7   %I:%M %p").replace("\u00b7   0", "\u00b7   "))

    def set_state(self, text: str):
        text = (text or "").strip()
        self.line.setText("Ready when you are." if text in ("", "idle") else text[:1].upper() + text[1:])

    def set_face(self, pixmap):
        self.face.setPixmap(pixmap)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r, 30, 30)
        grad = QLinearGradient(r.topLeft(), r.bottomRight())
        grad.setColorAt(0, QColor("#7a58ff"))
        grad.setColorAt(0.55, QColor("#4a3fe0"))
        grad.setColorAt(1, QColor("#1e5fd8"))
        p.fillPath(path, grad)
        p.setClipPath(path)
        glow = QRadialGradient(QPointF(r.right() - 90, r.top() + 30), r.width() * 0.45)
        glow.setColorAt(0, QColor(255, 255, 255, 60))
        glow.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillRect(r, glow)
        shade = QLinearGradient(QPointF(0, r.top()), QPointF(0, r.bottom()))
        shade.setColorAt(0, QColor(0, 0, 0, 0))
        shade.setColorAt(1, QColor(0, 0, 0, 70))
        p.fillRect(r, shade)
        p.end()


# ----------------------------------------------------------------------------
# the page
# ----------------------------------------------------------------------------
class HomePage(QScrollArea):
    action = Signal(str, str)  # kind (ask, fill, widget, widget-clear, set, settings), payload

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setAutoFillBackground(False)
        body = QWidget()
        body.setObjectName("homebody")
        body.setStyleSheet("#homebody { background: transparent; }")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(30, 8, 30, 26)
        lay.setSpacing(4)

        self.hero = Hero()
        lay.addWidget(self.hero)
        lay.addSpacing(14)

        # ---- quick actions ----
        tiles = []
        for glyph, title, sub, kind, payload, colors in QUICK:
            tile = Tile(glyph, title, sub, colors)
            tile.clicked.connect(lambda _=False, k=kind, v=payload: self.action.emit(k, v))
            tiles.append(tile)
        self._section(lay, "Quick actions", tiles)

        # ---- widgets ----
        tiles = []
        for kind, label in KIND_LABELS.items():
            tile = Tile(WIDGET_GLYPHS.get(kind, "\u2728"), label.capitalize(), "Add to desktop",
                        WIDGET_COLORS.get(kind, VIOLET))
            tile.clicked.connect(lambda _=False, k=kind: self.action.emit("widget", k))
            tiles.append(tile)
        clear = Tile("\U0001F9F9", "Clear widgets", "Remove them all", SLATE)
        clear.clicked.connect(lambda _=False: self.action.emit("widget-clear", ""))
        tiles.append(clear)
        self._section(lay, "Desktop widgets", tiles)

        # ---- switches ----
        self._switches = {}
        tiles = []
        for key, glyph, title in SWITCHES:
            tile = Tile(glyph, title, "Tap to switch", VIOLET, toggle=True)
            tile.toggled.connect(lambda on, k=key: self.action.emit("set", f"{k}={int(on)}"))
            self._switches[key] = tile
            tiles.append(tile)
        more = Tile("\u2699", "All settings", "Look, shape, hotkeys", SLATE)
        more.clicked.connect(lambda _=False: self.action.emit("settings", ""))
        tiles.append(more)
        self._section(lay, "Switches", tiles)

        lay.addStretch(1)
        self.setWidget(body)

    @staticmethod
    def _section(lay, title, tiles):
        label = QLabel(title)
        label.setObjectName("section")
        lay.addSpacing(8)
        lay.addWidget(label)
        lay.addWidget(HRow(tiles))

    def sync(self, settings):
        """Show the current on/off state of every switch."""
        for key, tile in self._switches.items():
            tile.blockSignals(True)
            tile.setChecked(bool(settings[key]))
            tile.blockSignals(False)
            tile.update()
