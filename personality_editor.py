"""A small window for writing her own personalities: pick one, edit the description, save, use it."""
import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton,
    QVBoxLayout,
)

from personalities import CUSTOM_PREFIX, MAX_CUSTOM, PERSONALITIES, TEMPLATE, custom_map

log = logging.getLogger("rexa.personality_editor")


class PersonalityEditor(QDialog):
    def __init__(self, settings, on_change, icon=None):
        super().__init__()
        self.s = settings
        self.on_change = on_change
        self.setWindowTitle("Her personalities")
        if icon is not None:
            self.setWindowIcon(icon)
        self.resize(640, 460)

        self.names = QListWidget()
        self.names.setMaximumWidth(190)
        self.names.currentTextChanged.connect(self._load)
        new = QPushButton("New")
        new.clicked.connect(self._new)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setObjectName("danger")
        self.delete_btn.clicked.connect(self._delete)
        left_btns = QHBoxLayout()
        left_btns.addWidget(new)
        left_btns.addWidget(self.delete_btn)
        left = QVBoxLayout()
        left.addWidget(QLabel("Your personalities"))
        left.addWidget(self.names, 1)
        left.addLayout(left_btns)

        self.name = QLineEdit()
        self.name.setPlaceholderText("name, e.g. grumpy wizard")
        self.name.setMaxLength(30)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(TEMPLATE)
        self.base = QComboBox()
        for key in PERSONALITIES:
            self.base.addItem(key.capitalize(), key)
        start = QPushButton("Start from this one")
        start.setObjectName("quiet")
        start.clicked.connect(self._copy_base)
        base_row = QHBoxLayout()
        base_row.addWidget(QLabel("Copy a built-in as a starting point:"))
        base_row.addWidget(self.base, 1)
        base_row.addWidget(start)
        self.note = QLabel("Describe how she talks and acts. She still follows her safety rules and still does the "
                           "task: this only changes her voice.")
        self.note.setObjectName("value")
        self.note.setWordWrap(True)
        save = QPushButton("Save")
        save.setObjectName("quiet")
        save.clicked.connect(self._save)
        use = QPushButton("Save and use her")
        use.clicked.connect(lambda: self._save(use=True))
        close = QPushButton("Close")
        close.setObjectName("quiet")
        close.clicked.connect(self.hide)
        btns = QHBoxLayout()
        btns.addStretch(1)
        btns.addWidget(close)
        btns.addWidget(save)
        btns.addWidget(use)
        right = QVBoxLayout()
        right.addWidget(QLabel("Name"))
        right.addWidget(self.name)
        right.addWidget(QLabel("Description"))
        right.addWidget(self.text, 1)
        right.addLayout(base_row)
        right.addWidget(self.note)
        right.addLayout(btns)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.addLayout(left)
        lay.addLayout(right, 1)
        self.refresh()

    # ---------- list ----------
    def refresh(self, select: str = ""):
        self.names.blockSignals(True)
        self.names.clear()
        for n in custom_map(self.s):
            self.names.addItem(n)
        self.names.blockSignals(False)
        items = self.names.findItems(select, Qt.MatchFlag.MatchExactly) if select else []
        if items:
            self.names.setCurrentItem(items[0])
        elif self.names.count():
            self.names.setCurrentRow(0)
        else:
            self._new()
        self.delete_btn.setEnabled(self.names.count() > 0)

    def _load(self, name: str):
        if name and name in custom_map(self.s):
            self.name.setText(name)
            self.text.setPlainText(custom_map(self.s)[name])

    def _new(self):
        self.names.blockSignals(True)
        self.names.clearSelection()
        self.names.setCurrentRow(-1)
        self.names.blockSignals(False)
        self.name.clear()
        self.text.setPlainText(TEMPLATE)
        self.name.setFocus()

    def _copy_base(self):
        self.text.setPlainText(PERSONALITIES[self.base.currentData()])

    # ---------- actions ----------
    def _save(self, use: bool = False):
        name = " ".join(self.name.text().split())
        text = self.text.toPlainText().strip()[:MAX_CUSTOM]
        if not name or not text:
            QMessageBox.information(self, "Rexa", "Give her personality a name and a description first.")
            return
        if name.lower() in PERSONALITIES:
            QMessageBox.information(self, "Rexa", f"'{name}' is one of the built-in personalities. Pick another name.")
            return
        data = dict(custom_map(self.s))
        for old in [k for k in data if k.lower() == name.lower() and k != name]:
            del data[old]
        data[name] = text
        self.s["custom_personalities"] = data
        if use:
            self.s["personality"] = CUSTOM_PREFIX + name
        self.refresh(select=name)
        self.on_change()

    def _delete(self):
        item = self.names.currentItem()
        if item is None:
            return
        name = item.text()
        data = dict(custom_map(self.s))
        data.pop(name, None)
        self.s["custom_personalities"] = data
        if self.s["personality"] == CUSTOM_PREFIX + name:
            self.s["personality"] = "sassy"
        self.refresh()
        self.on_change()

    def showEvent(self, e):
        self.refresh()
        super().showEvent(e)

    def closeEvent(self, e):
        e.ignore()
        self.hide()
