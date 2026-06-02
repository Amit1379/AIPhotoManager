"""
auth_dialog.py — Passphrase authentication dialog for the desktop GUI.

Reuses security.py for password hashing and verification.
"""

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QMessageBox
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont

import security


class AuthDialog(QDialog):
    """Modal dialog for passphrase login or setup."""

    def __init__(self, parent=None, mode='login'):
        """
        Args:
            parent: Parent widget
            mode: 'login' or 'setup'
        """
        super().__init__(parent, Qt.WindowType.Dialog)
        self.mode = mode
        self.setWindowTitle('AI Photo Manager — Authentication')
        self.setModal(True)
        self.setMinimumWidth(400)

        self._init_ui()

    def _init_ui(self):
        """Build the UI."""
        layout = QVBoxLayout()

        if self.mode == 'login':
            self._build_login_ui(layout)
        else:  # setup
            self._build_setup_ui(layout)

        self.setLayout(layout)

    def _build_login_ui(self, layout):
        """Build login mode UI."""
        title = QLabel('Enter your passphrase')
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)

        # Hint display
        hint = security.get_hint()
        if hint:
            hint_label = QLabel(f'Hint: {hint}')
            hint_label.setStyleSheet('color: #666666; font-style: italic;')
            layout.addWidget(hint_label)
            layout.addSpacing(10)

        # Passphrase input
        layout.addWidget(QLabel('Passphrase:'))
        self.passphrase_input = QLineEdit()
        self.passphrase_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.passphrase_input.returnPressed.connect(self.accept)
        layout.addWidget(self.passphrase_input)

        layout.addSpacing(10)

        # Buttons
        button_layout = QHBoxLayout()
        unlock_btn = QPushButton('Unlock')
        unlock_btn.clicked.connect(self._on_unlock)
        button_layout.addWidget(unlock_btn)

        forgot_btn = QPushButton('Forgot Passphrase')
        forgot_btn.clicked.connect(self._on_forgot)
        button_layout.addWidget(forgot_btn)

        layout.addLayout(button_layout)

    def _build_setup_ui(self, layout):
        """Build setup mode UI (optional passphrase creation)."""
        title = QLabel('Set up your passphrase (optional)')
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        title.setFont(title_font)
        layout.addWidget(title)

        info = QLabel(
            'Create a passphrase to protect your photo library. '
            'You can skip this step if you prefer not to use a lock.'
        )
        info.setWordWrap(True)
        info.setStyleSheet('color: #666666;')
        layout.addWidget(info)

        layout.addSpacing(10)

        # Passphrase input
        layout.addWidget(QLabel('Passphrase:'))
        self.passphrase_input = QLineEdit()
        self.passphrase_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.passphrase_input)

        # Confirm input
        layout.addWidget(QLabel('Confirm:'))
        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_input.returnPressed.connect(self._on_set_passphrase)
        layout.addWidget(self.confirm_input)

        # Hint input
        layout.addWidget(QLabel('Hint (optional):'))
        self.hint_input = QLineEdit()
        self.hint_input.setPlaceholderText('e.g., Birthday year')
        layout.addWidget(self.hint_input)

        layout.addSpacing(10)

        # Buttons
        button_layout = QHBoxLayout()
        set_btn = QPushButton('Set Passphrase')
        set_btn.clicked.connect(self._on_set_passphrase)
        button_layout.addWidget(set_btn)

        skip_btn = QPushButton('Skip for now')
        skip_btn.clicked.connect(self.accept)
        button_layout.addWidget(skip_btn)

        layout.addLayout(button_layout)

    def _on_unlock(self):
        """Handle unlock button click."""
        passphrase = self.passphrase_input.text()

        if not passphrase:
            QMessageBox.warning(self, 'Error', 'Please enter your passphrase.')
            return

        success, msg = security.verify(passphrase)
        if success:
            self.accept()
        else:
            QMessageBox.warning(self, 'Authentication Failed', msg)
            self.passphrase_input.clear()
            remaining = security.remaining_lockout()
            if remaining > 0:
                QMessageBox.information(
                    self, 'Locked',
                    f'Too many failed attempts. Try again in {remaining} seconds.'
                )

    def _on_set_passphrase(self):
        """Handle set passphrase button click."""
        passphrase = self.passphrase_input.text()
        confirm = self.confirm_input.text()
        hint = self.hint_input.text()

        if not passphrase:
            # Allow skipping if both are empty
            self.accept()
            return

        if passphrase != confirm:
            QMessageBox.warning(self, 'Error', 'Passphrases do not match.')
            return

        success, msg = security.set_passphrase(passphrase, hint)
        if success:
            QMessageBox.information(
                self, 'Success', 'Passphrase set successfully. Your library is now locked.'
            )
            self.accept()
        else:
            QMessageBox.warning(self, 'Error', msg)

    def _on_forgot(self):
        """Handle forgot passphrase button click."""
        reply = QMessageBox.warning(
            self,
            'Reset Passphrase',
            'Forgot your passphrase? You can reset it, but this will clear your security settings.\n\n'
            'Do you want to proceed?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )

        if reply == QMessageBox.StandardButton.Yes:
            security.reset()
            QMessageBox.information(
                self, 'Reset Complete', 'Your passphrase has been reset. You can now set a new one.'
            )
            # Restart the setup dialog
            self.mode = 'setup'
            # Clear layout and rebuild
            for i in reversed(range(self.layout().count())):
                self.layout().itemAt(i).widget().setParent(None)
            self._init_ui()
