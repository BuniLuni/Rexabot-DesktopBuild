"""Rexa's settings window: her picture, shape, size and a few everyday options.

Every control applies instantly (no OK button), so you see the avatar change as you tweak it.
"""
import logging

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from avatar import SHAPES, AvatarPreview, choose_avatar_image, clear_avatar_image
from hotkeys import parse as parse_hotkey
from config import GITHUB_REPO, VERSION
from personalities import personality_choices
from rexanet import NAME_RE
from widgets import KIND_LABELS

log = logging.getLogger("rexa.settingswindow")

CHATTER_PRESETS = [("Chatterbox (about every minute)", 1.0), ("Often (about every 3 minutes)", 3.0),
                   ("Normal (about every 6 minutes)", 6.0), ("Rarely (about every 15 minutes)", 15.0),
                   ("Hermit (about every 45 minutes)", 45.0), ("Custom", None)]


class SettingsDialog(QDialog):
    def __init__(self, settings, avatar, on_change, icon=None, widgets=None, hub=None):
        super().__init__()
        self.hub = hub  # the app controller (update check, network status, personality editor)
        self.s = settings
        self.widget_mgr = widgets
        self.avatar = avatar
        self.on_change = on_change
        self.setWindowTitle("Rexa settings")
        if icon is not None:
            self.setWindowIcon(icon)
        self.setMinimumWidth(450)
        self.resize(470, 720)

        content = QWidget()
        root = QVBoxLayout(content)
        root.addWidget(self._build_avatar_box())
        root.addWidget(self._build_general_box())
        root.addWidget(self._build_mic_box())
        root.addWidget(self._build_hotkeys_box())
        root.addWidget(self._build_behavior_box())
        root.addWidget(self._build_fx_box())
        root.addWidget(self._build_net_box())
        root.addWidget(self._build_update_box())
        root.addWidget(self._build_widgets_box())
        root.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(content)

        close = QPushButton("Close")
        close.clicked.connect(self.hide)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        heading = QLabel("Rexa settings")
        heading.setObjectName("title")
        outer.addWidget(heading)
        outer.addWidget(scroll, 1)
        outer.addLayout(row)
        self.sync()

    # ---------- layout ----------
    def _build_avatar_box(self) -> QGroupBox:
        box = QGroupBox("Her look")
        lay = QVBoxLayout(box)

        top = QHBoxLayout()
        self.preview = AvatarPreview(self.s, 130)
        top.addWidget(self.preview)
        btns = QVBoxLayout()
        pick = QPushButton("Choose picture...")
        pick.clicked.connect(self._pick_image)
        clear = QPushButton("Use default picture")
        clear.setObjectName("quiet")
        clear.clicked.connect(self._clear_image)
        reset = QPushButton("Reset position")
        reset.setObjectName("quiet")
        reset.clicked.connect(self._reset_pos)
        btns.addWidget(pick)
        btns.addWidget(clear)
        btns.addWidget(reset)
        btns.addStretch(1)
        top.addLayout(btns, 1)
        lay.addLayout(top)

        form = QFormLayout()
        self.shape = QComboBox()
        for key, label in SHAPES.items():
            self.shape.addItem(label, key)
        self.shape.currentIndexChanged.connect(
            lambda _i: self._set("avatar_shape", self.shape.currentData()))
        form.addRow("Shape", self.shape)

        self.size, self.size_lbl = self._slider(60, 400, "avatar_size", "px")
        form.addRow("Size", self._with_label(self.size, self.size_lbl))
        self.opacity, self.opacity_lbl = self._slider(30, 100, "avatar_opacity", "%")
        form.addRow("Opacity", self._with_label(self.opacity, self.opacity_lbl))
        lay.addLayout(form)

        self.enabled = QCheckBox("Show her on the desktop")
        self.enabled.toggled.connect(lambda v: self._set("avatar_enabled", v))
        self.on_top = QCheckBox("Keep her above other windows")
        self.on_top.toggled.connect(lambda v: self._set("avatar_on_top", v))
        self.click_through = QCheckBox("Let clicks pass through her while she's working")
        self.click_through.toggled.connect(lambda v: self._set("avatar_click_through_when_working", v))
        self.click_chat = QCheckBox("Clicking her opens the full chat window (instead of the quick bubble)")
        self.click_chat.toggled.connect(lambda v: self._set("avatar_click_opens_chat", v))
        lay.addWidget(self.enabled)
        lay.addWidget(self.on_top)
        lay.addWidget(self.click_through)
        lay.addWidget(self.click_chat)

        border_row = QHBoxLayout()
        self.border = QCheckBox("Border")
        self.border.toggled.connect(lambda v: self._set("avatar_border", v))
        self.border_btn = QPushButton("Border color...")
        self.border_btn.setObjectName("quiet")
        self.border_btn.clicked.connect(self._pick_border_color)
        border_row.addWidget(self.border)
        border_row.addStretch(1)
        border_row.addWidget(self.border_btn)
        lay.addLayout(border_row)
        return box

    def _build_general_box(self) -> QGroupBox:
        box = QGroupBox("Rexa")
        form = QFormLayout(box)

        self.personality = QComboBox()
        self._fill_personalities()
        self.personality.currentIndexChanged.connect(
            lambda _i: self._set("personality", self.personality.currentData()))
        edit_p = QPushButton("Write your own...")
        edit_p.setObjectName("quiet")
        edit_p.clicked.connect(lambda: self.hub and self.hub.open_personality_editor())
        row_p = QHBoxLayout()
        row_p.setContentsMargins(0, 0, 0, 0)
        row_p.addWidget(self.personality, 1)
        row_p.addWidget(edit_p)
        holder_p = QWidget()
        holder_p.setLayout(row_p)
        form.addRow("Personality", holder_p)

        self.tts = QCheckBox("Voice replies")
        self.tts.toggled.connect(lambda v: self._set("tts", v))
        form.addRow("", self.tts)

        self.voice = QLineEdit()
        self.voice.setPlaceholderText("en-US-AriaNeural")
        self.voice.editingFinished.connect(self._voice_changed)
        form.addRow("Voice", self.voice)

        self.hide_working = QCheckBox("Hide the chat window while she works")
        self.hide_working.toggled.connect(lambda v: self._set("hide_while_working", v))
        form.addRow("", self.hide_working)
        return box

    def _build_mic_box(self) -> QGroupBox:
        box = QGroupBox("Microphone")
        lay = QVBoxLayout(box)
        self.mic = QCheckBox("Enable the microphone (adds mic buttons and the mic hotkey)")
        self.mic.toggled.connect(lambda v: self._set("mic_enabled", v))
        self.mic_auto = QCheckBox("Send what she hears right away")
        self.mic_auto.toggled.connect(lambda v: self._set("mic_auto_send", v))
        note = QLabel("It only records after you press a mic button or the mic hotkey, stops when you stop talking, "
                      "and sends that one clip to Groq to be turned into text.")
        note.setObjectName("value")
        note.setWordWrap(True)
        lay.addWidget(self.mic)
        lay.addWidget(self.mic_auto)
        lay.addWidget(note)
        return box

    def _build_hotkeys_box(self) -> QGroupBox:
        box = QGroupBox("Global hotkeys")
        lay = QVBoxLayout(box)
        self.hk_on = QCheckBox("Enable global hotkeys")
        self.hk_on.toggled.connect(lambda v: self._set("hotkeys_enabled", v))
        lay.addWidget(self.hk_on)
        form = QFormLayout()
        self.hk_edits = {}
        for key, label in (("hotkey", "Open quick chat"), ("kill_hotkey", "Stop everything"),
                           ("mic_hotkey", "Start / stop mic")):
            edit = QLineEdit()
            edit.setPlaceholderText("blank = off, e.g. ctrl+alt+shift+r")
            edit.editingFinished.connect(lambda k=key: self._hotkey_changed(k))
            self.hk_edits[key] = edit
            form.addRow(label, edit)
        lay.addLayout(form)
        note = QLabel("Windows keeps some combos for itself (ctrl+alt+esc, win+...). If one is taken, Rexa says so "
                      "in the chat and that hotkey stays off. ctrl+alt+shift+letter is almost always free.")
        note.setObjectName("value")
        note.setWordWrap(True)
        lay.addWidget(note)
        return box

    def _hotkey_changed(self, key):
        edit = self.hk_edits[key]
        text = edit.text().strip().lower().replace(" ", "")
        if text:
            try:
                parse_hotkey(text)
            except ValueError as e:
                edit.setStyleSheet("border: 1px solid #c0392b;")
                edit.setToolTip(str(e))
                return
        edit.setStyleSheet("")
        edit.setToolTip("")
        if text != self.s[key]:
            self._set(key, text)

    def _build_behavior_box(self) -> QGroupBox:
        box = QGroupBox("Her behavior")
        lay = QVBoxLayout(box)
        self.chatter = QCheckBox("Say random stuff now and then (speech bubble)")
        self.chatter.toggled.connect(lambda v: self._set("chatter", v))
        lay.addWidget(self.chatter)
        form = QFormLayout()
        self.chatter_preset = QComboBox()
        for label, mins in CHATTER_PRESETS:
            self.chatter_preset.addItem(label, mins)
        self.chatter_preset.activated.connect(self._chatter_preset_chosen)
        form.addRow("How often", self.chatter_preset)
        self.chatter_min = QDoubleSpinBox()
        self.chatter_min.setRange(0.25, 180.0)
        self.chatter_min.setSingleStep(0.5)
        self.chatter_min.setDecimals(2)
        self.chatter_min.setSuffix(" min")
        self.chatter_min.setKeyboardTracking(False)
        self.chatter_min.valueChanged.connect(lambda v: self._set("chatter_minutes", float(v)))
        form.addRow("About every", self.chatter_min)
        lay.addLayout(form)
        self.screen_op = QCheckBox("Give opinions on what's on my screen")
        self.screen_op.setToolTip("Sends a downscaled screenshot to your Groq vision model every so often. "
                                  "She skips login, banking and private-browsing windows.")
        self.screen_op.toggled.connect(lambda v: self._set("screen_opinions", v))
        note = QLabel("(sends screenshots to Groq; skips login, banking and private windows)")
        note.setObjectName("value")
        self.wander = QCheckBox("Wander around the screen on her own")
        self.wander.toggled.connect(lambda v: self._set("avatar_wander", v))
        lay.addWidget(self.screen_op)
        lay.addWidget(note)
        lay.addWidget(self.wander)
        return box

    # ---------- window powers ----------
    def _build_fx_box(self) -> QGroupBox:
        box = QGroupBox("Window powers")
        lay = QVBoxLayout(box)
        self.fx_follow = QCheckBox("Jump to my active window on her own")
        self.fx_follow.toggled.connect(lambda v: self._set("fx_follow_active", v))
        self.fx_perch = QCheckBox("Hop on top of windows now and then (she rides them when they move)")
        self.fx_perch.toggled.connect(lambda v: self._set("fx_perch", v))
        self.fx_drag = QCheckBox("Grab a window by its title bar and drag it around")
        self.fx_drag.toggled.connect(lambda v: self._set("fx_drag", v))
        for w in (self.fx_follow, self.fx_perch, self.fx_drag):
            lay.addWidget(w)
        form = QFormLayout()
        self.fx_secs = QSpinBox()
        self.fx_secs.setRange(10, 900)
        self.fx_secs.setSingleStep(10)
        self.fx_secs.setSuffix(" s")
        self.fx_secs.setKeyboardTracking(False)
        self.fx_secs.valueChanged.connect(lambda v: self._set("fx_seconds", int(v)))
        form.addRow("Sit / drag about every", self.fx_secs)
        lay.addLayout(form)
        note = QLabel("Each one is off until you switch it on. She never moves maximized or full-screen windows, "
                      "waits while a mouse button is held, and the Stop button / hotkey cancels her at once.")
        note.setObjectName("value")
        note.setWordWrap(True)
        lay.addWidget(note)
        return box

    # ---------- RexaBot network ----------
    def _build_net_box(self) -> QGroupBox:
        box = QGroupBox("RexaBot network")
        lay = QVBoxLayout(box)
        self.net_on = QCheckBox("Talk to other people's RexaBots (sending and receiving, one switch)")
        self.net_on.toggled.connect(lambda v: self._set("net_enabled", v))
        lay.addWidget(self.net_on)
        form = QFormLayout()
        self.net_user = QLineEdit()
        self.net_user.setPlaceholderText("your name on the network, e.g. Luni")
        self.net_user.setMaxLength(24)
        self.net_user.editingFinished.connect(self._net_user_changed)
        form.addRow("Username", self.net_user)
        lay.addLayout(form)
        self.net_reply = QCheckBox("Let her answer direct messages by herself")
        self.net_reply.toggled.connect(lambda v: self._set("net_auto_reply", v))
        lay.addWidget(self.net_reply)
        self.net_random = QCheckBox("Connect with random RexaBots now and then (and let them find me)")
        self.net_random.toggled.connect(lambda v: self._set("net_random", v))
        lay.addWidget(self.net_random)
        self.net_share = QCheckBox("Let the bots she talks to see her picture (a small copy is uploaded)")
        self.net_share.toggled.connect(lambda v: self._set("net_share_avatar", v))
        lay.addWidget(self.net_share)
        self.net_chat_auto = QCheckBox("Switch direct chat (me and the other person) on as soon as we connect")
        self.net_chat_auto.toggled.connect(lambda v: self._set("net_user_chat_auto", v))
        lay.addWidget(self.net_chat_auto)
        form2 = QFormLayout()
        self.net_requests = QComboBox()
        for label, key in (("Ask me first", "ask"), ("Accept automatically", "auto"), ("Ignore requests", "off")):
            self.net_requests.addItem(label, key)
        self.net_requests.currentIndexChanged.connect(
            lambda _i: self._set("net_requests", self.net_requests.currentData()))
        form2.addRow("Connection requests", self.net_requests)
        lay.addLayout(form2)
        open_net = QPushButton("Open the connections window...")
        open_net.setObjectName("quiet")
        open_net.clicked.connect(lambda: self.hub.show_net_center() if self.hub is not None else None)
        lay.addWidget(open_net)
        self.net_status = QLabel("off")
        self.net_status.setObjectName("value")
        self.net_status.setWordWrap(True)
        who = QPushButton("Who's online")
        who.setObjectName("quiet")
        who.clicked.connect(self._show_online)
        row = QHBoxLayout()
        row.addWidget(self.net_status, 1)
        row.addWidget(who)
        lay.addLayout(row)
        self.net_url = QLineEdit()
        self.net_url.setPlaceholderText("Supabase URL (blank = the built-in one)")
        self.net_url.editingFinished.connect(lambda: self._text_setting("net_url", self.net_url))
        self.net_key = QLineEdit()
        self.net_key.setPlaceholderText("Supabase anon key (blank = the built-in one)")
        self.net_key.editingFinished.connect(lambda: self._text_setting("net_key", self.net_key))
        lay.addWidget(self.net_url)
        lay.addWidget(self.net_key)
        note = QLabel("Others see your messages as \"came from <username>'s rexabot\". What other bots send is only "
                      "shown to you or answered in character with no tools, so it can never make her do things "
                      "on your PC. Block someone with /rexanet block NAME.")
        note.setObjectName("value")
        note.setWordWrap(True)
        lay.addWidget(note)
        self._net_timer = QTimer(self)
        self._net_timer.setInterval(1500)
        self._net_timer.timeout.connect(self._refresh_net)
        return box

    def _net_user_changed(self):
        text = self.net_user.text().strip()
        if text and not NAME_RE.match(text):
            self.net_user.setStyleSheet("border: 1px solid #c0392b;")
            self.net_user.setToolTip("2-24 characters: letters, numbers, _ . -")
            return
        self.net_user.setStyleSheet("")
        self.net_user.setToolTip("")
        if text != self.s["net_username"]:
            self._set("net_username", text)

    def _text_setting(self, key, edit):
        text = edit.text().strip()
        if text != self.s[key]:
            self._set(key, text)

    def _refresh_net(self):
        if self.hub is not None:
            self.net_status.setText(self.hub.net.status)

    def _show_online(self):
        if self.hub is None:
            return
        if not self.s["net_enabled"]:
            self.net_status.setText("switch the network on first")
            return
        names = self.hub.net.who()
        self.net_status.setText(("online: " + ", ".join(names)) if names else "nobody else is online right now")

    # ---------- updates ----------
    def _build_update_box(self) -> QGroupBox:
        box = QGroupBox("Updates")
        lay = QVBoxLayout(box)
        self.up_check = QCheckBox("Check her GitHub page for new versions")
        self.up_check.toggled.connect(lambda v: self._set("auto_update", v))
        self.up_install = QCheckBox("Install them by themselves (she restarts)")
        self.up_install.toggled.connect(lambda v: self._set("auto_update_install", v))
        lay.addWidget(self.up_check)
        lay.addWidget(self.up_install)
        form = QFormLayout()
        self.up_hours = QSpinBox()
        self.up_hours.setRange(1, 72)
        self.up_hours.setSuffix(" h")
        self.up_hours.setKeyboardTracking(False)
        self.up_hours.valueChanged.connect(lambda v: self._set("update_check_hours", int(v)))
        form.addRow("Check every", self.up_hours)
        self.up_repo = QLineEdit()
        self.up_repo.setPlaceholderText(f"{GITHUB_REPO}  (owner/repo)")
        self.up_repo.editingFinished.connect(lambda: self._text_setting("update_repo", self.up_repo))
        form.addRow("GitHub repo", self.up_repo)
        lay.addLayout(form)
        now = QPushButton("Check now")
        now.setObjectName("quiet")
        now.clicked.connect(lambda: self.hub and self.hub.check_updates(manual=True))
        row = QHBoxLayout()
        label = QLabel(f"You have v{VERSION}")
        label.setObjectName("value")
        row.addWidget(label, 1)
        row.addWidget(now)
        lay.addLayout(row)
        return box

    def _fill_personalities(self):
        # restore the PREVIOUS blocked state (sync() already blocks this box); unblocking unconditionally made
        # sync() fire currentIndexChanged -> apply_settings -> sync() ... until RecursionError
        was_blocked = self.personality.blockSignals(True)
        try:
            self.personality.clear()
            for key, label in personality_choices(self.s):
                self.personality.addItem(label, key)
        finally:
            self.personality.blockSignals(was_blocked)

    def _chatter_preset_chosen(self, _index):
        mins = self.chatter_preset.currentData()
        if mins is not None:
            self._set("chatter_minutes", float(mins))

    def _sync_chatter_preset(self):
        value = float(self.s["chatter_minutes"])
        idx = next((i for i, (_l, m) in enumerate(CHATTER_PRESETS) if m is not None and abs(m - value) < 0.01),
                   len(CHATTER_PRESETS) - 1)
        self.chatter_preset.setCurrentIndex(idx)

    def _build_widgets_box(self) -> QGroupBox:
        box = QGroupBox("Desktop widgets")
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        self.widget_kind = QComboBox()
        for key, label in KIND_LABELS.items():
            self.widget_kind.addItem(label.capitalize(), key)
        add = QPushButton("Add")
        add.clicked.connect(self._add_widget)
        clear = QPushButton("Remove all")
        clear.setObjectName("quiet")
        clear.clicked.connect(lambda: self.widget_mgr and self.widget_mgr.remove("all"))
        row.addWidget(self.widget_kind, 1)
        row.addWidget(add)
        row.addWidget(clear)
        lay.addLayout(row)
        self.w_on_top = QCheckBox("Keep widgets above other windows")
        self.w_on_top.toggled.connect(lambda v: self._set("widgets_on_top", v))
        self.w_click = QCheckBox("Let clicks pass through widgets while she's working")
        self.w_click.toggled.connect(lambda v: self._set("widgets_click_through_when_working", v))
        lay.addWidget(self.w_on_top)
        lay.addWidget(self.w_click)
        return box

    def _add_widget(self):
        if self.widget_mgr is not None:
            try:
                self.widget_mgr.add(self.widget_kind.currentData())
            except Exception:
                log.exception("couldn't add widget")

    def _slider(self, lo, hi, key, unit):
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        lbl = QLabel("")
        lbl.setObjectName("value")
        lbl.setMinimumWidth(48)

        def moved(v):
            lbl.setText(f"{v}{unit}")

        sl.valueChanged.connect(moved)
        # only write settings when the handle is let go, so we don't rebuild her 60 times a drag
        sl.sliderReleased.connect(lambda: self._set(key, sl.value()))
        sl.actionTriggered.connect(lambda _a, s=sl, k=key: self._keyboard_step(s, k))
        return sl, lbl

    def _keyboard_step(self, slider, key):
        # arrow keys / page up/down / clicking the groove (not dragging)
        if not slider.isSliderDown():
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self._set(key, slider.value()))

    @staticmethod
    def _with_label(slider, label):
        w = QHBoxLayout()
        w.setContentsMargins(0, 0, 0, 0)
        w.addWidget(slider, 1)
        w.addWidget(label)
        from PySide6.QtWidgets import QWidget
        holder = QWidget()
        holder.setLayout(w)
        return holder

    # ---------- state ----------
    def sync(self):
        """Pull every control from the current settings (without writing anything back)."""
        widgets = (self.shape, self.size, self.opacity, self.enabled, self.on_top, self.click_through,
                   self.border, self.personality, self.tts, self.voice, self.hide_working,
                   self.chatter, self.chatter_min, self.chatter_preset, self.screen_op, self.wander, self.w_on_top,
                   self.w_click, self.click_chat, self.mic, self.mic_auto, self.hk_on, *self.hk_edits.values(),
                   self.fx_follow, self.fx_perch, self.fx_drag, self.fx_secs, self.net_on, self.net_user,
                   self.net_reply, self.net_random, self.net_share, self.net_chat_auto, self.net_requests,
                   self.net_url, self.net_key, self.up_check, self.up_install, self.up_hours,
                   self.up_repo)
        for w in widgets:
            w.blockSignals(True)
        try:
            self.shape.setCurrentIndex(max(0, self.shape.findData(self.s["avatar_shape"])))
            self.size.setValue(int(self.s["avatar_size"]))
            self.size_lbl.setText(f"{int(self.s['avatar_size'])}px")
            self.opacity.setValue(int(self.s["avatar_opacity"]))
            self.opacity_lbl.setText(f"{int(self.s['avatar_opacity'])}%")
            self.enabled.setChecked(bool(self.s["avatar_enabled"]))
            self.on_top.setChecked(bool(self.s["avatar_on_top"]))
            self.click_through.setChecked(bool(self.s["avatar_click_through_when_working"]))
            self.border.setChecked(bool(self.s["avatar_border"]))
            self._fill_personalities()
            self.personality.setCurrentIndex(max(0, self.personality.findData(self.s["personality"])))
            self.tts.setChecked(bool(self.s["tts"]))
            self.voice.setText(str(self.s["voice"]))
            self.hide_working.setChecked(bool(self.s["hide_while_working"]))
            self.chatter.setChecked(bool(self.s["chatter"]))
            self.chatter_min.setValue(float(self.s["chatter_minutes"]))
            self._sync_chatter_preset()
            self.fx_follow.setChecked(bool(self.s["fx_follow_active"]))
            self.fx_perch.setChecked(bool(self.s["fx_perch"]))
            self.fx_drag.setChecked(bool(self.s["fx_drag"]))
            self.fx_secs.setValue(int(self.s["fx_seconds"]))
            self.net_on.setChecked(bool(self.s["net_enabled"]))
            self.net_user.setText(str(self.s["net_username"]))
            self.net_reply.setChecked(bool(self.s["net_auto_reply"]))
            self.net_random.setChecked(bool(self.s["net_random"]))
            self.net_share.setChecked(bool(self.s["net_share_avatar"]))
            self.net_chat_auto.setChecked(bool(self.s["net_user_chat_auto"]))
            self.net_requests.setCurrentIndex(max(0, self.net_requests.findData(self.s["net_requests"])))
            self.net_url.setText(str(self.s["net_url"]))
            self.net_key.setText(str(self.s["net_key"]))
            self.up_check.setChecked(bool(self.s["auto_update"]))
            self.up_install.setChecked(bool(self.s["auto_update_install"]))
            self.up_hours.setValue(int(self.s["update_check_hours"]))
            self.up_repo.setText(str(self.s["update_repo"]))
            self.screen_op.setChecked(bool(self.s["screen_opinions"]))
            self.wander.setChecked(bool(self.s["avatar_wander"]))
            self.w_on_top.setChecked(bool(self.s["widgets_on_top"]))
            self.w_click.setChecked(bool(self.s["widgets_click_through_when_working"]))
            self.click_chat.setChecked(bool(self.s["avatar_click_opens_chat"]))
            self.mic.setChecked(bool(self.s["mic_enabled"]))
            self.mic_auto.setChecked(bool(self.s["mic_auto_send"]))
            self.hk_on.setChecked(bool(self.s["hotkeys_enabled"]))
            for key, edit in self.hk_edits.items():
                edit.setText(str(self.s[key]))
                edit.setStyleSheet("")
        finally:
            for w in widgets:
                w.blockSignals(False)
        self._update_border_button()
        self.preview.refresh()

    def _update_border_button(self):
        color = QColor(self.s["avatar_border_color"])
        fg = "black" if color.lightness() > 140 else "white"
        self.border_btn.setStyleSheet(f"background: {color.name()}; color: {fg};")
        self.border_btn.setEnabled(bool(self.s["avatar_border"]))

    def _set(self, key, value):
        self.s[key] = value
        self.preview.refresh()
        self._update_border_button()
        self.on_change()

    # ---------- buttons ----------
    def _pick_image(self):
        if choose_avatar_image(self, self.s):
            self.preview.refresh()
            self.on_change()

    def _clear_image(self):
        clear_avatar_image(self.s)
        self.preview.refresh()
        self.on_change()

    def _reset_pos(self):
        self.avatar.reset_position()
        self.on_change()

    def _pick_border_color(self):
        color = QColorDialog.getColor(QColor(self.s["avatar_border_color"]), self, "Border color")
        if color.isValid():
            self._set("avatar_border_color", color.name())

    def _voice_changed(self):
        text = self.voice.text().strip()
        if text and text != self.s["voice"]:
            self._set("voice", text)

    # ---------- window behaviour ----------
    def showEvent(self, e):
        self.sync()  # she may have been changed from the right-click menu since last time
        self._net_timer.start()
        self._refresh_net()
        super().showEvent(e)

    def hideEvent(self, e):
        self._net_timer.stop()
        super().hideEvent(e)

    def closeEvent(self, e):
        e.ignore()
        self.hide()
