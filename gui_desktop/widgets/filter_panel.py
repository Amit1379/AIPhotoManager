"""
filter_panel.py — Filter panel widget with search, facets, and threshold slider.

Provides:
- Semantic search text input
- Filename/description text filter
- Facet filters: person, location, year, month
- Semantic threshold slider
- Favorites-only toggle
- Clear filters button
"""

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QComboBox,
    QCheckBox, QSlider, QPushButton, QGroupBox
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont

from config import SEMANTIC_THRESHOLD


class FilterPanel(QWidget):
    """Left sidebar filter panel."""

    filters_changed = Signal(dict)  # Emits filter dict

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMaximumWidth(300)
        self.setMinimumWidth(250)

        layout = QVBoxLayout()
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # Title
        title = QLabel("Filters")
        title_font = QFont('Segoe UI', 11, QFont.Weight.Bold)
        title.setFont(title_font)
        layout.addWidget(title)

        # ── Search filters ────────────────────────────────────────
        search_group = QGroupBox("Search")
        search_layout = QVBoxLayout()

        search_layout.addWidget(QLabel("Semantic Search:"))
        self.semantic_input = QLineEdit()
        self.semantic_input.setPlaceholderText('e.g. "sunset beach"')
        self.semantic_input.textChanged.connect(self._on_filters_changed)
        search_layout.addWidget(self.semantic_input)

        search_layout.addWidget(QLabel("Filename / Description:"))
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText('partial match…')
        self.text_input.textChanged.connect(self._on_filters_changed)
        search_layout.addWidget(self.text_input)

        search_group.setLayout(search_layout)
        layout.addWidget(search_group)

        # ── Threshold slider ──────────────────────────────────────
        threshold_group = QGroupBox("Semantic Similarity")
        threshold_layout = QVBoxLayout()

        threshold_layout.addWidget(QLabel("Threshold:"))
        threshold_layout.addWidget(QLabel("(0.10 = broad, 0.50 = strict)"))

        slider_layout = QHBoxLayout()
        self.threshold_slider = QSlider(Qt.Orientation.Horizontal)
        self.threshold_slider.setMinimum(10)
        self.threshold_slider.setMaximum(50)
        self.threshold_slider.setValue(int(SEMANTIC_THRESHOLD * 100))
        self.threshold_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.threshold_slider.setTickInterval(5)
        self.threshold_slider.sliderMoved.connect(self._on_filters_changed)
        slider_layout.addWidget(self.threshold_slider)

        self.threshold_label = QLabel(f"{SEMANTIC_THRESHOLD:.2f}")
        self.threshold_label.setMinimumWidth(40)
        slider_layout.addWidget(self.threshold_label)

        threshold_layout.addLayout(slider_layout)
        threshold_group.setLayout(threshold_layout)
        layout.addWidget(threshold_group)

        # ── Facet filters ────────────────────────────────────────
        facet_group = QGroupBox("Facets")
        facet_layout = QVBoxLayout()

        facet_layout.addWidget(QLabel("Person:"))
        self.person_combo = QComboBox()
        self.person_combo.addItem("All")
        self.person_combo.currentTextChanged.connect(self._on_filters_changed)
        facet_layout.addWidget(self.person_combo)

        facet_layout.addWidget(QLabel("Location:"))
        self.location_combo = QComboBox()
        self.location_combo.addItem("All")
        self.location_combo.currentTextChanged.connect(self._on_filters_changed)
        facet_layout.addWidget(self.location_combo)

        facet_layout.addWidget(QLabel("Year:"))
        self.year_combo = QComboBox()
        self.year_combo.addItem("All")
        self.year_combo.currentTextChanged.connect(self._on_filters_changed)
        facet_layout.addWidget(self.year_combo)

        facet_layout.addWidget(QLabel("Month:"))
        self.month_combo = QComboBox()
        self.month_combo.addItems(["All", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                   "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
        self.month_combo.currentTextChanged.connect(self._on_filters_changed)
        facet_layout.addWidget(self.month_combo)

        facet_group.setLayout(facet_layout)
        layout.addWidget(facet_group)

        # ── Favorites toggle ─────────────────────────────────────
        self.favorites_only = QCheckBox("⭐ Favorites only")
        self.favorites_only.stateChanged.connect(self._on_filters_changed)
        layout.addWidget(self.favorites_only)

        # ── Clear button ──────────────────────────────────────────
        self.clear_button = QPushButton("Clear Filters")
        self.clear_button.clicked.connect(self._on_clear_filters)
        layout.addWidget(self.clear_button)

        layout.addStretch()
        self.setLayout(layout)

    def set_facet_options(self, people, locations, years):
        """Update facet combo boxes with available options."""
        # People
        current_person = self.person_combo.currentText()
        self.person_combo.clear()
        self.person_combo.addItem("All")
        self.person_combo.addItems(sorted(people))
        if current_person != "All" and current_person in people:
            self.person_combo.setCurrentText(current_person)

        # Locations
        current_location = self.location_combo.currentText()
        self.location_combo.clear()
        self.location_combo.addItem("All")
        self.location_combo.addItems(sorted(locations))
        if current_location != "All" and current_location in locations:
            self.location_combo.setCurrentText(current_location)

        # Years
        current_year = self.year_combo.currentText()
        self.year_combo.clear()
        self.year_combo.addItem("All")
        self.year_combo.addItems(sorted(str(y) for y in years))
        if current_year != "All" and current_year in [str(y) for y in years]:
            self.year_combo.setCurrentText(current_year)

    def get_filters(self):
        """Return current filter state as dict."""
        return {
            'semantic_search': self.semantic_input.text().strip(),
            'text_filter': self.text_input.text().strip(),
            'person': self.person_combo.currentText(),
            'location': self.location_combo.currentText(),
            'year': self.year_combo.currentText(),
            'month': self.month_combo.currentText(),
            'favorites_only': self.favorites_only.isChecked(),
            'threshold': self.threshold_slider.value() / 100.0,
        }

    def _on_filters_changed(self):
        """Emit filters_changed signal."""
        self.filters_changed.emit(self.get_filters())

    def _on_threshold_slider_changed(self, value):
        """Update threshold label when slider moves."""
        threshold = value / 100.0
        self.threshold_label.setText(f"{threshold:.2f}")

    def _on_clear_filters(self):
        """Reset all filters to default."""
        self.semantic_input.clear()
        self.text_input.clear()
        self.person_combo.setCurrentIndex(0)
        self.location_combo.setCurrentIndex(0)
        self.year_combo.setCurrentIndex(0)
        self.month_combo.setCurrentIndex(0)
        self.favorites_only.setChecked(False)
        self.threshold_slider.setValue(int(SEMANTIC_THRESHOLD * 100))
        self._on_filters_changed()

    # Connect slider value changed to update label
    def showEvent(self, event):
        """Called when widget is shown."""
        super().showEvent(event)
        self.threshold_slider.valueChanged.connect(self._on_threshold_slider_changed)
