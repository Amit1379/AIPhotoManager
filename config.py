"""
config.py — Central configuration for all tunable constants.
Edit here to adjust behaviour without touching business logic.
"""

import os
import sys

# ── Data location ────────────────────────────────────────────────────
# Library DB, thumbnails, credential file and logs live here. Override with
# the AIPM_DATA_DIR environment variable (used by the test-suite and by
# portable installs that want data outside the program folder).
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
# Packaged build (PyInstaller exe / MSIX): the program folder is read-only, so
# the library lives in the user's local app data instead.
FROZEN = bool(getattr(sys, "frozen", False))
RESOURCE_DIR = getattr(sys, "_MEIPASS", PROJECT_DIR)
_DEFAULT_DATA_DIR = (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AIPhotoManager")
                     if FROZEN else PROJECT_DIR)
DATA_DIR = os.path.abspath(os.environ.get("AIPM_DATA_DIR") or _DEFAULT_DATA_DIR)
os.makedirs(DATA_DIR, exist_ok=True)

# ── Scanning & batch processing ──────────────────────────────────────
BATCH_SIZE = 100           # DB rows committed per batch
CLIP_BATCH_SIZE = 32       # Images per CLIP forward pass
IO_WORKERS = 8             # Thread pool size for file I/O
CPU_WORKER_FRACTION = 0.90 # Fraction of cores used for face extraction

# ── Supported file extensions ────────────────────────────────────────
PHOTO_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.jpe', '.tiff', '.tif', '.bmp', '.webp',
                    '.heic', '.heif', '.avif', '.gif'}
# Camera RAW formats are indexed (date, size, hash). Thumbnails/AI work only
# when the optional `rawpy` package is installed.
RAW_EXTENSIONS = {'.dng', '.cr2', '.cr3', '.nef', '.nrw', '.arw', '.srf', '.sr2',
                  '.orf', '.rw2', '.raf', '.pef', '.srw', '.x3f', '.3fr', '.iiq'}
PHOTO_EXTENSIONS |= RAW_EXTENSIONS
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.avi', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.3gp', '.mts', '.m2ts'}

# Folders never descended into during a scan (app data, OS/system folders).
SKIP_DIR_NAMES = {'.cache', '.trash', '$recycle.bin', 'system volume information',
                  '.git', '__pycache__', 'venv', '.venv', 'node_modules', '@eadir'}

# ── Face clustering (DBSCAN) ─────────────────────────────────────────
FACE_EPS = 0.35            # Max cosine distance within a cluster
FACE_MIN_SAMPLES = 2       # Min faces to form a named cluster
FACE_MATCH_DISTANCE = 0.35 # Max cosine distance to match a known person on re-import

# ── Semantic search ──────────────────────────────────────────────────
SEMANTIC_THRESHOLD = 0.22  # Min cosine similarity to include in results
CLIP_MODEL_ID = "openai/clip-vit-base-patch32"
# Packaged builds ship the model files so search works offline from the first start.
BUNDLED_CLIP_DIR = os.path.join(RESOURCE_DIR, "models", "clip")

# ── UI ───────────────────────────────────────────────────────────────
PAGE_SIZE = 20
THUMB_SIZE = (300, 300)

# ── File I/O ─────────────────────────────────────────────────────────
FAST_COPY_BUFFER = 1024 * 1024  # 1 MB
MAGIC_READ_BYTES = 16           # Header bytes read for type detection
HASH_CHUNK = 1024 * 1024        # Chunk size for content hashing

# ── Metadata sidecars ─────────────────────────────────────────────────
# Lightroom/digiKam default: do not write sidecars into the user's folders on
# import unless asked. Manual edits always write a sidecar.
WRITE_XMP_ON_IMPORT = False

# ── Duplicate detection ──────────────────────────────────────────────
DUPLICATE_PHASH_THRESHOLD = 8   # Max pHash hamming distance to consider "near-duplicate"

# ── Smart albums ──────────────────────────────────────────────────────
ALBUM_MIN_PHOTOS      = 3       # Minimum photos to form an event album
ALBUM_EVENT_GAP_DAYS  = 3       # Days gap between photos that splits two events
ALBUM_PERSON_MIN      = 3       # Min appearances for a person album

# ── Backfill ─────────────────────────────────────────────────────────
BACKFILL_ON_STARTUP = True      # Auto-backfill CLIP embeddings when app starts
BACKFILL_BATCH_SIZE = 16        # Images per CLIP pass during backfill

# ── Watcher ───────────────────────────────────────────────────────────
WATCHER_DEBOUNCE_SECONDS = 8    # Wait this long after last file event before scanning
WATCHER_POLL_INTERVAL    = 1    # Watchdog observer poll interval (seconds)

# ── Logging ──────────────────────────────────────────────────────────
LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
