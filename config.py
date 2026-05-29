"""
config.py — Central configuration for all tunable constants.
Edit here to adjust behaviour without touching business logic.
"""

# ── Scanning & batch processing ──────────────────────────────────────
BATCH_SIZE = 100           # DB rows committed per batch
CLIP_BATCH_SIZE = 32       # Images per CLIP forward pass
IO_WORKERS = 8             # Thread pool size for file I/O
CPU_WORKER_FRACTION = 0.90 # Fraction of cores used for face extraction

# ── Supported file extensions ────────────────────────────────────────
PHOTO_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.tiff', '.tif', '.bmp', '.webp', '.heic', '.heif'}
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.avi', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.3gp'}

# ── Face clustering (DBSCAN) ─────────────────────────────────────────
FACE_EPS = 0.35            # Max cosine distance within a cluster
FACE_MIN_SAMPLES = 2       # Min faces to form a named cluster

# ── Semantic search ──────────────────────────────────────────────────
SEMANTIC_THRESHOLD = 0.22  # Min cosine similarity to include in results
CLIP_MODEL_ID = "openai/clip-vit-base-patch32"

# ── UI ───────────────────────────────────────────────────────────────
PAGE_SIZE = 20
THUMB_SIZE = (300, 300)

# ── File I/O ─────────────────────────────────────────────────────────
FAST_COPY_BUFFER = 1024 * 1024  # 1 MB
MAGIC_READ_BYTES = 16           # Header bytes read for type detection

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
