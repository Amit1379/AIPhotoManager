# AI Photo Manager — Desktop GUI (PySide6)

A native desktop application for AI Photo Manager, built with **PySide6** (Qt 6).

## Overview

This desktop version provides the same functionality as the Streamlit web version, but with:
- **Instant startup** — no browser dependency
- **Native OS integration** — file dialogs, window management, keyboard shortcuts
- **Better threading** — long operations don't block the UI
- **Persistent state** — preferences saved to JSON

## Structure

```
gui_desktop/
├── main.py                 # Entry point
├── main_window.py          # Main QMainWindow with 8 tabs
├── auth_dialog.py          # Passphrase authentication
├── theme.py                # Stylesheet and fonts
│
├── windows/                # Tab implementations (coming soon)
│   ├── photos_window.py
│   ├── videos_window.py
│   ├── import_sort_window.py
│   ├── timeline_window.py
│   ├── analytics_window.py
│   ├── map_window.py
│   ├── albums_window.py
│   └── maintenance_window.py
│
├── widgets/                # Reusable UI components (coming soon)
│   ├── gallery_grid.py
│   ├── filter_panel.py
│   ├── detail_editor.py
│   ├── progress_dialog.py
│   ├── pagination_controls.py
│   └── thumbnail_cache.py
│
├── threading/              # Background worker threads (coming soon)
│   ├── scanner_thread.py
│   ├── semantic_thread.py
│   ├── watcher_thread.py
│   ├── signals.py
│   └── worker_base.py
│
├── utils/                  # Shared utilities
│   ├── config_io.py        # Save/load UI preferences
│   ├── db_session.py       # Thread-safe database sessions
│   ├── file_dialogs.py     # Native file pickers (coming soon)
│   └── thumbnails.py       # Thumbnail generation (coming soon)
│
├── build/                  # Build scripts (coming soon)
│   ├── build_desktop_windows.bat
│   └── setup_desktop.iss
│
└── requirements_desktop.txt # PySide6, matplotlib, etc.
```

## Running the Desktop GUI

### From source

```bash
# Install dependencies (first time only)
venv\Scripts\pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt -r gui_desktop/requirements_desktop.txt

# Run the app
venv\Scripts\python.exe gui_desktop/main.py
```

### Building the executable

(Coming in Phase 7)

```bash
cd build
python build_desktop_windows.py
```

## Implementation Phases

- **Phase 1 ✓ — Foundation**: Main window, auth dialog, config I/O, database sessions
- **Phase 2** — Reusable widgets: Gallery grid, filters, detail editor
- **Phase 3** — Photos & Videos tabs
- **Phase 4** — Threading infrastructure (QThread workers, signals/slots)
- **Phase 5** — Remaining 6 tabs (Import, Timeline, Analytics, Map, Albums, Maintenance)
- **Phase 6** — Polish & testing: Shortcuts, preferences, error handling
- **Phase 7** — Packaging: PyInstaller + Inno Setup

## Architecture Notes

- **Backend reuse**: All `scanner.py`, `extractors.py`, `semantic.py`, `database.py` logic is unchanged
- **Threading**: Qt's QThread + Signals/Slots for long-running operations
- **Database**: Each thread gets its own SQLAlchemy session (thread-local storage)
- **Configuration**: Persistent JSON in `%APPDATA%\AiPhotoManager\prefs.json` (Windows) or `~/.config/AiPhotoManager/prefs.json` (macOS/Linux)
- **Charts**: Matplotlib (Qt5Agg backend) for better desktop performance than Altair

## Feature Parity with Streamlit

All 8 tabs and features are planned:
- ✓ Passphrase lock
- ✓ 4-column gallery with metadata + thumbnails
- ✓ Semantic search + facet filters
- ✓ Pagination (20 items/page)
- ✓ Bulk tagging
- ✓ Detail editor (metadata, rating, favorite)
- ✓ Import & sort (scan, dedup, semantic, sort rules)
- ✓ Timeline (bar chart, month preview)
- ✓ Analytics (KPIs, charts, CSV export)
- ✓ Map (scatter plot, location table)
- ✓ Albums (smart generation, album browser)
- ✓ Maintenance (privacy export, duplicate review, health check, backfill, watcher)
- ✓ Folder watcher (auto-import)
- ✓ Favorites / star system (0–5 ratings)
