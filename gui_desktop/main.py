"""
main.py — Entry point for the desktop GUI application.

Initializes the Qt application, handles authentication, and launches the main window.
"""

import sys
import os

# Add parent directory to path so we can import backend modules
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QDialog
from PySide6.QtCore import Qt

import security
from gui_desktop.auth_dialog import AuthDialog
from gui_desktop.main_window import MainWindow
from gui_desktop.theme import load_stylesheet
from gui_desktop.utils.config_io import load_config
from gui_desktop.utils.db_session import init_engine


def main():
    """Main entry point."""
    app = QApplication(sys.argv)

    # Set style and stylesheet
    app.setStyle('Fusion')
    app.setStyleSheet(load_stylesheet())

    # Initialize database engine
    init_engine()

    # Check passphrase lock
    if security.is_configured():
        # Login dialog required
        auth_dialog = AuthDialog(mode='login')
        if auth_dialog.exec() != QDialog.Accepted:
            sys.exit(0)  # User cancelled login
    else:
        # First run — offer passphrase setup (optional)
        auth_dialog = AuthDialog(mode='setup')
        auth_dialog.exec()

    # Load configuration
    config = load_config()

    # Create and show main window
    window = MainWindow(config)
    window.show()

    sys.exit(app.exec())


if __name__ == '__main__':
    main()
