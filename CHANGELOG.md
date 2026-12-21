# Changelog

All notable changes to AI Photo Manager are documented here.  
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [1.5.1] — 2026-12-21

Fixes found by checking every feature end to end on a copy of a real library.

### Fixed
- **Reset no longer loses previews.** Previews are kept with the "before reset"
  backup and come back when it is restored — for photos whose original is offline
  the preview is the only copy.
- **Restore picks the right backup.** After a reset, restore or new backup the
  picker starts at the newest backup instead of keeping an older selection.
- **Sidebar counts update** right after a reset or restore.
- **Undo keeps your filters and search.** Undo runs before the page is drawn, so
  the Library no longer jumps back to "all items"; stale duplicate results are cleared.
- **People → Review stays open** after naming, joining or dismissing a face.
- **Smart-search indexing survives library changes** (undo, restore, removal)
  during a run, and runs again when asked while busy.
- **Auto-created albums** group photos with folder-name dates by month ("Apr 2014")
  instead of inventing an exact day.
- **Rebuild previews** skips items whose original is missing (their previews are
  kept) and says how many.
- Wording: the old-faces banner counts photos, not "face records".

---

## [1.5.0] — 2026-12-21

Fixes from a root-cause review of the whole app: every change can be undone,
faces can be reviewed and corrected, dates say how sure they are, and search
adapts to each library.

### Added
- **Undo** (`undo.py`): every edit, tag, rating, album change, date shift,
  rename (files are moved back), removal, Recycle Bin move, people rename/
  merge, album delete, reconnect, relocate, purge and face change records a
  snapshot first. *Undo* in the sidebar (or Ctrl+Z) reverses the latest one,
  then the one before. Removed items come back with their previews.
- **Face review** (People → Review, `faces.py`): face crops; check a person's
  faces (✓ / ✗); name groups of the same face; *Same person?* suggestions for
  groups that look alike; an *Unrecognised faces* queue with name suggestions;
  *Not a face*. A face moved away from someone is never suggested for them
  again, and confirmed faces count more when recognising new photos.
- **Find faces** in photos that were never checked, in the background — from
  the original, or from the preview when the original is missing (larger faces
  only; rechecked from the original once it is back).
- **Rebuild faces** from older versions, which stored names but no face
  position or embedding. Names are kept: single-face photos anchor each
  person, multi-face photos get the closest match, and a name no face matches
  stays on the photo.
- **Date sources**: each date records where it came from (camera, video, file
  name, folder name, you). Folder-name dates from older imports (midnight on
  the 1st) are shown as approximate, e.g. "Jul 2010 (approx.)".
- **Refresh details from files** (Tools → Maintenance): re-read date, camera,
  lens, GPS/place and size; a better date replaces a worse one, yours are kept.
- **Continuous scrolling** in the Library (loads more as you scroll),
  **Select all N results** for bulk actions, keyboard: ← / → in the viewer,
  Ctrl+Z, / to search.
- Videos are indexed for smart search (from their preview frame).

### Changed
- **Search relevance** adapts to each library: each photo's score is compared
  with a generic "a photo" score and with the rest of the library (median/MAD),
  instead of one fixed cut-off that returned 842 results for "wedding" and 489
  for nonsense on a 4,000-photo library. Weaker matches are one click away. The
  "Match strictness" setting is gone.
- Face detection keeps only confident (≥ 0.92), not-tiny faces and stores
  each face's position. Videos count each face once instead of once per frame.
- Security wording now says plainly that the lock protects the app, not the
  files, index or backups on disk.
- `scanner.py` split: library operations moved to `library_ops.py` (re-exported
  by `scanner`). `app.py` split into `ui_common.py`, `ui_people.py`,
  `ui_tools.py`.

### Fixed
- Saving a photo in the viewer deleted every detected face whose name was not
  in the People field (including unrecognised faces and their embeddings).
  Removing a name now returns that face to *Unrecognised*.
- Removing items also deleted their previews — the only copy of photos whose
  originals are missing. Undo now keeps them.
- Keyboard shortcuts stopped working after the first page update (the page's
  component frame is replaced on every rerun); they are now installed in the
  page itself.

---

## [1.4.0] — 2026-12-21

Storage you can trust: the library no longer breaks when folders move, and
the catalog is backed up automatically.

### Added
- **Library folders.** Every photo is stored relative to a top-level library
  folder (the import folder, or the destination when organising). If a folder
  is moved or a drive changes letter, *Tools → Library health → Library
  folders → Change location* reconnects everything inside it in one step. It
  checks first how many files are at the new place, and refuses if more files
  are still at the old place than at the new one.
- Nested imports merge into one library folder; existing libraries are
  migrated automatically on first start (grouped by their common parent).
- **Automatic catalog backups** (`catalog_backup.py`): daily, before every
  bulk or destructive action (remove, Recycle Bin, rename, date shift,
  relocate, reconnect, purge, reset, album delete, people merge, cleanup) and
  before a schema upgrade. The newest 20 are kept in `<data dir>/backups`.
  Settings → Catalog backups: back up now, download the latest, restore (the
  current state is backed up first, so a restore can be undone). Backups leave
  out smart-search vectors, which are rebuilt after a restore (≈2.5 MB instead
  of ≈50 MB for a 5,000-photo library).

### Fixed
- SQLite connections used for backups are closed explicitly (`with
  sqlite3.connect()` does not close them, which locked files on Windows).

