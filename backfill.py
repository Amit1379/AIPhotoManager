"""
backfill.py — Background CLIP embedding backfill.

Runs once at app startup (if BACKFILL_ON_STARTUP is True) and fills in
SemanticEmbedding rows for any photos that were imported without them.
Progress is stored in a module-level dict so every Streamlit rerun can
read it without hitting the DB.
"""

import threading
from datetime import datetime

from app_logger import get_logger
from config import BACKFILL_ON_STARTUP, BACKFILL_BATCH_SIZE

log = get_logger(__name__)

# ── Shared state ──────────────────────────────────────────────────────
_lock  = threading.Lock()
_state = {
    "started":   False,   # has a backfill ever been launched this session
    "running":   False,   # currently in progress
    "done":      0,       # photos processed so far
    "total":     0,       # photos that needed backfill at start
    "added":     0,       # embeddings actually stored
    "failed":    0,       # unreadable / missing files
    "finished":  False,   # completed successfully
    "started_at": None,
    "ended_at":  None,
    "error":     None,
}


def get_state() -> dict:
    with _lock:
        return dict(_state)


def _set(**kwargs):
    with _lock:
        _state.update(kwargs)


def _count_missing() -> int:
    from database import SessionLocal, Media, SemanticEmbedding
    from sqlalchemy.orm import Session
    s: Session = SessionLocal()
    try:
        return (
            s.query(Media)
             .filter(Media.media_type == 'photo')
             .outerjoin(SemanticEmbedding)
             .filter(SemanticEmbedding.id.is_(None))
             .count()
        ) or 0
    finally:
        s.close()


def _run_backfill(semantic_engine):
    import os
    from database import SessionLocal, Media, SemanticEmbedding
    s = SessionLocal()
    added = failed = 0
    try:
        photos = (
            s.query(Media.id, Media.filepath)
             .filter(Media.media_type == 'photo')
             .outerjoin(SemanticEmbedding)
             .filter(SemanticEmbedding.id.is_(None))
             .all()
        )
        total = len(photos)
        _set(total=total, done=0, added=0, failed=0, running=True, finished=False,
             started_at=datetime.now(), error=None)
        log.info("Backfill started: %d photos need embeddings.", total)

        for i in range(0, total, BACKFILL_BATCH_SIZE):
            batch = [(mid, p) for mid, p in photos[i:i + BACKFILL_BATCH_SIZE] if os.path.exists(p)]
            failed += min(BACKFILL_BATCH_SIZE, total - i) - len(batch)
            if batch:
                results = semantic_engine.extract_batch_embeddings(
                    [p for _, p in batch], batch_size=BACKFILL_BATCH_SIZE)
                for mid, p in batch:
                    emb = results.get(p)
                    if emb:
                        s.add(SemanticEmbedding(media_id=mid, embedding_json=emb))
                        added += 1
                    else:
                        failed += 1
                s.commit()
            _set(done=min(i + BACKFILL_BATCH_SIZE, total), added=added, failed=failed)

        _set(running=False, finished=True, ended_at=datetime.now(), done=total,
             added=added, failed=failed)
        log.info("Backfill complete: %d embeddings added, %d failed/missing.", added, failed)

    except Exception as exc:
        log.error("Backfill failed: %s", exc)
        _set(running=False, error=str(exc))
        try:
            s.rollback()
        except Exception:
            pass
    finally:
        s.close()


def ensure_started(semantic_engine):
    """
    Launch the backfill thread once per process lifetime.
    Safe to call on every Streamlit rerun — only starts once.
    """
    with _lock:
        if _state["started"]:
            return
        if not BACKFILL_ON_STARTUP:
            return
        if semantic_engine is None:
            return
        _state["started"] = True

    missing = _count_missing()
    if missing == 0:
        _set(running=False, finished=True, total=0, done=0)
        log.info("Backfill: no photos missing embeddings.")
        return

    t = threading.Thread(
        target=_run_backfill,
        args=(semantic_engine,),
        daemon=True,
        name="clip-backfill",
    )
    t.start()
