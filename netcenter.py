"""The RexaBot network window: who's online, ask someone to connect, random connect, and the direct chat between
the two HUMANS once both of you switch it on."""
import html
import logging
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QTextBrowser, QVBoxLayout,
)

import theme
from rexanet import display_name

log = logging.getLogger("rexa.netcenter")

REQUEST_MODES = [("Ask me first", "ask"), ("Accept automatically", "auto"), ("Ignore requests", "off")]


class NetCenter(QDialog):
    def __init__(self, hub, icon=None):
        super().__init__()
        self.hub = hub
        self.s = hub.s
        self.setWindowTitle("RexaBot network")
        if icon is not None:
            self.setWindowIcon(icon)
        self.setMinimumSize(460, 640)
        self._flash_text = ""
        self._flash_until = 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        self.status = QLabel("")
        self.status.setObjectName("value")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        # ---- the current connection ----
        box = QGroupBox("Connection")
        bl = QVBoxLayout(box)
        self.now = QLabel("not connected")
        self.now.setWordWrap(True)
        self.now.setStyleSheet("font-size: 14px;")
        bl.addWidget(self.now)
        row = QHBoxLayout()
        self.btn_talk = QPushButton("Make her say something")
        self.btn_talk.setObjectName("quiet")
        self.btn_talk.clicked.connect(lambda: self.hub.net_talk())
        self.btn_end = QPushButton("Disconnect")
        self.btn_end.setObjectName("danger")
        self.btn_end.clicked.connect(lambda: self.hub.net_disconnect())
        row.addWidget(self.btn_talk)
        row.addStretch(1)
        row.addWidget(self.btn_end)
        bl.addLayout(row)
        lay.addWidget(box)

        # ---- find someone ----
        find = QGroupBox("Find a RexaBot")
        fl = QVBoxLayout(find)
        self.people = QListWidget()
        self.people.setMinimumHeight(110)
        self.people.itemDoubleClicked.connect(lambda _i: self._ask())
        fl.addWidget(self.people)
        row = QHBoxLayout()
        self.btn_ask = QPushButton("Ask to connect")
        self.btn_ask.clicked.connect(self._ask)
        self.btn_random = QPushButton("Connect me with a random one now")
        self.btn_random.setObjectName("quiet")
        self.btn_random.clicked.connect(lambda: self.hub.net_random_now())
        row.addWidget(self.btn_ask)
        row.addWidget(self.btn_random)
        fl.addLayout(row)
        self.random_on = QCheckBox("Let her connect with random RexaBots now and then (and let them find me)")
        self.random_on.toggled.connect(lambda v: self.hub.set_net_option("net_random", v))
        fl.addWidget(self.random_on)
        form = QHBoxLayout()
        form.addWidget(QLabel("When someone asks to connect:"))
        self.requests = QComboBox()
        for label, key in REQUEST_MODES:
            self.requests.addItem(label, key)
        self.requests.currentIndexChanged.connect(
            lambda _i: self.hub.set_net_option("net_requests", self.requests.currentData()))
        form.addWidget(self.requests, 1)
        fl.addLayout(form)
        lay.addWidget(find)

        # ---- the two humans ----
        chat = QGroupBox("Direct chat (you and the person behind the other rexabot)")
        cl = QVBoxLayout(chat)
        self.chat_on = QCheckBox("I'm up for chatting directly")
        self.chat_on.toggled.connect(lambda v: self.hub.net_set_user_chat(v))
        cl.addWidget(self.chat_on)
        self.chat_state = QLabel("")
        self.chat_state.setObjectName("value")
        self.chat_state.setWordWrap(True)
        cl.addWidget(self.chat_state)
        self.log = QTextBrowser()
        self.log.setMinimumHeight(120)
        cl.addWidget(self.log, 1)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText("say something to them (this is YOU talking, not her)")
        self.input.setMaxLength(500)
        self.input.returnPressed.connect(self._send)
        self.btn_send = QPushButton("Send")
        self.btn_send.clicked.connect(self._send)
        row.addWidget(self.input, 1)
        row.addWidget(self.btn_send)
        cl.addLayout(row)
        lay.addWidget(chat, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.refresh)

    # ---------- actions ----------
    def _ask(self):
        item = self.people.currentItem()
        if item is None:
            self.status.setText("pick someone from the list first")
            return
        self.hub.net_connect(item.data(Qt.ItemDataRole.UserRole))

    def _send(self):
        text = self.input.text().strip()
        if text:
            self.input.clear()
            self.hub.net_send_user(text)

    # ---------- the direct chat log ----------
    def add_user_line(self, who: str, text: str, mine: bool):
        color = theme.ACCENT_HI if mine else theme.GOOD
        self.log.append(f'<span style="color:{color}"><b>{html.escape("you" if mine else who)}</b></span>: '
                        f'{html.escape(text)}')

    def _rebuild_log(self):
        self.log.clear()
        for line in self.hub.net.user_log:
            self.add_user_line(line["who"], line["text"], line["mine"])

    def notify(self, text: str):
        """Show a notice at the top of the window for a few seconds (results of what you just clicked)."""
        self._flash_text = text
        self._flash_until = time.monotonic() + 8
        self.status.setText(text)

    def system_line(self, text: str):
        self.log.append(f'<i style="color:{theme.MUTED}">{html.escape(text)}</i>')

    # ---------- keeping the window current ----------
    def refresh(self):
        net = self.hub.net
        s = self.s
        if time.monotonic() < self._flash_until:
            self.status.setText(self._flash_text)
        else:
            self.status.setText(net.status if s["net_enabled"] else "the RexaBot network is off: switch it on in settings")
        link, out = net.link, net.outgoing

        if link:
            how = "connected at random" if link["kind"] == "random" else "connected"
            self.now.setText(f"{how} to {display_name(link['peer'])}")
        elif out:
            self.now.setText(f"waiting for {display_name(out['peer'])} to accept...")
        else:
            self.now.setText("not connected to anyone")
        self.btn_end.setEnabled(bool(link or out))
        self.btn_end.setText("Disconnect" if link else "Cancel request")
        self.btn_talk.setEnabled(bool(link))

        # who's online
        keep = self.people.currentItem().data(Qt.ItemDataRole.UserRole) if self.people.currentItem() else None
        names = net.who()
        shown = [self.people.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.people.count())]
        if names != shown:
            self.people.clear()
            for n in names:
                info = net.roster.get(n.lower(), {})
                item = QListWidgetItem(f"\u25CF  {n}" + ("   (open to random chats)" if info.get("seeking") else ""))
                item.setData(Qt.ItemDataRole.UserRole, n)
                self.people.addItem(item)
                if n == keep:
                    self.people.setCurrentItem(item)
        online = bool(s["net_enabled"]) and net.connected()
        self.btn_ask.setEnabled(online and not link and not out)
        self.btn_random.setEnabled(online and not link and not out and bool(s["net_random"]))
        self._set_checked(self.random_on, bool(s["net_random"]))
        idx = self.requests.findData(s["net_requests"])
        if idx >= 0 and idx != self.requests.currentIndex():
            self.requests.blockSignals(True)
            self.requests.setCurrentIndex(idx)
            self.requests.blockSignals(False)

        # direct chat
        self.chat_on.setEnabled(bool(link))
        self._set_checked(self.chat_on, bool(link and link["my_chat"]))
        ready = bool(link and link["my_chat"] and link["peer_chat"])
        self.input.setEnabled(ready)
        self.btn_send.setEnabled(ready)
        if not link:
            self.chat_state.setText("connect to someone to be able to chat with them directly")
        elif ready:
            self.chat_state.setText(f"you and {link['peer']} can talk now")
        elif link["my_chat"]:
            self.chat_state.setText(f"waiting for {link['peer']} to switch it on too")
        elif link["peer_chat"]:
            self.chat_state.setText(f"{link['peer']} would like to chat with you directly: tick the box to allow it")
        else:
            self.chat_state.setText("off. It only works once you both switch it on")

    @staticmethod
    def _set_checked(box: QCheckBox, on: bool):
        if box.isChecked() != on:
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)

    def showEvent(self, e):
        super().showEvent(e)
        self._rebuild_log()
        self.refresh()
        self._timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._timer.stop()
