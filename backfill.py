"""
backfill.py — Background CLIP embedding backfill.

Runs once at app startup (if BACKFILL_ON_STARTUP is True) and fills in
SemanticEmbedding rows for any photos that were imported without them.
Progress is stored in a module-level dict so every Streamlit rerun can
read it without hitting the DB.

If a photo's original is unavailable (moved, deleted, drive unplugged) the
cached preview is indexed instead — CLIP works at 224 px, so previews give
practically the same search results (like Lightroom's Smart Previews).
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
    "from_preview": 0,    # indexed from the cached preview (original unavailable)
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
             .outerjoin(SemanticEmbedding)
             .filter(SemanticEmbedding.id.is_(None))
             .count()
        ) or 0
    finally:
        s.close()


def _source_for(media_id, filepath, media_type="photo"):
    """Original if readable, else the cached preview, else None. Videos are
    indexed from their preview frame (CLIP reads images, not video)."""
    import os
    if media_type == "photo" and filepath and os.path.exists(filepath):
        return filepath
    from config import DATA_DIR
    thumb = os.path.join(DATA_DIR, ".cache", f"thumb_{media_id}.jpg")
    return thumb if os.path.exists(thumb) else None


def _run_backfill(semantic_engine):
    while True:
        _run_once(semantic_engine)
        with _lock:
            if not _state.pop("again", False):
                return
            _state["running"] = True
        log.info("Backfill: the library changed during the run — checking again.")


def _run_once(semantic_engine):
    from sqlalchemy.exc import IntegrityError
    from database import SessionLocal, Media, SemanticEmbedding
    s = SessionLocal()
    added = failed = from_preview = 0
    try:
        photos = (
            s.query(Media.id, Media.filepath, Media.media_type)
             .outerjoin(SemanticEmbedding)
             .filter(SemanticEmbedding.id.is_(None))
             .all()
        )
        total = len(photos)
        _set(total=total, done=0, added=0, failed=0, running=True, finished=False,
             started_at=datetime.now(), error=None)
        log.info("Backfill started: %d photos need embeddings.", total)

        for i in range(0, total, BACKFILL_BATCH_SIZE):
            chunk = photos[i:i + BACKFILL_BATCH_SIZE]
            batch = [(mid, p, _source_for(mid, p, t)) for mid, p, t in chunk]
            batch = [(mid, p, src) for mid, p, src in batch if src]
            failed += len(chunk) - len(batch)
            if batch:
                results = semantic_engine.extract_batch_embeddings(
                    [src for _, _, src in batch], batch_size=BACKFILL_BATCH_SIZE)
                # The library can change while we work (undo, restore, removal):
                # keep only rows that still exist and have no vector yet.
                live = {r[0] for r in s.query(Media.id).filter(Media.id.in_([b[0] for b in batch]))} - \
                       {r[0] for r in s.query(SemanticEmbedding.media_id)
                        .filter(SemanticEmbedding.media_id.in_([b[0] for b in batch]))}
                for mid, p, src in batch:
                    emb = results.get(src)
                    if emb and mid in live:
                        s.add(SemanticEmbedding(media_id=mid, embedding_json=emb))
                        added += 1
                        from_preview += src != p
                    elif not emb:
                        failed += 1
                try:
                    s.commit()
                except IntegrityError:          # a row vanished between the check and the commit
                    s.rollback()
            _set(done=min(i + BACKFILL_BATCH_SIZE, total), added=added, failed=failed,
                 from_preview=from_preview)

        _set(running=False, finished=True, ended_at=datetime.now(), done=total,
             added=added, failed=failed)
        log.info("Backfill complete: %d embeddings added (%d from previews), %d unavailable.",
                 added, from_preview, failed)

    except Exception as exc:
        log.error("Backfill failed: %s", exc)
        _set(running=False, error=str(exc))
        try:
            s.rollback()
        except Exception:
            pass
    finally:
        s.close()


def restart(semantic_engine) -> bool:
    """Run the backfill again (e.g. from a button). Returns False if one is running."""
    with _lock:
        if semantic_engine is None:
            return False
        if _state["running"]:
            _state["again"] = True      # the running pass checks again when it ends
            return False
        _state["started"] = False
    return ensure_started(semantic_engine, force=True)


def ensure_started(semantic_engine, force=False):
    """
    Launch the backfill thread once per process lifetime.
    Safe to call on every Streamlit rerun — only starts once.
    """
    with _lock:
        if _state["started"]:
            return
        if not (BACKFILL_ON_STARTUP or force):
            return False
        if semantic_engine is None:
            return False
        _state["started"] = True
        _state["running"] = True   # claim it before the thread starts

    missing = _count_missing()
    if missing == 0:
        _set(running=False, finished=True, total=0, done=0)
        log.info("Backfill: no photos missing embeddings.")
        return True

    t = threading.Thread(
        target=_run_backfill,
        args=(semantic_engine,),
        daemon=True,
        name="clip-backfill",
    )
    t.start()
    return True
