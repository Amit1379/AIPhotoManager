"""
progress_dialog.py — Modal progress dialog with status text.

Shows a progress bar and status message for long-running operations
like scanning, CLIP backfill, etc.
"""

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton
)
from PySide6.QtCore import Qt, Signal


class ProgressDialog(QDialog):
    """Modal progress dialog."""

    cancel_requested = Signal()

    def __init__(self, parent=None, title="Operation in Progress"):
        super().__init__(parent, Qt.WindowType.Dialog)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowCloseButtonHint)

        layout = QVBoxLayout()

        # Title
        title_label = QLabel(title)
        layout.addWidget(title_label)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setMinimum(0)
        self.progress_bar.setMaximum(100)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

        # Status text
        self.status_label = QLabel("Starting…")
        self.status_label.setStyleSheet('color: #666666;')
        layout.addWidget(self.status_label)

        # Buttons
        button_layout = QHBoxLayout()
        button_layout.addStretch()

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self._on_cancel)
        button_layout.addWidget(self.cancel_button)

        layout.addLayout(button_layout)
        self.setLayout(layout)

    def update_progress(self, ratio, status_text):
        """
        Update progress bar and status text.

        Args:
            ratio: Float 0.0-1.0
            status_text: Status message string
        """
        self.progress_bar.setValue(int(ratio * 100))
        self.status_label.setText(status_text)

    def set_complete(self):
        """Mark operation as complete."""
        self.progress_bar.setValue(100)
        self.status_label.setText("Complete!")
        self.cancel_button.setText("Close")
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(self.accept)

    def set_error(self, error_text):
        """Mark operation as failed with error message."""
        self.progress_bar.setValue(0)
        self.status_label.setText(f"Error: {error_text}")
        self.status_label.setStyleSheet('color: #cc0000;')
        self.cancel_button.setText("Close")
        self.cancel_button.clicked.disconnect()
        self.cancel_button.clicked.connect(self.accept)

    def _on_cancel(self):
        """Handle cancel button click."""
        self.cancel_requested.emit()
