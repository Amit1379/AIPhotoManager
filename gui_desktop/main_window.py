"""
main_window.py — Main application window with 8 tabs.

Phase 1: Placeholder tabs. Later phases will implement each tab.
"""

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QTabWidget, QLabel, QStatusBar
)
from PySide6.QtCore import Qt

from gui_desktop.utils.config_io import save_window_geometry, restore_window_geometry


class MainWindow(QMainWindow):
    """Main application window."""

    def __init__(self, config):
        super().__init__()
        self.config = config
        self.setWindowTitle('AI Photo Manager — Desktop')
        self.setMinimumSize(1200, 800)

        self._init_ui()
        self._create_menus()
        self._create_status_bar()

        # Restore window geometry
        restore_window_geometry(self, config)

    def _init_ui(self):
        """Build the main UI."""
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)

        # Tab widget with 8 tabs
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            """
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
            """
        )

        # Create 8 placeholder tabs
        tab_names = [
            '📸 Photos',
            '🎥 Videos',
            '🔄 Import & Sort',
            '🕒 Timeline',
            '📊 Analytics',
            '🗺️ Map',
            '📚 Albums',
            '🔧 Maintenance',
        ]

        self.tab_widgets = {}
        for name in tab_names:
            placeholder = QWidget()
            placeholder_layout = QVBoxLayout()
            placeholder_label = QLabel(f'{name} tab (coming soon)')
            placeholder_label.setStyleSheet('color: #999999; padding: 20px;')
            placeholder_layout.addWidget(placeholder_label)
            placeholder.setLayout(placeholder_layout)
            self.tabs.addTab(placeholder, name)
            self.tab_widgets[name] = placeholder

        layout.addWidget(self.tabs)
        central_widget.setLayout(layout)

    def _create_menus(self):
        """Create menu bar."""
        menubar = self.menuBar()

        # File menu
        file_menu = menubar.addMenu('File')
        file_menu.addAction('Import Folder').triggered.connect(self._on_import)
        file_menu.addAction('Export Selected').triggered.connect(self._on_export)
        file_menu.addSeparator()
        file_menu.addAction('Exit').triggered.connect(self.close)

        # View menu
        view_menu = menubar.addMenu('View')
        view_menu.addAction('Preferences').triggered.connect(self._on_preferences)

        # Help menu
        help_menu = menubar.addMenu('Help')
        help_menu.addAction('About').triggered.connect(self._on_about)

    def _create_status_bar(self):
        """Create status bar."""
        self.status_label = QLabel('Ready')
        self.statusBar().addWidget(self.status_label)

    def set_status(self, text):
        """Update status bar text."""
        self.status_label.setText(text)

    def closeEvent(self, event):
        """Save window geometry when closing."""
        save_window_geometry(self)
        event.accept()

    def _on_import(self):
        """Handle import menu action."""
        self.set_status('Import feature coming soon...')

    def _on_export(self):
        """Handle export menu action."""
        self.set_status('Export feature coming soon...')

    def _on_preferences(self):
        """Handle preferences menu action."""
        self.set_status('Preferences coming soon...')

    def _on_about(self):
        """Handle about menu action."""
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            self,
            'About AI Photo Manager',
            'AI Photo Manager v2.0.0 (Desktop)\n\n'
            'A local, AI-powered photo library manager.\n\n'
            '© 2026 Amit Singh'
        )
