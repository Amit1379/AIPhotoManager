"""
detail_editor.py — Modal dialog for editing single media file metadata.

Allows editing:
- People (comma-separated tags)
- Location
- Date taken
- Description
- Rating (0-5 stars)
- Favorite toggle
"""

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QTextEdit,
    QSpinBox, QCheckBox, QPushButton, QDateTimeEdit, QWidget
)
from PySide6.QtCore import Qt, QDateTime
from PySide6.QtGui import QFont
from datetime import datetime


class DetailEditor(QDialog):
    """Modal dialog for editing media file metadata."""

    def __init__(self, media, parent=None):
        super().__init__(parent, Qt.WindowType.Dialog)
        self.media = media
        self.setWindowTitle(f"Edit — {media.filename}")
        self.setModal(True)
        self.setMinimumWidth(500)

        layout = QVBoxLayout()

        # File info
        info_label = QLabel(f"<b>{media.filename}</b><br><small>{media.filepath}</small>")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        layout.addSpacing(10)

        # People
        layout.addWidget(QLabel("People:"))
        self.people_input = QLineEdit()
        self.people_input.setPlaceholderText("e.g. John, Jane, Bob")
        people_str = ", ".join(f.person_label for f in media.faces) if media.faces else ""
        self.people_input.setText(people_str)
        layout.addWidget(self.people_input)

        # Location
        layout.addWidget(QLabel("Location:"))
        self.location_input = QLineEdit()
        self.location_input.setText(media.location_str or "")
        layout.addWidget(self.location_input)

        # Date
        layout.addWidget(QLabel("Date Taken:"))
        self.date_input = QDateTimeEdit()
        self.date_input.setCalendarPopup(True)
        if media.date_taken:
            self.date_input.setDateTime(QDateTime(media.date_taken))
        else:
            self.date_input.setDateTime(QDateTime.currentDateTime())
        layout.addWidget(self.date_input)

        # Description
        layout.addWidget(QLabel("Description:"))
        self.description_input = QTextEdit()
        self.description_input.setMaximumHeight(100)
        self.description_input.setText(media.description or "")
        layout.addWidget(self.description_input)

        # Rating (0-5)
        rating_layout = QHBoxLayout()
        rating_layout.addWidget(QLabel("Rating:"))
        self.rating_spin = QSpinBox()
        self.rating_spin.setMinimum(0)
        self.rating_spin.setMaximum(5)
        self.rating_spin.setValue(int(media.rating or 0))
        self.rating_spin.setSuffix(" ⭐")
        rating_layout.addWidget(self.rating_spin)
        rating_layout.addStretch()
        layout.addLayout(rating_layout)

        # Favorite checkbox
        self.favorite_check = QCheckBox("⭐ Mark as favorite")
        self.favorite_check.setChecked(bool(media.is_favorite))
        layout.addWidget(self.favorite_check)

        layout.addSpacing(10)

        # Buttons
        button_layout = QHBoxLayout()
        button_layout.addStretch()

        save_button = QPushButton("Save")
        save_button.clicked.connect(self.accept)
        button_layout.addWidget(save_button)

        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        button_layout.addWidget(cancel_button)

        layout.addLayout(button_layout)
        self.setLayout(layout)

    def get_updated_data(self):
        """Return dict of updated data."""
        return {
            'people': [p.strip() for p in self.people_input.text().split(',') if p.strip()],
            'location': self.location_input.text().strip() or None,
            'date_taken': self.date_input.dateTime().toPython(),
            'description': self.description_input.toPlainText().strip() or None,
            'rating': self.rating_spin.value(),
            'is_favorite': int(self.favorite_check.isChecked()),
        }
