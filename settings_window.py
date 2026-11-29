"""Rexa's settings window: her picture, shape, size and a few everyday options.

Every control applies instantly (no OK button), so you see the avatar change as you tweak it.
"""
import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget,
)

from avatar import SHAPES, AvatarPreview, choose_avatar_image, clear_avatar_image
from hotkeys import parse as parse_hotkey
from personalities import PERSONALITIES
from widgets import KIND_LABELS

log = logging.getLogger("rexa.settingswindow")

class SettingsDialog(QDialog):
    def __init__(self, settings, avatar, on_change, icon=None, widgets=None):
        super().__init__()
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
        clear = QPushButton("Use default (R)")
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
        for name in PERSONALITIES:
            self.personality.addItem(name.capitalize(), name)
        self.personality.currentIndexChanged.connect(
            lambda _i: self._set("personality", self.personality.currentData()))
        form.addRow("Personality", self.personality)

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
        self.chatter_min, self.chatter_lbl = self._slider(1, 60, "chatter_minutes", " min")
        form.addRow("About every", self._with_label(self.chatter_min, self.chatter_lbl))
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
                   self.chatter, self.chatter_min, self.screen_op, self.wander, self.w_on_top, self.w_click,
                   self.click_chat, self.mic, self.mic_auto, self.hk_on, *self.hk_edits.values())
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
            self.personality.setCurrentIndex(max(0, self.personality.findData(self.s["personality"])))
            self.tts.setChecked(bool(self.s["tts"]))
            self.voice.setText(str(self.s["voice"]))
            self.hide_working.setChecked(bool(self.s["hide_while_working"]))
            self.chatter.setChecked(bool(self.s["chatter"]))
            self.chatter_min.setValue(int(self.s["chatter_minutes"]))
            self.chatter_lbl.setText(f"{int(self.s['chatter_minutes'])} min")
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
        super().showEvent(e)

    def closeEvent(self, e):
        e.ignore()
        self.hide()
