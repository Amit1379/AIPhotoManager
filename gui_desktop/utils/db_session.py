"""
db_session.py — Thread-safe SQLAlchemy session management for the desktop GUI.

Each thread gets its own session to avoid threading issues. Sessions are
thread-local and managed automatically.
"""

import threading
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import os

# Thread-local storage
_thread_local = threading.local()

# Global engine (reused across threads, thread-safe)
_engine = None
_engine_lock = threading.Lock()


def init_engine():
    """Initialize the database engine (call once at app startup)."""
    global _engine
    with _engine_lock:
        if _engine is None:
            db_path = os.path.abspath('library.db')
            _engine = create_engine(
                f'sqlite:///{db_path}',
                connect_args={'check_same_thread': False},
                poolclass=None,  # No connection pooling for SQLite
            )


def get_session():
    """Get or create a session for the current thread."""
    if not hasattr(_thread_local, 'session') or _thread_local.session is None:
        if _engine is None:
            init_engine()

        Session = sessionmaker(bind=_engine)
        _thread_local.session = Session()

    return _thread_local.session


def close_session():
    """Close the current thread's session."""
    if hasattr(_thread_local, 'session') and _thread_local.session is not None:
        _thread_local.session.close()
        _thread_local.session = None


class SessionContext:
    """Context manager for automatic session cleanup."""

    def __enter__(self):
        return get_session()

    def __exit__(self, exc_type, exc_val, exc_tb):
        close_session()
