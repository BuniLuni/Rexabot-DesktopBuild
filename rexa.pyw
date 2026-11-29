"""Rexa Desktop: a tray-icon AI assistant that can control this Windows laptop.

Double-click this file (.pyw = no console window) or run:  pythonw rexa.pyw
For debugging with a console:  python rexa.pyw
"""
import ctypes
import os
import queue
import sys
import tempfile
import threading
import time

# Make every API (Qt, pyautogui, UI Automation, screenshots) agree on real pixel coordinates.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

from settings import (  # noqa: E402
    DATA_DIR, SETTINGS_FILE, Settings, get_api_key, save_api_key, setup_logging,
)

setup_logging()
FIRST_RUN = not SETTINGS_FILE.exists()

import logging  # noqa: E402

from PySide6.QtCore import QLockFile, QObject, Qt, Signal, Slot  # noqa: E402
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap, QRadialGradient  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QButtonGroup, QCheckBox, QDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
    QMenu, QMessageBox, QPushButton, QScrollArea, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget,
)

import theme  # noqa: E402
import tools  # noqa: E402
import tools_plus  # noqa: E402
import widgets  # noqa: E402
from agent import Agent, Hooks  # noqa: E402
from avatar import AvatarWidget, render_icon, render_pixmap  # noqa: E402
from chatter import Chatter  # noqa: E402
from home import HomePage  # noqa: E402
from hotkeys import HotkeyManager, pretty  # noqa: E402
from mic import Listener  # noqa: E402
from personalities import PERSONALITIES  # noqa: E402
from quickchat import QuickChat  # noqa: E402
from settings_window import SettingsDialog  # noqa: E402
from speech import Speaker  # noqa: E402
from widgets import KIND_LABELS, Bubble, GuiCaller, WidgetManager  # noqa: E402

log = logging.getLogger("rexa.app")

PLACEHOLDER = "Ask Rexa to do something...   (/help for commands)"

HELP = """commands:
/tts on|off          voice replies
/voice NAME          change the voice (e.g. en-US-JennyNeural, en-GB-SoniaNeural)
/personality NAME    sassy, sweet, deadpan, hype, pirate, villain, noir
/persona TEXT        extra instructions for how she talks (empty = clear)
/clear               forget the conversation
/stop                stop what she's doing (also: the stop button or the stop hotkey, see /settings)
/hide on|off         hide this window while she works (so it can't block clicks)
/settings            her picture, shape, size and other options (also: right-click her)
/avatar show|hide|reset   show or hide her picture, or put her back in the corner
/widget add KIND [spot]   desktop widgets: stats, clock, note, timer, top   (also: /widget list, /widget clear)
/chatter on|off|now  random remarks in a speech bubble (now = say one right now)
/screentalk on|off|now   let her comment on what's on your screen (sends screenshots to Groq, off by default)
/wander on|off       let her stroll around the screen on her own
/mic on|off|now      microphone: enable it, or listen right now (needs /mic on first)
/speed fast|balanced|smart   how hard she thinks per step (fast = low effort, quickest)
/model NAME          agent model         /visionmodel NAME   screenshot model
/models              list the models your Groq key can use
/key                 set a new Groq API key
/logs                open the folder with the logs and action history
/quit                close Rexa"""


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def make_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#7c5cff"))
    p.drawEllipse(3, 3, 58, 58)
    p.setPen(QColor("white"))
    p.setFont(QFont("Segoe UI", 30, QFont.Weight.Bold))
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "R")
    p.end()
    return QIcon(pm)


class Holder:
    """Carries an approval request from the worker thread to the GUI and back."""
    def __init__(self):
        self.event = threading.Event()
        self.result = False


class Bridge(QObject):
    """Signals are how the worker/hotkey threads safely talk to the GUI thread."""
    say = Signal(str)
    event = Signal(str)
    status = Signal(str)
    notice = Signal(str)
    confirm = Signal(str, object)
    summon = Signal()
    mic_toggle = Signal()
    mic_state = Signal(bool)
    heard = Signal(str)
    done = Signal()


# ----------------------------------------------------------------------------
# chat window
# ----------------------------------------------------------------------------
ROUND_BTN = "border-radius: 23px; padding: 0; font-size: 17px; "


