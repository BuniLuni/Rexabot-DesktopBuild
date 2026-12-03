"""One look for all of Rexa: colors, a global stylesheet, and the little icons the stylesheet needs.

Call theme.install(app) once after creating the QApplication. Every window (chat, settings, pop-ups, menus,
tooltips, scroll bars...) then shares the same style, so new windows look right without their own CSS.
"""
import logging

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap, QPolygonF

from settings import DATA_DIR

log = logging.getLogger("rexa.theme")

BG = "#13131b"          # window background
PANEL = "#1a1a24"       # menus, header, group boxes
CARD = "#222232"        # raised surfaces, quiet buttons
INPUT = "#0f0f15"       # text boxes
BORDER = "#2e2e44"
TEXT = "#ececf5"
MUTED = "#8b8ba5"
ACCENT = "#7c5cff"
ACCENT_HI = "#9279ff"
ACCENT_LO = "#5a3fd6"
GOOD = "#3ddc97"
WARN = "#ffb02e"
BAD = "#e5484d"
FONT = "Segoe UI"


def _make_icons():
    folder = DATA_DIR / "ui"
    folder.mkdir(exist_ok=True)

    def draw(name, size, color, points, width):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(color), width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
        p.end()
        path = folder / name
        pm.save(str(path), "PNG")
        return path.as_posix()

    return {
        "check": draw("check.png", 18, "#ffffff", [(4.6, 9.4), (7.8, 12.6), (13.4, 5.8)], 2.4),
        "down": draw("down.png", 12, "#a99bff", [(2.5, 4.2), (6, 7.8), (9.5, 4.2)], 1.8),
    }


def stylesheet(icons: dict) -> str:
    check = f'image: url("{icons["check"]}");' if icons.get("check") else ""
    down = f'image: url("{icons["down"]}");' if icons.get("down") else ""
    return f"""
* {{ font-family: '{FONT}'; font-size: 13px; color: {TEXT}; }}
QDialog, QMessageBox, QInputDialog, #chatwin {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QLabel#value {{ color: {MUTED}; font-size: 12px; }}
QLabel#title {{ font-size: 16px; font-weight: 700; }}
QLabel#status {{ color: {MUTED}; font-size: 12px; }}

QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {ACCENT}; border-radius: 6px; padding: 5px 8px; }}

QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; padding: 6px; }}
QMenu::item {{ padding: 7px 28px 7px 14px; border-radius: 7px; margin: 1px 2px; }}
QMenu::item:selected {{ background: {ACCENT_LO}; }}
QMenu::item:disabled {{ color: {MUTED}; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 6px 10px; }}

QLineEdit, QTextBrowser, QPlainTextEdit {{ background: {INPUT}; border: 1px solid {BORDER}; border-radius: 12px;
    padding: 8px 12px; selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border: 1px solid {ACCENT}; }}
QLineEdit:disabled {{ color: {MUTED}; }}

QPushButton {{ background: {ACCENT}; color: white; border: none; border-radius: 10px; padding: 8px 16px;
    font-weight: 600; }}
QPushButton:hover {{ background: {ACCENT_HI}; }}
QPushButton:pressed {{ background: {ACCENT_LO}; }}
QPushButton:disabled {{ background: {CARD}; color: {MUTED}; }}
QPushButton#quiet {{ background: {CARD}; color: {TEXT}; font-weight: 500; }}
QPushButton#quiet:hover {{ background: #2d2d42; }}
QPushButton#danger {{ background: {BAD}; }}
QPushButton#danger:hover {{ background: #f06469; }}
QPushButton#rec {{ background: {BAD}; }}

QCheckBox {{ spacing: 10px; padding: 4px 0; background: transparent; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 6px; border: 1px solid #44445f;
    background: {INPUT}; }}
QCheckBox::indicator:hover {{ border: 1px solid {ACCENT_HI}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border: 1px solid {ACCENT}; {check} }}

QComboBox {{ background: {INPUT}; border: 1px solid {BORDER}; border-radius: 10px; padding: 6px 12px; min-height: 20px; }}
QComboBox:hover, QComboBox:focus {{ border: 1px solid {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ {down} width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px;
    selection-background-color: {ACCENT_LO}; outline: none; }}

QSlider::groove:horizontal {{ height: 6px; background: {CARD}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: white; border: 2px solid {ACCENT}; width: 14px; height: 14px;
    margin: -6px 0; border-radius: 9px; }}

QGroupBox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 14px; margin-top: 16px;
    padding: 18px 12px 12px 12px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 14px; padding: 0 6px; color: #b5a9ff; background: {BG};
    border-radius: 4px; }}
QGroupBox QCheckBox, QGroupBox QLabel {{ font-weight: 400; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #3a3a55; border-radius: 3px; min-height: 30px; margin: 0 2px; }}
QScrollBar::handle:vertical:hover {{ background: #4d4d70; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #3a3a55; border-radius: 3px; min-width: 30px; }}

QFrame#bubble_you {{ background: {ACCENT}; border-radius: 16px; }}
QFrame#bubble_rexa {{ background: {CARD}; border-radius: 16px; border: 1px solid {BORDER}; }}
QFrame#bubble_you QLabel {{ color: white; }}
QFrame#header, QFrame#footer {{ background: transparent; border: none; }}
QLabel#section {{ font-size: 16px; font-weight: 700; color: #f4f4fb; padding-left: 4px; }}
QPushButton#nav {{ background: transparent; color: {MUTED}; border-radius: 17px; padding: 8px 22px; font-weight: 600; }}
QPushButton#nav:hover {{ color: {TEXT}; background: rgba(255,255,255,0.06); }}
QPushButton#nav:checked {{ background: rgba(255,255,255,0.13); color: white; }}
QLabel#pill {{ background: rgba(255,255,255,0.08); color: {MUTED}; border-radius: 10px; padding: 3px 10px; font-size: 11px; }}
QSpinBox, QDoubleSpinBox {{ background: {INPUT}; border: 1px solid {BORDER}; border-radius: 10px; padding: 5px 10px; min-height: 20px; }}
QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QListWidget {{ background: {INPUT}; border: 1px solid {BORDER}; border-radius: 12px; padding: 4px; outline: none; }}
QListWidget::item {{ padding: 6px 10px; border-radius: 8px; }}
QListWidget::item:selected {{ background: {ACCENT_LO}; }}
"""


def install(app):
    """Apply the shared style to the whole application."""
    try:
        icons = _make_icons()
    except Exception:
        log.exception("couldn't draw the ui icons")
        icons = {}
    app.setFont(QFont(FONT, 10))
    app.setStyleSheet(stylesheet(icons))
