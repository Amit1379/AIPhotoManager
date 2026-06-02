"""
theme.py — Color scheme, fonts, and stylesheet for the desktop GUI.
"""

def load_stylesheet():
    """Return a unified stylesheet for all PySide6 widgets."""
    return """
    /* Main window and containers */
    QMainWindow {
        background-color: #f5f5f5;
        color: #333333;
    }

    QWidget {
        background-color: #f5f5f5;
        color: #333333;
    }

    /* Tab widget */
    QTabWidget::pane {
        border: 1px solid #e0e0e0;
    }

    QTabBar::tab {
        background-color: #eeeeee;
        color: #333333;
        padding: 8px 20px;
        border: 1px solid #e0e0e0;
        border-bottom: none;
        margin-right: 2px;
    }

    QTabBar::tab:selected {
        background-color: #ffffff;
        color: #0066cc;
        font-weight: bold;
    }

    QTabBar::tab:hover {
        background-color: #f0f0f0;
    }

    /* Menu bar */
    QMenuBar {
        background-color: #ffffff;
        color: #333333;
        border-bottom: 1px solid #e0e0e0;
    }

    QMenuBar::item:selected {
        background-color: #e6f2ff;
    }

    QMenu {
        background-color: #ffffff;
        color: #333333;
        border: 1px solid #d0d0d0;
    }

    QMenu::item:selected {
        background-color: #e6f2ff;
    }

    /* Buttons */
    QPushButton {
        background-color: #0066cc;
        color: #ffffff;
        border: none;
        border-radius: 4px;
        padding: 6px 16px;
        font-weight: bold;
    }

    QPushButton:hover {
        background-color: #0052a3;
    }

    QPushButton:pressed {
        background-color: #003d7a;
    }

    QPushButton:disabled {
        background-color: #cccccc;
        color: #666666;
    }

    /* Line edits and text inputs */
    QLineEdit {
        background-color: #ffffff;
        color: #333333;
        border: 1px solid #d0d0d0;
        border-radius: 4px;
        padding: 6px;
        selection-background-color: #0066cc;
    }

    QLineEdit:focus {
        border: 2px solid #0066cc;
        padding: 5px;
    }

    QTextEdit {
        background-color: #ffffff;
        color: #333333;
        border: 1px solid #d0d0d0;
        border-radius: 4px;
        padding: 6px;
        selection-background-color: #0066cc;
    }

    QTextEdit:focus {
        border: 2px solid #0066cc;
        padding: 5px;
    }

    /* Combobox */
    QComboBox {
        background-color: #ffffff;
        color: #333333;
        border: 1px solid #d0d0d0;
        border-radius: 4px;
        padding: 6px;
    }

    QComboBox:focus {
        border: 2px solid #0066cc;
        padding: 5px;
    }

    /* Checkboxes and radio buttons */
    QCheckBox {
        color: #333333;
    }

    QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border-radius: 3px;
    }

    QCheckBox::indicator:unchecked {
        background-color: #ffffff;
        border: 1px solid #d0d0d0;
    }

    QCheckBox::indicator:checked {
        background-color: #0066cc;
        border: 1px solid #0066cc;
    }

    QRadioButton {
        color: #333333;
    }

    QRadioButton::indicator {
        width: 16px;
        height: 16px;
    }

    QRadioButton::indicator:unchecked {
        background-color: #ffffff;
        border: 1px solid #d0d0d0;
        border-radius: 8px;
    }

    QRadioButton::indicator:checked {
        background-color: #0066cc;
        border: 1px solid #0066cc;
        border-radius: 8px;
    }

    /* Sliders */
    QSlider::groove:horizontal {
        background-color: #e0e0e0;
        height: 8px;
        border-radius: 4px;
    }

    QSlider::handle:horizontal {
        background-color: #0066cc;
        width: 16px;
        margin: -4px 0;
        border-radius: 8px;
    }

    QSlider::handle:horizontal:hover {
        background-color: #0052a3;
    }

    /* Progress bar */
    QProgressBar {
        background-color: #e0e0e0;
        color: #333333;
        border: 1px solid #d0d0d0;
        border-radius: 4px;
        text-align: center;
    }

    QProgressBar::chunk {
        background-color: #0066cc;
        border-radius: 3px;
    }

    /* Labels */
    QLabel {
        color: #333333;
    }

    /* Scrollbar */
    QScrollBar:vertical {
        background-color: #f5f5f5;
        width: 12px;
    }

    QScrollBar::handle:vertical {
        background-color: #cccccc;
        border-radius: 6px;
        min-height: 20px;
    }

    QScrollBar::handle:vertical:hover {
        background-color: #999999;
    }

    /* Splitter */
    QSplitter::handle {
        background-color: #e0e0e0;
    }

    QSplitter::handle:hover {
        background-color: #d0d0d0;
    }

    /* Status bar */
    QStatusBar {
        background-color: #ffffff;
        color: #333333;
        border-top: 1px solid #e0e0e0;
    }
    """


def get_fonts():
    """Return font configuration."""
    from PySide6.QtGui import QFont

    return {
        'default': QFont('Segoe UI', 10),
        'title': QFont('Segoe UI', 14, QFont.Weight.Bold),
        'subtitle': QFont('Segoe UI', 12, QFont.Weight.Bold),
        'mono': QFont('Courier New', 9),
    }