class MessageList(QScrollArea):
    """The conversation: rounded message bubbles, yours on the right, hers on the left."""
    MAXW = 560
    KEEP = 300  # oldest messages are dropped past this, so a long session stays light

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setAutoFillBackground(False)
        body = QWidget()
        body.setObjectName("msgbody")
        body.setStyleSheet("#msgbody { background: transparent; }")
        self._lay = QVBoxLayout(body)
        self._lay.setContentsMargins(14, 14, 14, 14)
        self._lay.setSpacing(8)
        self._lay.addStretch(1)
        self.setWidget(body)
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda _lo, hi: bar.setValue(hi))  # stick to the newest message

    def resizeEvent(self, e):
        super().resizeEvent(e)
        side = max(18, (self.width() - 860) // 2)  # keep the conversation in a readable centred column
        self._lay.setContentsMargins(side, 14, side, 14)

    def add(self, who: str, text: str):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        label = QLabel(str(text))
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        if who in ("you", "rexa"):
            frame = QFrame()
            frame.setObjectName("bubble_" + who)
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(14, 9, 14, 10)
            label.setMaximumWidth(self.MAXW)
            fl.addWidget(label)
            if who == "you":
                h.addStretch(1)
                h.addWidget(frame)
            else:
                h.addWidget(frame)
                h.addStretch(1)
        else:
            label.setMaximumWidth(self.MAXW + 60)
            if who == "tool":
                label.setStyleSheet(f"color: {theme.MUTED}; font-size: 11px; padding-left: 6px;")
                label.setText("\u2192  " + str(text))
            else:
                label.setStyleSheet(f"color: {theme.WARN}; font-size: 12px; background: #2a2418; "
                                    "border-radius: 10px; padding: 7px 12px;")
            h.addWidget(label)
            h.addStretch(1)
        self._lay.insertWidget(self._lay.count() - 1, row)
        while self._lay.count() - 1 > self.KEEP:
            old = self._lay.takeAt(0)
            if old.widget():
                old.widget().deleteLater()


class StatusPill(QLabel):
    """The little 'idle / thinking...' pill. It also feeds the banner on the home screen."""

    def __init__(self, on_change):
        super().__init__("idle")
        self._on_change = on_change
        self.setObjectName("pill")

    def setText(self, text):
        super().setText(text)
        self._on_change(text)


class ChatWindow(QWidget):
    submitted = Signal(str)
    action = Signal(str, str)  # a tile on the home screen was used: (kind, payload)

    def __init__(self, icon: QIcon):
        super().__init__()
        self.setObjectName("chatwin")
        self.setWindowTitle("Rexa")
        self.setWindowIcon(icon)
        self.resize(1000, 680)
        self.setMinimumSize(780, 540)

        self.home = HomePage()
        self.home.action.connect(self.action.emit)
        self.log = MessageList()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.log)

        # ---- top bar: her face and name, Home / Chat tabs, state, voice, stop ----
        self.face = QLabel()
        self.face.setFixedSize(40, 40)
        name = QLabel("Rexa")
        name.setObjectName("title")
        self.nav_home = QPushButton("Home")
        self.nav_chat = QPushButton("Chat")
        group = QButtonGroup(self)
        for b in (self.nav_home, self.nav_chat):
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            group.addButton(b)
        self.nav_home.setChecked(True)
        self.nav_home.clicked.connect(lambda: self.show_page(0))
        self.nav_chat.clicked.connect(lambda: self.show_page(1))
        self.status = StatusPill(self.home.hero.set_state)
        self.tts_box = QCheckBox("Voice")
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setStyleSheet("padding: 7px 16px; border-radius: 16px;")
        header = QFrame()
        header.setObjectName("header")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(24, 16, 24, 8)
        hl.setSpacing(10)
        hl.addWidget(self.face)
        hl.addWidget(name)
        hl.addStretch(1)
        hl.addWidget(self.nav_home)
        hl.addWidget(self.nav_chat)
        hl.addStretch(1)
        hl.addWidget(self.status)
        hl.addWidget(self.tts_box)
        hl.addWidget(self.stop_btn)
        self.set_face(icon)

        # ---- bottom bar: one big "ask" pill, always there ----
        self.input = QLineEdit()
        self.input.setPlaceholderText(PLACEHOLDER)
        self.input.setMaximumWidth(780)
        self.input.setMinimumHeight(46)
        self.input.setStyleSheet("border-radius: 23px; padding: 8px 22px; font-size: 14px; "
                                 "background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.10);")
        self.mic_btn = QPushButton("\U0001F3A4")
        self.mic_btn.setToolTip("Talk to her (microphone)")
        self.mic_btn.setObjectName("quiet")
        self.mic_btn.setFixedSize(46, 46)
        self.mic_btn.setStyleSheet(ROUND_BTN)
        self.mic_btn.setVisible(False)
        self.send_btn = QPushButton("\u2191")
        self.send_btn.setToolTip("Send")
        self.send_btn.setFixedSize(46, 46)
        self.send_btn.setStyleSheet(ROUND_BTN)
        footer = QFrame()
        footer.setObjectName("footer")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(24, 8, 24, 20)
        fl.setSpacing(10)
        fl.addStretch(1)
        fl.addWidget(self.input, 100)
        fl.addWidget(self.mic_btn)
        fl.addWidget(self.send_btn)
        fl.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(header)
        layout.addWidget(self.stack, 1)
        layout.addWidget(footer)

        self.input.returnPressed.connect(self._send)
        self.send_btn.clicked.connect(self._send)

    # ---------- look ----------
    def paintEvent(self, _e):
        p = QPainter(self)
        r = self.rect()
        p.fillRect(r, QColor("#0d0d14"))
        glow = QRadialGradient(r.width() * 0.12, -30, r.width() * 0.75)
        glow.setColorAt(0, QColor(124, 92, 255, 80))
        glow.setColorAt(1, QColor(124, 92, 255, 0))
        p.fillRect(r, glow)
        glow2 = QRadialGradient(r.width() * 0.98, r.height() * 1.02, r.width() * 0.6)
        glow2.setColorAt(0, QColor(40, 120, 255, 55))
        glow2.setColorAt(1, QColor(40, 120, 255, 0))
        p.fillRect(r, glow2)
        p.end()

    def set_face(self, icon: QIcon):
        self.face.setPixmap(icon.pixmap(40, 40))

    def set_big_face(self, pixmap):
        self.home.hero.set_face(pixmap)

    def sync_tiles(self, settings):
        self.home.sync(settings)

    def show_page(self, index: int):
        self.stack.setCurrentIndex(index)
        (self.nav_home if index == 0 else self.nav_chat).setChecked(True)

    def set_listening(self, on: bool):
        self.mic_btn.setObjectName("rec" if on else "quiet")
        self.mic_btn.style().unpolish(self.mic_btn)
        self.mic_btn.style().polish(self.mic_btn)
        self.input.setPlaceholderText("listening..." if on else PLACEHOLDER)

    def _send(self):
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.show_page(1)
            self.submitted.emit(text)

    def add(self, who: str, text: str):
        self.log.add(who, text)
        if who == "you" or (who == "rexa" and self.isVisible()):
            self.show_page(1)  # a conversation is happening: show it

    def closeEvent(self, event):  # the X hides to the tray instead of quitting
        event.ignore()
        self.hide()


