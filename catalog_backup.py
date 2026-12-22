"""
catalog_backup.py — automatic backups of the library catalog (library.db).

The catalog holds everything that isn't in the photo files themselves:
people, keywords, ratings, albums, descriptions, library folders. Backups are
consistent snapshots made with SQLite's online backup API (safe while the app
is running), kept in <data dir>/backups:

  * once a day when the app starts,
  * before every bulk or destructive action (reset, remove, rename, …),
  * on demand.

The newest KEEP backups are kept. Photo files are never part of a backup, and
smart-search vectors are left out (they are rebuilt after a restore).
"""

import os
import re
import shutil
import sqlite3
import threading
from contextlib import closing
from datetime import datetime

from app_logger import get_logger
from config import DATA_DIR

log = get_logger(__name__)

BACKUP_DIR = os.path.join(DATA_DIR, "backups")
KEEP = 20
_NAME_RE = re.compile(r"^library-(\d{8}-\d{6})(?:-([a-z0-9_-]+))?\.db$")
_lock = threading.Lock()


def _db_path():
    import database
    return database.db_path()


def _slug(reason: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", (reason or "").lower()).strip("-")[:40]


def create_backup(reason: str = "manual") -> str | None:
    """Snapshot the catalog. Returns the backup path, or None if there is nothing to back up."""
    src = _db_path()
    if not os.path.exists(src):
        return None
    with _lock:
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = os.path.join(BACKUP_DIR, f"library-{stamp}-{_slug(reason) or 'manual'}.db")
        n = 2
        while os.path.exists(dest):
            dest = os.path.join(BACKUP_DIR, f"library-{stamp}-{_slug(reason) or 'manual'}-{n}.db")
            n += 1
        tmp = dest + ".part"
        try:
            # closing(): sqlite3's own context manager commits but never closes.
            with closing(sqlite3.connect(src, timeout=30)) as s, closing(sqlite3.connect(tmp)) as d:
                s.backup(d)
                # Smart-search vectors are ~95% of the catalog and are rebuilt
                # automatically, so leave them out to keep backups small.
                if d.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_embeddings'").fetchone():
                    d.execute("DELETE FROM semantic_embeddings")
                    d.commit()
                    d.execute("VACUUM")
            os.replace(tmp, dest)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        _prune()
    log.info("Catalog backup created (%s): %s", reason, dest)
    return dest


def safe_backup(reason: str) -> str | None:
    """create_backup that never raises — for use before user actions."""
    try:
        return create_backup(reason)
    except Exception as exc:
        log.error("Catalog backup (%s) failed: %s", reason, exc)
        return None


def list_backups() -> list:
    """Newest first: [{path, name, when, reason, size}]."""
    if not os.path.isdir(BACKUP_DIR):
        return []
    out = []
    for name in os.listdir(BACKUP_DIR):
        m = _NAME_RE.match(name)
        if not m:
            continue
        path = os.path.join(BACKUP_DIR, name)
        try:
            when = datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
            out.append({"path": path, "name": name, "when": when,
                        "reason": (m.group(2) or "manual").replace("-", " "),
                        "size": os.path.getsize(path), "_mtime": os.path.getmtime(path)})
        except (ValueError, OSError):
            continue
    # Names only have one-second resolution: the file time orders backups made in the same second.
    return sorted(out, key=lambda b: (b["when"], b["_mtime"]), reverse=True)


def _prune():
    for b in list_backups()[KEEP:]:
        try:
            os.remove(b["path"])
        except OSError as exc:
            log.warning("Could not remove old backup %s: %s", b["path"], exc)


def daily_backup() -> str | None:
    """Make today's backup if there isn't one yet."""
    today = datetime.now().date()
    if any(b["when"].date() == today for b in list_backups()):
        return None
    return safe_backup("daily")


def _valid_catalog(path: str) -> tuple[bool, str]:
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as c:
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return False, "The backup file is damaged."
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "media" not in tables:
                return False, "That file is not a library catalog."
        return True, ""
    except sqlite3.Error as exc:
        return False, f"Cannot read the backup: {exc}"


PREVIEWS_KEEP = 2      # preview sets kept from resets (they can be large)


def _previews_dir(backup_path: str) -> str:
    return os.path.splitext(backup_path)[0] + "-previews"


def stash_previews(backup_path: str, cache_dir: str) -> str | None:
    """
    Before a reset: move the previews next to the backup instead of deleting
    them. For photos whose original is offline the preview is the only copy,
    and preview file names follow catalog ids, so they only fit that backup.
    """
    if not backup_path or not os.path.isdir(cache_dir):
        return None
    dest = _previews_dir(backup_path)
    os.makedirs(dest, exist_ok=True)
    for name in os.listdir(cache_dir):
        if name.startswith("thumb_"):
            shutil.move(os.path.join(cache_dir, name), os.path.join(dest, name))
    sets = sorted((d for d in os.listdir(BACKUP_DIR) if d.endswith("-previews")), reverse=True)
    for old in sets[PREVIEWS_KEEP:]:
        shutil.rmtree(os.path.join(BACKUP_DIR, old), ignore_errors=True)
    return dest


def _restore_previews(backup_path: str) -> int:
    src = _previews_dir(backup_path)
    if not os.path.isdir(src):
        return 0
    cache = os.path.join(DATA_DIR, ".cache")
    os.makedirs(cache, exist_ok=True)
    n = 0
    for name in os.listdir(src):
        shutil.copy2(os.path.join(src, name), os.path.join(cache, name))
        n += 1
    return n


def restore_backup(path: str) -> tuple[bool, str]:
    """
    Replace the current catalog with a backup. The current catalog is backed
    up first, so a restore can itself be undone.
    """
    path = os.path.realpath(path)
    if os.path.dirname(path) != os.path.realpath(BACKUP_DIR) or not _NAME_RE.match(os.path.basename(path)):
        return False, "Only backups from the backup folder can be restored."
    ok, msg = _valid_catalog(path)
    if not ok:
        return False, msg
    safe_backup("before-restore")
    import database
    with _lock:
        database.engine.dispose()
        dst = database.db_path()
        for suffix in ("-wal", "-shm"):
            if os.path.exists(dst + suffix):
                os.remove(dst + suffix)
        with closing(sqlite3.connect(path)) as s, closing(sqlite3.connect(dst)) as d:
            s.backup(d)
    database.init_db()
    previews = _restore_previews(path)
    log.warning("Catalog restored from %s (%d previews)", path, previews)
    when = datetime.strptime(_NAME_RE.match(os.path.basename(path)).group(1), "%Y%m%d-%H%M%S")
    return True, f"Restored the library as it was on {when:%d %b %Y at %H:%M}."