---

## [1.3.0] — 2026-12-21

### Changed — redesigned interface
- Sidebar navigation (Library, People, Albums, Places, Import, Insights, Tools,
  Settings) replaces the eight tabs; only the open page is rendered, so the app
  is faster too.
- Library: one search bar, All/Photos/Videos/Favorites switch, filters tucked
  into a popover with an active-filter summary and Clear, month headings, a
  5-column grid and a details dialog that combines viewer and editor.
- Select mode with a bulk toolbar (tag, rate, add to/remove from album, remove).
- People, Albums and Places are card grids that open the filtered Library.
- Import is a single form with an "Advanced options" section; duplicate review,
  health check, safe sharing and maintenance live under Tools.
- New dark theme, redesigned lock screen, far fewer emojis. System fonts only —
  the UI makes no external requests.
- Face recognition and per-person folders are now separate options
  (`scan_directory(face_folders=...)`).

### Added
- **Reconnect moved files** (Tools → Library health): point to where a moved
  folder or drive is now; files are matched by layout, or by name + size
  (+ content hash). Preview first; nothing on disk is changed.
- **Fix date** in bulk: shift capture times by days/hours/minutes.
- **Rename** in bulk from a pattern (`{date}_{time}_{name}`, `{n}`, `{place}`,
  `{camera}`) with a preview; never overwrites, renames XMP sidecars too.
- Previous/next navigation in the photo viewer.
- Smart search indexes the saved preview when the original is unavailable, so
  search works for offline/moved libraries; "Index now" button in Tools.
- UI flow tests for every page (`tests/test_app_flows.py`) and tests for the
  new library operations (`tests/test_library_ops.py`).

### Fixed
- Library toolbar wrapped letter-by-letter in narrower windows (now two rows).
- Changing grid page now scrolls back to the top.
- Viewer says when the original is missing instead of silently showing a
  low-resolution preview, and no longer claims an XMP sidecar was written.
- Sidebar showed "Indexing 0/0" while the index was being prepared.

---

## [1.2.0] — 2026-12-21

A hardening release after benchmarking against Lightroom Classic, digiKam,
Immich and PhotoPrism. See `docs/COMPARISON.md` for the full review.

### Security
- **Fixed lock bypass:** the lock screen's "Reset lock" button let anyone
  remove the passphrase and get in. Reset now requires deleting the credential
  file on disk. The desktop login no longer accepts on Enter without verifying.
- PBKDF2 raised to 600,000 iterations (OWASP 2023); older hashes are upgraded
  transparently on the next successful login.
- `set_passphrase` refuses to overwrite an existing passphrase; disabling the
  lock requires the current passphrase; a session that skipped setup is locked
  once any passphrase exists.
- Credential file writes are serialised, fsync'd and created owner-only.
- Lockout capped at 1 hour; hint may not contain the passphrase.
- Stack traces and the developer toolbar are hidden in the UI.

### Fixed — data safety
- Move/copy no longer treats "same size" as "same file": identity is checked by
  SHA-256, so a different photo with the same name and size is never deleted
  or skipped. Cross-volume moves are copy → verify → delete.
- Exact duplicates are detected by content hash instead of pHash equality,
  which silently dropped distinct burst shots.
- Deleting files sends them to the Recycle Bin (or app `.trash/`), never
  permanently.
- **Privacy export** no longer falls back to copying the original (with GPS)
  when re-encoding fails; videos are skipped instead of copied with metadata.
  Exports are rotated upright.
- Foreign keys are enforced, so purges cascade instead of leaving orphans.
- Library reset closes DB connections and removes WAL/SHM files.

### Fixed — correctness
- **Semantic search was broken** with transformers 5 (no embeddings were ever
  stored, while the UI reported success). Fixed, with a regression test.
- New items had `id=None` until a batch flush, so faces, embeddings and
  thumbnails could be attached to nothing.
- Capture dates now keep the full timestamp and prefer `DateTimeOriginal`;
  video dates come from the MP4/MOV header.
- Face labels no longer restart at `Person_0` on every import: new faces are
  matched against known people and new clusters get unique numbers.
- Image files are closed after reading (moves no longer fail on Windows).
- Re-running smart albums no longer duplicates every event album.
- GPS parsing rejects malformed and (0,0) fixes; hemisphere handling hardened.
- Backfill reports what it actually stored and skips missing files.

### Added
- Full-size viewer with an EXIF/info panel.
- Keywords (edit, filter, bulk add) written to XMP `dc:subject`.
- Manual albums: create, add from bulk actions, remove, export as ZIP
  (optionally metadata-stripped).
- Sort options, minimum-rating and camera filters; bulk rating / trash.
- Camera make/model, lens, dimensions and import time stored per item.
- XMP sidecars include rating and people; sidecars travel with moved files;
  writing sidecars on import is now opt-in.
- RAW/HEIC/AVIF indexing (previews with optional `rawpy` / `pillow-heif`).
- `AIPM_DATA_DIR` environment variable to keep data outside the program folder.
- Test suite (65 tests incl. headless UI tests) and a CI workflow.

### Performance
- Semantic search uses a cached numpy matrix instead of parsing every
  embedding per query; text embeddings are cached.
- Duplicate finder is vectorised (XOR + popcount) with union-find grouping.
- CLIP model loads from the local cache without network round-trips.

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
