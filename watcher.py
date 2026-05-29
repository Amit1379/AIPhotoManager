"""
watcher.py — Folder watcher for automatic photo/video import.

Usage
-----
Call `start_watcher(folder, semantic_engine)` to begin watching.
Call `stop_watcher()` to stop.
Read `get_watcher_status()` at any time for UI display.

Architecture
------------
  watchdog Observer  →  _EventHandler.on_created/moved
       ↓ (thread-safe queue)
  _debounce_thread   →  waits WATCHER_DEBOUNCE_SECONDS after last event
       ↓
  scanner.scan_directory()   (runs in its own thread so UI stays live)
       ↓
  status dict  ←  UI reads this via get_watcher_status()
"""

import os
import threading
import time
from datetime import datetime
from queue import Queue, Empty

from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from app_logger import get_logger
from config import (
    WATCHER_DEBOUNCE_SECONDS, WATCHER_POLL_INTERVAL,
    PHOTO_EXTENSIONS, VIDEO_EXTENSIONS,
)

log = get_logger(__name__)

# ── Shared state (module-level, survives Streamlit reruns) ────────────
_lock   = threading.Lock()
_status = {
    "running":      False,
    "watch_folder": "",
    "last_scan":    None,       # datetime of last completed scan
    "last_result":  None,       # dict from scanner.scan_directory
    "scanning":     False,      # True while a scan is in progress
    "total_added":  0,
    "total_skipped": 0,
    "error":        None,
}

_observer:      Observer | None = None
_debounce_thread: threading.Thread | None = None
_event_queue:   Queue = Queue()
_stop_event:    threading.Event = threading.Event()


def get_watcher_status() -> dict:
    with _lock:
        return dict(_status)


def _update_status(**kwargs):
    with _lock:
        _status.update(kwargs)


# ── File-system event handler ─────────────────────────────────────────

_WATCHED_EXTS = PHOTO_EXTENSIONS | VIDEO_EXTENSIONS


class _EventHandler(FileSystemEventHandler):
    def _is_media(self, path: str) -> bool:
        return os.path.splitext(path.lower())[1] in _WATCHED_EXTS

    def on_created(self, event):
        if not event.is_directory and self._is_media(event.src_path):
            log.debug("Watcher: new file detected — %s", event.src_path)
            _event_queue.put(("created", event.src_path))

    def on_moved(self, event):
        if not event.is_directory and self._is_media(event.dest_path):
            log.debug("Watcher: file moved in — %s", event.dest_path)
            _event_queue.put(("moved", event.dest_path))


# ── Debounce + scan thread ────────────────────────────────────────────

def _debounce_loop(watch_folder: str, semantic_engine):
    """
    Drain the event queue.  Once events stop arriving for
    WATCHER_DEBOUNCE_SECONDS, trigger a scan of the watch folder.
    """
    import scanner as _scanner

    log.info("Watcher debounce thread started for '%s'.", watch_folder)
    last_event_time = None

    while not _stop_event.is_set():
        try:
            _event_queue.get(timeout=0.5)
            last_event_time = time.monotonic()
        except Empty:
            pass

        if last_event_time is None:
            continue

        elapsed = time.monotonic() - last_event_time
        if elapsed < WATCHER_DEBOUNCE_SECONDS:
            continue

        # Debounce window passed — drain any stragglers and scan
        while not _event_queue.empty():
            try:
                _event_queue.get_nowait()
            except Empty:
                break

        last_event_time = None
        log.info("Watcher: debounce window elapsed, starting scan of '%s'.", watch_folder)
        _update_status(scanning=True, error=None)

        try:
            result = _scanner.scan_directory(
                watch_folder,
                dest_dir="",
                do_date=True, do_location=True, do_faces=True,
                action='copy',
                deduplicate=True, process_semantic=True,
                semantic_engine=semantic_engine,
            )
            with _lock:
                _status["last_scan"]    = datetime.now()
                _status["last_result"]  = result
                _status["total_added"]  += result.get("added", 0)
                _status["total_skipped"] += result.get("skipped", 0)
                _status["scanning"]      = False
            log.info("Watcher scan complete: %s", result.get("message", ""))
        except Exception as exc:
            log.error("Watcher scan failed: %s", exc)
            _update_status(scanning=False, error=str(exc))

    log.info("Watcher debounce thread stopped.")


# ── Public API ────────────────────────────────────────────────────────

def start_watcher(watch_folder: str, semantic_engine=None) -> bool:
    """
    Start watching *watch_folder* for new media.
    Returns True on success, False if already running or folder invalid.
    """
    global _observer, _debounce_thread

    if _status["running"]:
        log.warning("Watcher already running — stop it first.")
        return False

    watch_folder = os.path.realpath(os.path.abspath(watch_folder))
    if not os.path.isdir(watch_folder):
        log.error("Watcher: '%s' is not a valid directory.", watch_folder)
        return False

    _stop_event.clear()
    while not _event_queue.empty():       # flush stale events
        try:
            _event_queue.get_nowait()
        except Empty:
            break

    # Start watchdog observer
    _observer = Observer(timeout=WATCHER_POLL_INTERVAL)
    _observer.schedule(_EventHandler(), watch_folder, recursive=True)
    _observer.start()

    # Start debounce/scan thread
    _debounce_thread = threading.Thread(
        target=_debounce_loop,
        args=(watch_folder, semantic_engine),
        daemon=True,
        name="watcher-debounce",
    )
    _debounce_thread.start()

    _update_status(
        running=True, watch_folder=watch_folder,
        last_scan=None, last_result=None,
        total_added=0, total_skipped=0,
        scanning=False, error=None,
    )
    log.info("Watcher started on '%s'.", watch_folder)
    return True


def stop_watcher():
    """Stop the watcher and clean up threads."""
    global _observer, _debounce_thread

    _stop_event.set()

    if _observer and _observer.is_alive():
        _observer.stop()
        _observer.join(timeout=5)
    _observer = None

    if _debounce_thread and _debounce_thread.is_alive():
        _debounce_thread.join(timeout=10)
    _debounce_thread = None

    _update_status(running=False, scanning=False)
    log.info("Watcher stopped.")
