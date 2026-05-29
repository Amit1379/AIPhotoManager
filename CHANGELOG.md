# Changelog

All notable changes to AI Photo Manager are documented here.  
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [1.0.0] — 2026-05-29

### Added
- Full Streamlit UI with 7 tabs: Photos, Videos, Import & Sort, Analytics, Map, Albums, Maintenance
- CLIP semantic search (openai/clip-vit-base-patch32) — search by natural language description
- FaceNet face detection and clustering (facenet-pytorch, MTCNN + InceptionResnetV1)
- pHash-based duplicate detection with side-by-side review UI
- GPS map tab (pydeck + st.map) with reverse geocoding
- Smart album generation: Events, People, Custom
- Background CLIP embedding backfill thread
- Watchdog folder watcher with debounce (auto-import new files)
- XMP sidecar writer for Adobe-compatible metadata
- Library health checker: missing files, orphaned records, broken thumbnails
- Bulk tag editor for batch-applying tags to selected photos
- SQLite database with WAL mode, schema migration, and audit log
- Windows installer via PyInstaller + Inno Setup 6
- macOS .app bundle installer
- Linux .desktop installer
- GitHub Actions CI/CD — auto-builds installer on version tag push
- MIT open-source license

### Technical
- Replaced DeepFace/TensorFlow with facenet-pytorch (Python 3.14 compatible)
- Exact pinned requirements with PyTorch CPU wheel index
- Centralised config.py and rotating file logger (app_logger.py)