class ApprovalDialog(QDialog):
    """The 'are you sure?' box for risky things (shell commands, deleting files, ...)."""

    def __init__(self, text: str):
        super().__init__()
        lines = text.split("\n")
        reason = lines[1] if len(lines) > 1 else text
        detail = "\n".join(lines[3:]).strip()
        self.setWindowTitle("Rexa needs your ok")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setMinimumWidth(440)

        badge = QLabel("!")
        badge.setFixedSize(40, 40)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(f"background: {theme.WARN}; color: #1a1a24; border-radius: 20px; "
                            "font-size: 22px; font-weight: 800;")
        title = QLabel("Rexa wants to do something")
        title.setObjectName("title")
        sub = QLabel(reason)
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size: 14px;")
        head = QHBoxLayout()
        head.setSpacing(12)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(title)
        col.addWidget(sub)
        head.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        head.addLayout(col, 1)

        deny = QPushButton("Deny")
        deny.setObjectName("quiet")
        deny.setDefault(True)
        allow = QPushButton("Allow")
        deny.clicked.connect(self.reject)
        allow.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(deny)
        row.addWidget(allow)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 20, 20, 18)
        lay.setSpacing(14)
        lay.addLayout(head)
        if detail:
            code = QLabel(detail)
            code.setWordWrap(True)
            code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            code.setStyleSheet(f"background: {theme.INPUT}; border: 1px solid {theme.BORDER}; border-radius: 10px; "
                               "padding: 10px 12px; font-family: Consolas; font-size: 12px; "
                               f"color: {theme.MUTED};")
            lay.addWidget(code)
        lay.addLayout(row)
        deny.setFocus()


