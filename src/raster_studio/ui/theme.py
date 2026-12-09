"""Dark, low-distraction theme."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = QColor(76, 145, 255)

STYLESHEET = """
QMainWindow, QDockWidget, QWidget { font-size: 9pt; }
QDockWidget::title { background: #2a2c30; padding: 4px 6px; }
QToolBar { background: #232428; border: none; spacing: 2px; padding: 3px; }
QToolButton { padding: 4px; border-radius: 3px; }
QToolButton:checked { background: #3d4a63; }
QToolButton:hover { background: #34363c; }
QTabBar::tab { background: #26272b; padding: 5px 12px; border: 1px solid #1c1d20; }
QTabBar::tab:selected { background: #34363c; }
QStatusBar { background: #232428; }
QStatusBar QLabel { padding: 0 6px; font-family: Consolas, 'DejaVu Sans Mono', monospace; }
QTreeWidget { background: #24252a; alternate-background-color: #282a2f; }
QGroupBox { border: 1px solid #3a3c42; border-radius: 3px; margin-top: 10px; padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 6px; padding: 0 3px; }
"""


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    p = QPalette()
    base = QColor(36, 37, 42)
    window = QColor(43, 44, 49)
    text = QColor(222, 224, 228)
    p.setColor(QPalette.ColorRole.Window, window)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(40, 42, 47))
    p.setColor(QPalette.ColorRole.ToolTipBase, QColor(30, 31, 35))
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, window)
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.BrightText, QColor(255, 80, 80))
    p.setColor(QPalette.ColorRole.Highlight, ACCENT)
    p.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(130, 132, 138))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor(110, 112, 118))
    app.setPalette(p)
    app.setStyleSheet(STYLESHEET)
