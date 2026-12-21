"""
app_logger.py — Centralised logging setup.
Import get_logger() in every module instead of using print().
"""

import logging
import os
from config import LOG_LEVEL, LOG_FORMAT, LOG_DATE_FORMAT, DATA_DIR

_LOG_FILE = os.path.join(DATA_DIR, "aiphotomgr.log")

_configured = False


def configure_logging():
    global _configured
    if _configured:
        return
    level = getattr(logging, LOG_LEVEL.upper(), logging.INFO)
    fmt = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

    root = logging.getLogger()
    root.setLevel(level)
    # Third-party HTTP clients log every request at INFO — keep the log useful.
    for noisy in ("httpx", "httpcore", "urllib3", "huggingface_hub", "PIL"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(level)
    ch.setFormatter(fmt)
    root.addHandler(ch)

    # Rotating file handler (5 MB × 3 backups)
    try:
        from logging.handlers import RotatingFileHandler
        fh = RotatingFileHandler(_LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setLevel(level)
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception:
        pass  # Non-fatal — console logging still works

    _configured = True


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)
