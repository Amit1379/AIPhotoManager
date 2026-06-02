"""
gallery_grid.py — 4-column image grid widget with pagination and metadata.

Displays photos/videos in a scrollable grid with:
- Thumbnail images
- Metadata captions (date, rating, location, people, description)
- Multi-select checkboxes for bulk operations
- Pagination controls (prev/next)
- Double-click to open detail editor
"""

import os
from pathlib import Path
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QCheckBox, QScrollArea, QFrame
)
from PySide6.QtGui import QPixmap, QFont
from PySide6.QtCore import Qt, Signal
from PIL import Image
import json

from config import PAGE_SIZE


class ImageTile(QFrame):
    """Single image tile in the gallery grid."""

    clicked = Signal(int)  # media_id
    double_clicked = Signal(int)  # media_id
    favorite_toggled = Signal(int, bool)  # media_id, is_favorite
    checkbox_toggled = Signal(int, bool)  # media_id, is_checked

    def __init__(self, media, thumbnail_path, parent=None):
        super().__init__(parent)
        self.media = media
        self.thumbnail_path = thumbnail_path
        self.is_selected = False

        self.setFrameStyle(QFrame.Shape.StyledPanel | QFrame.Shadow.Raised)
        self.setStyleSheet(
            """
            QFrame {
                border: 1px solid #e0e0e0;
                border-radius: 4px;
                background-color: #ffffff;
            }
            QFrame:hover {
                border: 2px solid #0066cc;
                background-color: #f9f9f9;
            }
            """
        )

        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        # Checkbox + Image
        checkbox_layout = QHBoxLayout()
        self.checkbox = QCheckBox()
        self.checkbox.stateChanged.connect(self._on_checkbox_toggled)
        checkbox_layout.addWidget(self.checkbox)
        checkbox_layout.addStretch()
        layout.addLayout(checkbox_layout)

        # Thumbnail image
        self.image_label = QLabel()
        self._load_thumbnail()
        layout.addWidget(self.image_label, 1)

        # Metadata caption
        self.caption_label = QLabel()
        self.caption_label.setWordWrap(True)
        self.caption_label.setStyleSheet('color: #333333; font-size: 10px;')
        layout.addWidget(self.caption_label)

        # Favorite button
        self.favorite_button = QPushButton()
        self.favorite_button.setMaximumHeight(28)
        self.favorite_button.clicked.connect(self._on_favorite_clicked)
        layout.addWidget(self.favorite_button)

        layout.addStretch()
        self.setLayout(layout)

        self._update_caption()
        self._update_favorite_button()

        self.setMinimumHeight(250)

    def _load_thumbnail(self):
        """Load and display thumbnail image."""
        if os.path.exists(self.thumbnail_path):
            pixmap = QPixmap(self.thumbnail_path).scaled(
                200, 150, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
        else:
            # Fallback: use original file or placeholder
            if os.path.exists(self.media.filepath):
                try:
                    img = Image.open(self.media.filepath).convert('RGB')
                    img.thumbnail((200, 150), Image.Resampling.LANCZOS)
                    pixmap = QPixmap()
                    pixmap.loadFromData(self._pil_to_bytes(img))
                except Exception:
                    pixmap = QPixmap()
            else:
                pixmap = QPixmap()

        self.image_label.setPixmap(pixmap if not pixmap.isNull() else self._placeholder_pixmap())

    def _pil_to_bytes(self, pil_img):
        """Convert PIL image to bytes."""
        import io
        buffer = io.BytesIO()
        pil_img.save(buffer, format='JPEG', quality=90)
        return buffer.getvalue()

    def _placeholder_pixmap(self):
        """Create a placeholder pixmap."""
        pixmap = QPixmap(200, 150)
        pixmap.fill(Qt.GlobalColor.lightGray)
        return pixmap

    def _update_caption(self):
        """Update metadata caption."""
        lines = []

        # Filename
        lines.append(f"<b>{self.media.filename}</b>")

        # Date, rating, location, size
        metadata = []
        if self.media.date_taken:
            date_str = self.media.date_taken.strftime("%b %Y")
            metadata.append(f"📅 {date_str}")

        if self.media.rating:
            metadata.append("⭐" * int(self.media.rating))

        if self.media.location_str and self.media.location_str != "Unknown_Location":
            metadata.append(f"📍 {self.media.location_str}")

        if self.media.filesize_bytes:
            size_str = self._format_size(self.media.filesize_bytes)
            metadata.append(f"💾 {size_str}")

        if metadata:
            lines.append(" · ".join(metadata))

        # People
        if self.media.faces:
            people = ", ".join(f.person_label for f in self.media.faces)
            lines.append(f"👤 {people}")

        # Description (truncated)
        if self.media.description:
            desc = self.media.description[:80]
            if len(self.media.description) > 80:
                desc += "…"
            lines.append(f"📝 {desc}")

        self.caption_label.setText("<br>".join(lines))

    def _update_favorite_button(self):
        """Update favorite button label and state."""
        is_fav = bool(self.media.is_favorite)
        label = "⭐ Favorited" if is_fav else "☆ Favorite"
        self.favorite_button.setText(label)
        self.favorite_button.setStyleSheet(
            """
            QPushButton {
                background-color: #ffcc00 if is_fav else #dddddd;
                color: #333333;
                border: none;
                border-radius: 3px;
                padding: 4px;
                font-size: 10px;
            }
            """
        )

    @staticmethod
    def _format_size(bytes_val):
        """Format file size in human-readable format."""
        for unit in ['B', 'KB', 'MB', 'GB']:
            if bytes_val < 1024:
                return f"{bytes_val:.1f}{unit}"
            bytes_val /= 1024
        return f"{bytes_val:.1f}TB"

    def _on_checkbox_toggled(self, state):
        """Handle checkbox toggle."""
        self.is_selected = bool(state)
        self.checkbox_toggled.emit(self.media.id, self.is_selected)

    def _on_favorite_clicked(self):
        """Handle favorite button click."""
        self.media.is_favorite = 0 if self.media.is_favorite else 1
        self._update_favorite_button()
        self.favorite_toggled.emit(self.media.id, bool(self.media.is_favorite))

    def mouseDoubleClickEvent(self, event):
        """Handle double-click."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.media.id)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)


class GalleryGrid(QWidget):
    """4-column image gallery widget with pagination."""

    detail_requested = Signal(int)  # media_id
    favorite_changed = Signal(int, bool)  # media_id, is_favorite
    selection_changed = Signal(list)  # list of selected media_ids

    def __init__(self, parent=None):
        super().__init__(parent)
        self.media_list = []
        self.tiles = {}
        self.current_page = 0
        self.total_pages = 1
        self.thumbnail_dir = Path.home() / '.cache' / 'AiPhotoManager' / 'thumbs'
        self.thumbnail_dir.mkdir(parents=True, exist_ok=True)

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        # Header: title and pagination
        header_layout = QHBoxLayout()
        self.title_label = QLabel()
        self.title_label.setFont(QFont('Segoe UI', 12, QFont.Weight.Bold))
        header_layout.addWidget(self.title_label)
        header_layout.addStretch()

        self.prev_button = QPushButton("◀")
        self.prev_button.setMaximumWidth(40)
        self.prev_button.clicked.connect(self._on_prev_page)
        header_layout.addWidget(self.prev_button)

        self.page_label = QLabel()
        self.page_label.setMinimumWidth(60)
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(self.page_label)

        self.next_button = QPushButton("▶")
        self.next_button.setMaximumWidth(40)
        self.next_button.clicked.connect(self._on_next_page)
        header_layout.addWidget(self.next_button)

        layout.addLayout(header_layout)

        # Scrollable grid area
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setStyleSheet('QScrollArea { border: 1px solid #e0e0e0; }')

        self.grid_widget = QWidget()
        self.grid_layout = QGridLayout()
        self.grid_layout.setSpacing(10)
        self.grid_widget.setLayout(self.grid_layout)

        scroll_area.setWidget(self.grid_widget)
        layout.addWidget(scroll_area, 1)

        self.setLayout(layout)

    def set_media(self, media_list):
        """Set the media list to display."""
        self.media_list = media_list
        self.total_pages = max(1, (len(media_list) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.current_page = 0
        self._refresh_page()

    def _refresh_page(self):
        """Refresh the current page display."""
        # Clear grid
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self.tiles.clear()

        # Calculate offset
        offset = self.current_page * PAGE_SIZE
        page_media = self.media_list[offset:offset + PAGE_SIZE]

        if not page_media:
            empty_label = QLabel("No media found")
            empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_label.setStyleSheet('color: #999999;')
            self.grid_layout.addWidget(empty_label, 0, 0, 1, 4)
        else:
            for idx, media in enumerate(page_media):
                row = idx // 4
                col = idx % 4

                # Get or create thumbnail
                thumb_path = self.thumbnail_dir / f"thumb_{media.id}.jpg"

                tile = ImageTile(media, str(thumb_path))
                tile.double_clicked.connect(self._on_tile_double_clicked)
                tile.favorite_toggled.connect(self._on_tile_favorite_toggled)
                tile.checkbox_toggled.connect(self._on_tile_checkbox_toggled)

                self.tiles[media.id] = tile
                self.grid_layout.addWidget(tile, row, col)

        # Update controls
        self._update_controls()

    def _update_controls(self):
        """Update pagination controls."""
        total_items = len(self.media_list)
        self.title_label.setText(f"{total_items} items")

        self.page_label.setText(f"{self.current_page + 1} / {self.total_pages}")

        self.prev_button.setEnabled(self.current_page > 0)
        self.next_button.setEnabled(self.current_page < self.total_pages - 1)

    def _on_prev_page(self):
        """Go to previous page."""
        if self.current_page > 0:
            self.current_page -= 1
            self._refresh_page()

    def _on_next_page(self):
        """Go to next page."""
        if self.current_page < self.total_pages - 1:
            self.current_page += 1
            self._refresh_page()

    def _on_tile_double_clicked(self, media_id):
        """Handle tile double-click."""
        self.detail_requested.emit(media_id)

    def _on_tile_favorite_toggled(self, media_id, is_favorite):
        """Handle favorite toggle."""
        self.favorite_changed.emit(media_id, is_favorite)

    def _on_tile_checkbox_toggled(self, media_id, is_checked):
        """Handle checkbox toggle."""
        selected = [mid for mid, tile in self.tiles.items() if tile.is_selected]
        self.selection_changed.emit(selected)

    def get_selected_ids(self):
        """Get list of selected media IDs."""
        return [mid for mid, tile in self.tiles.items() if tile.is_selected]