# ----------------------------------------------------------------------------
# the app
# ----------------------------------------------------------------------------
class Controller(QObject):
    def __init__(self, app: QApplication, icon: QIcon):
        super().__init__()
        self.app = app
        self.s = Settings()
        self.busy = False
        self._hid = False
        self.settings_dlg = None
        self.bridge = Bridge()
        self.window = ChatWindow(icon)
        self.listener = Listener(self.s)
        self.hotkeys = HotkeyManager()
        self._hk_sig = None
        self._task_source = ""       # "quick" or "chat": where the request that is running came from
        self._cmd_source = "chat"
        self._mic_source = "chat"

        self.speaker = Speaker(self.s)
        self.speaker.on_error = self.bridge.notice.emit

        hooks = Hooks(
            say=self._hook_say,
            event=self.bridge.event.emit,
            status=self.bridge.status.emit,
            confirm=self._hook_confirm,
        )
        self.agent = Agent(self.s, hooks)

        if not get_api_key():
            self.ask_for_key(first=True)
            self.agent.reload_client()

        # ---- tray ----
        self.tray = QSystemTrayIcon(icon)
        self.tray.setToolTip("Rexa")
        self.menu = QMenu()
        self.act_open = self.menu.addAction("Open chat")
        self.act_tts = self.menu.addAction("Voice replies")
        self.act_tts.setCheckable(True)
        self.act_avatar = self.menu.addAction("Show her on the desktop")
        self.act_avatar.setCheckable(True)
        self.act_chatter = self.menu.addAction("Random chatter")
        self.act_chatter.setCheckable(True)
        self.act_screen = self.menu.addAction("Comment on my screen")
        self.act_screen.setCheckable(True)
        self.act_wander = self.menu.addAction("Let her wander")
        self.act_wander.setCheckable(True)
        self.act_mic = self.menu.addAction("Microphone")
        self.act_mic.setCheckable(True)
        self.widget_menu = self.menu.addMenu("Widgets")
        for kind, label in KIND_LABELS.items():
            self.widget_menu.addAction(f"Add {label}").triggered.connect(lambda _=False, k=kind: self.add_widget(k))
        self.widget_menu.addSeparator()
        self.widget_menu.addAction("Remove all widgets").triggered.connect(lambda: self.widgets.remove("all"))
        self.act_settings = self.menu.addAction("Settings...")
        self.act_stop = self.menu.addAction("Stop everything")
        self.menu.addSeparator()
        self.act_quit = self.menu.addAction("Quit")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._tray_clicked)
        self.act_open.triggered.connect(self.show_window)
        self.act_stop.triggered.connect(self.stop_everything)
        self.act_quit.triggered.connect(self.quit)
        self.act_tts.toggled.connect(self.set_tts)
        self.act_avatar.toggled.connect(self.set_avatar_visible)
        self.act_chatter.toggled.connect(lambda v: self.set_flag("chatter", v))
        self.act_screen.toggled.connect(lambda v: self.set_flag("screen_opinions", v))
        self.act_wander.toggled.connect(lambda v: self.set_flag("avatar_wander", v))
        self.act_mic.toggled.connect(lambda v: self.set_flag("mic_enabled", v))
        self.act_settings.triggered.connect(self.show_settings)
        self.window.tts_box.toggled.connect(self.set_tts)
        self.window.stop_btn.clicked.connect(self.stop_everything)
        self.window.mic_btn.clicked.connect(lambda: self.toggle_mic("chat"))
        self.window.action.connect(self.on_action)
        self.window.submitted.connect(self.handle_input)
        self.sync_tts_widgets()
        self.tray.show()

        # ---- her picture on the desktop ----
        self.avatar = AvatarWidget(self.s)
        self.avatar.clicked.connect(self.on_avatar_click)
        self.avatar.open_chat.connect(self.show_window)
        self.avatar.open_settings.connect(self.show_settings)
        self.avatar.stop_requested.connect(self.stop_everything)
        self.avatar.changed.connect(self.refresh_icons)
        self.refresh_icons()

        # ---- speech bubble, desktop widgets, random chatter ----
        widgets.GUI = GuiCaller()  # lets the agent thread's tools drive the widgets safely
        self.bubble = Bubble(self.avatar)
        self.quick = QuickChat(self.avatar, self.s)
        self.quick.submitted.connect(lambda t: self.handle_input(t, source="quick"))
        self.quick.open_chat.connect(self.show_window)
        self.quick.mic_clicked.connect(lambda: self.toggle_mic("quick"))
        self.avatar.moved.connect(self.bubble.reposition)
        self.widgets = WidgetManager(self.s, self.avatar)
        widgets.MANAGER = self.widgets
        self.widgets.alert.connect(self.on_widget_alert)
        self.chatter = Chatter(self.s, lambda: self.busy)
        self.chatter.spoke.connect(self.on_chatter)
        threading.Thread(target=self._prewarm, daemon=True, name="rexa-prewarm").start()

        # ---- bridge -> GUI ----
        self.bridge.say.connect(self.on_say)
        self.bridge.event.connect(lambda t: self.window.add("tool", t))
        self.bridge.notice.connect(self.on_notice)
        self.bridge.status.connect(self.on_status)
        self.bridge.confirm.connect(self.on_confirm)
        self.bridge.summon.connect(self.summon)
        self.bridge.mic_toggle.connect(lambda: self.toggle_mic())
        self.bridge.mic_state.connect(self.on_mic_state)
        self.bridge.heard.connect(self.on_heard)
        self.bridge.done.connect(self.on_done)

        # ---- worker thread (one persistent thread: UI Automation needs to stay on one) ----
        self.tasks: "queue.Queue[str]" = queue.Queue()
        threading.Thread(target=self._worker, daemon=True, name="rexa-agent").start()

        self.setup_hotkeys()
        self.sync_toggles()
        self.sync_mic_widgets()
        self.app.aboutToQuit.connect(self._cleanup)

        if FIRST_RUN:
            self.window.add("rexa", "hey. i'm rexa, the laptop edition. tell me what to do with your windows and apps.")
            self.window.add("note", "tip: click my picture for a quick chat bubble, drag me wherever you like, "
                                    "or right-click me to change the image or shape.")
            self.window.add("note", HELP)
            self.show_window()
        else:
            hint = f" or press {pretty(self.s['hotkey'])}" if self.s["hotkeys_enabled"] and self.s["hotkey"] else ""
            self.tray.showMessage("Rexa is running", f"Click her picture, or the tray icon{hint}.",
                                  QSystemTrayIcon.MessageIcon.Information, 3000)

    # ---------- threads ----------
    def _worker(self):
        while True:
            text = self.tasks.get()
            try:
                self.agent.run(text)
            except Exception:
                log.exception("worker crashed on a task")
            finally:
                self.bridge.done.emit()

    def _hook_say(self, text: str):
        self.speaker.speak(text)
        self.bridge.say.emit(text)

    def _hook_confirm(self, text: str) -> bool:
        holder = Holder()
        self.bridge.confirm.emit(text, holder)
        deadline = time.monotonic() + 120
        while not holder.event.wait(0.2):
            if tools.STOP.is_set() or time.monotonic() > deadline:
                return False
        return holder.result

    # ---------- GUI slots ----------
    @Slot(str, object)
    def on_confirm(self, text, holder):
        self.tray.showMessage("Rexa needs your ok", text.split("\n")[1] if "\n" in text else text,
                              QSystemTrayIcon.MessageIcon.Warning, 4000)
        dlg = ApprovalDialog(text)
        dlg.exec()
        holder.result = dlg.result() == QDialog.DialogCode.Accepted
        holder.event.set()

    @Slot(str)
    def on_status(self, text):
        self.window.status.setText(text)
        self.tray.setToolTip(f"Rexa - {text}")
        if self._task_source == "quick" and text != "idle":
            self.quick.set_status(text)

    @Slot(str)
    def on_notice(self, text):
        self.window.add("note", text)
        if self.quick.isVisible() and not self.busy:
            self.quick.show_reply(text, done=False)

    @Slot()
    def on_done(self):
        self.busy = False
        if self._task_source == "quick":
            self.quick.set_busy(False)
        self._task_source = ""
        self.avatar.set_working(False)
        self.widgets.set_working(False)
        if self._hid:
            self._hid = False
            self.show_window()

    def _tray_clicked(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.window.isVisible() and self.window.isActiveWindow():
                self.window.hide()
            else:
                self.show_window()

    @Slot(str, str)
    def on_action(self, kind: str, payload: str):
        """A tile on the home screen was used."""
        if kind == "ask":
            if self.busy:
                self.on_notice("still working on the last thing. press stop to cancel it.")
            else:
                self.handle_input(payload)
        elif kind == "fill":
            self.window.input.setText(payload)
            self.window.input.setFocus()
        elif kind == "widget":
            self.add_widget(payload)
        elif kind == "widget-clear":
            self.widgets.remove("all")
        elif kind == "settings":
            self.show_settings()
        elif kind == "set":
            key, _, val = payload.partition("=")
            on = val == "1"
            if key == "tts":
                self.set_tts(on)
            elif key == "avatar_enabled":
                self.set_avatar_visible(on)
            else:
                self.set_flag(key, on)

    def on_avatar_click(self):
        if self.s["avatar_click_opens_chat"] or not self.s["avatar_enabled"]:
            self.toggle_chat()
        else:
            self.quick.toggle()

    @Slot()
    def summon(self):
        """The open-chat hotkey: the quick bubble if she's on the desktop, else the full window."""
        if self.s["avatar_enabled"] and not self.s["avatar_click_opens_chat"]:
            self.quick.toggle()
        else:
            self.show_window()

    def toggle_chat(self):
        if self.window.isVisible() and not self.window.isMinimized():
            self.window.hide()
        else:
            self.show_window()

    @Slot()
    def show_window(self):
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()
        self.window.input.setFocus()

    # ---------- speech, widgets, chatter ----------
    def _prewarm(self):
        """Read the Start menu app list once in the background so opening apps later is instant."""
        try:
            tools_plus._ps("Get-StartApps | ConvertTo-Json -Compress")
        except Exception:
            log.exception("prewarm failed")

    def _bubble_say(self, text: str):
        """A passing remark next to her picture (skipped while the quick chat bubble is open there)."""
        if self.s["avatar_enabled"] and not self.quick.isVisible():
            self.bubble.say(text)

    @Slot(str)
    def on_say(self, text):
        self.window.add("rexa", text)
        if self._task_source == "quick":
            self.quick.show_reply(text)  # she was asked through the quick bubble: answer there
        elif not self.window.isVisible() and not self._hid:
            self._bubble_say(text)  # chat is closed: show her answer next to her picture

    @Slot(str, str)
    def on_chatter(self, text, kind):
        self.window.add("rexa", text)
        self._bubble_say(text)
        self.speaker.speak(text)

    @Slot(str)
    def on_widget_alert(self, text):
        self.window.add("note", text)
        self._bubble_say(text)
        self.speaker.speak(text)

    def add_widget(self, kind):
        try:
            self.widgets.add(kind)
        except Exception as e:
            self.window.add("note", f"couldn't add that widget: {e}")

    def set_flag(self, key, on):
        self.s[key] = bool(on)
        self.apply_settings()

    def sync_toggles(self):
        for act, key in ((self.act_chatter, "chatter"), (self.act_screen, "screen_opinions"),
                         (self.act_wander, "avatar_wander"), (self.act_mic, "mic_enabled")):
            act.blockSignals(True)
            act.setChecked(bool(self.s[key]))
            act.blockSignals(False)
        self.window.sync_tiles(self.s)

    def widget_command(self, arg: str) -> str:
        parts = arg.split()
        sub = parts[0].lower() if parts else "list"
        try:
            if sub == "add" and len(parts) > 1:
                return self.widgets.add(parts[1], position=parts[2] if len(parts) > 2 else "")
            if sub in ("clear", "remove") and (len(parts) == 1 or parts[1].lower() == "all"):
                return self.widgets.remove("all")
            if sub == "remove" and len(parts) > 1:
                return self.widgets.remove(parts[1])
            if sub == "list":
                rows = self.widgets.describe()
                return "\n".join(f"{w['id']}: {w['kind']} at {w['x']},{w['y']}" for w in rows) or "no widgets yet"
        except Exception as e:
            return f"couldn't do that: {e}"
        return f"usage: /widget add KIND [spot] | /widget list | /widget remove ID | /widget clear. kinds: {', '.join(KIND_LABELS)}"

    # ---------- avatar + settings ----------
    def refresh_icons(self):
        """Her picture doubles as the tray icon and window icon."""
        icon = render_icon(self.s)
        self.tray.setIcon(icon)
        self.window.setWindowIcon(icon)
        self.window.set_face(icon)
        self.window.set_big_face(render_pixmap(self.s, 112))
        self.window.sync_tiles(self.s)
        if self.settings_dlg is not None:
            self.settings_dlg.setWindowIcon(icon)
        self.act_avatar.blockSignals(True)
        self.act_avatar.setChecked(bool(self.s["avatar_enabled"]))
        self.act_avatar.blockSignals(False)

    def set_avatar_visible(self, on: bool):
        self.s["avatar_enabled"] = bool(on)
        self.avatar.reload()
        if self.settings_dlg is not None:
            self.settings_dlg.sync()

    def apply_settings(self):
        """Called by the settings window after any change."""
        self.avatar.reload()
        self.widgets.apply_settings()
        self.chatter.reschedule()
        if not self.s["tts"]:
            self.speaker.stop()
        self.sync_tts_widgets()
        self.sync_toggles()
        self.sync_mic_widgets()
        self.setup_hotkeys()

    @Slot()
    def show_settings(self):
        if self.settings_dlg is None:
            self.settings_dlg = SettingsDialog(self.s, self.avatar, self.apply_settings, render_icon(self.s),
                                               self.widgets)
        self.settings_dlg.show()  # showEvent re-syncs every control
        self.settings_dlg.raise_()
        self.settings_dlg.activateWindow()

    # ---------- actions ----------
    def set_tts(self, on: bool):
        self.s["tts"] = bool(on)
        if not on:
            self.speaker.stop()
        self.sync_tts_widgets()

    def sync_tts_widgets(self):
        for widget in (self.act_tts, self.window.tts_box):
            widget.blockSignals(True)
            widget.setChecked(bool(self.s["tts"]))
            widget.blockSignals(False)
        self.window.sync_tiles(self.s)
        if self.settings_dlg is not None:
            self.settings_dlg.sync()

    def stop_everything(self):
        tools.STOP.set()
        self.speaker.stop()
        self.bridge.status.emit("stopped")

    def hotkey_map(self) -> dict:
        if not self.s["hotkeys_enabled"]:
            return {}
        keys = {"open-chat": (self.s["hotkey"], self.bridge.summon.emit),
                "stop": (self.s["kill_hotkey"], self.stop_everything)}
        if self.s["mic_enabled"]:
            keys["microphone"] = (self.s["mic_hotkey"], self.bridge.mic_toggle.emit)
        return keys

    def setup_hotkeys(self):
        """(Re)register the global hotkeys, but only when the combos actually changed."""
        keys = self.hotkey_map()
        sig = tuple(sorted((name, combo) for name, (combo, _cb) in keys.items()))
        if sig == self._hk_sig:
            return
        self._hk_sig = sig
        for problem in self.hotkeys.apply(keys):
            log.warning("hotkey: %s", problem)
            self.window.add("note", problem)
            self.tray.showMessage("Rexa hotkey", problem, QSystemTrayIcon.MessageIcon.Warning, 6000)

    # ---------- microphone ----------
    def sync_mic_widgets(self):
        on = bool(self.s["mic_enabled"])
        self.window.mic_btn.setVisible(on)
        self.quick.sync_mic()
        if not on and self.listener.listening:
            self.listener.cancel()

    def toggle_mic(self, source=None):
        if not self.s["mic_enabled"]:
            self.bridge.notice.emit("the microphone is off. turn it on in /settings or with /mic on")
            return
        if self.listener.listening:
            self.listener.finish()  # second press = stop now and use what she heard
            return
        if self.busy:
            self.bridge.notice.emit("wait until she's done with the current task, then talk to her")
            return
        if source is None:  # hotkey or tray: use the quick bubble when she's on the desktop
            quick_ok = self.s["avatar_enabled"] and not self.s["avatar_click_opens_chat"]
            source = "quick" if quick_ok else "chat"
        self._mic_source = source
        self.speaker.stop()  # so she doesn't hear herself
        self.listener.start(self.bridge.heard.emit, self.bridge.notice.emit, self.bridge.mic_state.emit)

    @Slot(bool)
    def on_mic_state(self, on: bool):
        self.window.set_listening(on)
        self.quick.set_listening(on)
        self.window.status.setText("listening..." if on else "idle")

    @Slot(str)
    def on_heard(self, text: str):
        text = text.strip()
        if not text:
            self.on_notice("i couldn't make out any words, try again")
            return
        target = self._mic_source
        if self.s["mic_auto_send"]:
            self.handle_input(text, source=target)
        elif target == "quick":
            self.quick.open()
            self.quick.input.setText(text)
        else:
            self.show_window()
            self.window.input.setText(text)

    def ask_for_key(self, first=False) -> bool:
        text, ok = QInputDialog.getText(
            None, "Rexa setup" if first else "Groq API key",
            "Paste your Groq API key (it's stored in the Windows Credential Manager):",
            QLineEdit.EchoMode.Password,
        )
        if ok and text.strip():
            if not save_api_key(text):
                QMessageBox.warning(None, "Rexa", "Couldn't save the key to the Credential Manager. "
                                    "Set a GROQ_API_KEY environment variable instead.")
                os.environ["GROQ_API_KEY"] = text.strip()  # still works for this session
            return True
        return False

    def _cleanup(self):
        self.avatar.hide()
        self.bubble.hide()
        self.quick.hide()
        self.widgets.hide_all()
        tools.STOP.set()
        self.speaker.stop()
        self.hotkeys.stop()
        self.listener.cancel()

    def quit(self):
        self.tray.hide()
        self.app.quit()

    # ---------- input ----------
    def handle_input(self, text: str, source: str = "chat"):
        if text.startswith("/"):
            self._cmd_source = source
            self.window.add("you", text)
            self.command(text)
            return
        if self.busy:
            self.on_notice(f"still working on the last thing. press stop ({pretty(self.s['kill_hotkey']) or 'the stop button'}) to cancel it.")
            return
        self.window.add("you", text)
        self.busy = True
        self._task_source = source
        self.avatar.set_working(True)
        self.widgets.set_working(True)
        if source == "quick":
            self.quick.set_busy(True)
        elif self.s["hide_while_working"]:
            self._hid = True
            self.window.hide()
            self.quick.hide()
        self.tasks.put(text)

    def command(self, text: str):
        cmd, _, arg = text[1:].partition(" ")
        cmd, arg = cmd.lower(), arg.strip()

        def note(t):
            self.window.add("note", t)
            if self._cmd_source == "quick":
                self.quick.show_reply(t, done=False)

        if cmd == "help":
            note(HELP)
        elif cmd == "tts":
            if arg.lower() in ("on", "off"):
                self.set_tts(arg.lower() == "on")
                if arg.lower() == "on":
                    self.speaker.speak("voice is on", force=True)
                note(f"voice replies {arg.lower()}")
            else:
                note(f"voice replies are {'on' if self.s['tts'] else 'off'}. use /tts on or /tts off")
        elif cmd == "voice":
            if arg:
                self.s["voice"] = arg
                self.speaker.speak("this is my new voice", force=True)
                note(f"voice set to {arg}")
            else:
                note(f"current voice: {self.s['voice']}")
        elif cmd == "personality":
            if arg.lower() in PERSONALITIES:
                self.s["personality"] = arg.lower()
                note(f"personality: {arg.lower()}")
            else:
                note(f"current: {self.s['personality']}. options: {', '.join(PERSONALITIES)}")
        elif cmd == "persona":
            self.s["extra_instructions"] = arg[:600]
            note("extra instructions saved" if arg else "extra instructions cleared")
        elif cmd == "clear":
            self.agent.reset()
            note("conversation cleared")
        elif cmd == "stop":
            self.stop_everything()
        elif cmd == "hide":
            if arg.lower() in ("on", "off"):
                self.s["hide_while_working"] = arg.lower() == "on"
                note(f"hide while working: {arg.lower()}")
            else:
                note(f"hide while working is {'on' if self.s['hide_while_working'] else 'off'}")
        elif cmd == "settings":
            self.show_settings()
        elif cmd == "avatar":
            a = arg.lower()
            if a == "show":
                self.set_avatar_visible(True)
                note("she's on your desktop")
            elif a == "hide":
                self.set_avatar_visible(False)
                note("picture hidden. /avatar show brings her back")
            elif a == "reset":
                self.avatar.reset_position()
                self.set_avatar_visible(True)
                note("moved her back to the bottom-right corner")
            else:
                note("use /avatar show, /avatar hide or /avatar reset. change the image or shape in /settings")
        elif cmd in ("widget", "widgets"):
            note(self.widget_command(arg))
        elif cmd == "chatter":
            a = arg.lower()
            if a in ("on", "off"):
                self.set_flag("chatter", a == "on")
                note(f"random chatter {a}")
            elif a == "now":
                self.chatter.trigger("random", forced=True)
            else:
                note(f"random chatter is {'on' if self.s['chatter'] else 'off'}. use /chatter on, off or now")
        elif cmd == "screentalk":
            a = arg.lower()
            if a in ("on", "off"):
                self.set_flag("screen_opinions", a == "on")
                note("she'll comment on your screen now (screenshots go to Groq's vision model)" if a == "on"
                     else "screen comments off")
            elif a == "now":
                self.chatter.trigger("screen", forced=True)
            else:
                note(f"screen comments are {'on' if self.s['screen_opinions'] else 'off'}. use /screentalk on, off or now")
        elif cmd == "wander":
            if arg.lower() in ("on", "off"):
                self.set_flag("avatar_wander", arg.lower() == "on")
                note(f"wandering {arg.lower()}")
            else:
                note(f"wandering is {'on' if self.s['avatar_wander'] else 'off'}. use /wander on or off")
        elif cmd == "mic":
            a = arg.lower()
            if a in ("on", "off"):
                self.set_flag("mic_enabled", a == "on")
                note("microphone on: use the mic button or " + (pretty(self.s["mic_hotkey"]) or "the mic button")
                     if a == "on" else "microphone off")
            elif a == "now":
                self.toggle_mic(self._cmd_source)
            else:
                note(f"microphone is {'on' if self.s['mic_enabled'] else 'off'}. use /mic on, off or now")
        elif cmd == "speed":
            levels = {"fast": "low", "balanced": "medium", "smart": "high"}
            if arg.lower() in levels:
                self.s["reasoning_effort"] = levels[arg.lower()]
                note(f"speed: {arg.lower()} (reasoning effort {levels[arg.lower()]})")
            else:
                note(f"reasoning effort is {self.s['reasoning_effort']}. use /speed fast, balanced or smart")
        elif cmd == "model":
            if arg:
                self.s["model"] = arg
            note(f"agent model: {self.s['model']}")
        elif cmd == "visionmodel":
            if arg:
                self.s["vision_model"] = arg
            note(f"vision model: {self.s['vision_model']}")
        elif cmd == "models":
            threading.Thread(target=self._list_models, daemon=True).start()
        elif cmd == "key":
            if self.busy:
                note("wait until she's done with the current task")
            elif self.ask_for_key():
                self.agent.reload_client()
                note("api key updated")
        elif cmd == "logs":
            os.startfile(str(DATA_DIR))
        elif cmd == "quit":
            self.quit()
        else:
            note("unknown command. /help lists them")

    def _list_models(self):
        try:
            ids = sorted(m.id for m in self.agent.client.models.list().data)
            self.bridge.notice.emit("models on your key:\n" + "\n".join(ids))
        except Exception as e:
            self.bridge.notice.emit(f"couldn't list models: {e}")


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # she lives in the tray, not in a window
    app.setApplicationName("Rexa")
    theme.install(app)

    lock = QLockFile(os.path.join(tempfile.gettempdir(), "rexa_desktop.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "Rexa", "Rexa is already running. Look for her icon in the system tray.")
        return 0

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.warning(None, "Rexa", "No system tray found, so she can't show her icon.")

    controller = Controller(app, make_icon())  # noqa: F841 (keep a reference alive)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
