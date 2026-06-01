# Changelog

All notable changes to AI Photo Manager are documented here.  
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [1.1.0] — 2026-06-01

### Added
- **Passphrase app-lock** (`security.py`, `auth_gate.py`): PBKDF2-HMAC-SHA256
  hashing, constant-time verify, escalating brute-force lockout, first-run
  setup screen, idle auto-lock (15 min), and sidebar lock / change-passphrase
  controls.
- **Favorites / star system**: per-photo favorite toggle, a "Favorites only"
  filter, and 0–5 star ratings (editable in the detail editor, shown in the
  gallery and used to scope privacy exports).
- **Timeline view**: a new tab with an activity bar chart and per-year/month
  breakdown with inline previews.
- **Privacy export** (`extractors.strip_metadata_copy`,
  `scanner.export_privacy_copies`): export copies with all EXIF/GPS metadata
  removed before sharing — originals untouched. Verified to reduce EXIF tag
  count to zero.
- `SECURITY.md` documenting the full security model.

### Changed
- Server now binds to `localhost` only (no LAN exposure); fixed CORS/XSRF
  config conflict; disabled the file watcher for faster startup.

### Performance
- Added indexes on `media.media_type`, `media.date_taken`,
  `media.location_str`, `media.is_favorite`, `face_links.person_label`, and
  `face_links.media_id`, with `ANALYZE` on startup. Sidebar counts and gallery
  filters now use covering-index searches instead of full table scans.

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
