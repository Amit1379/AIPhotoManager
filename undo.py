"""
Undo for library changes.

Before a change, `record()` snapshots every row it can touch (the photos, their
faces and album memberships, and any albums or library folders involved) and
keeps a copy of the photos' previews. `undo_last()` puts those rows back.

Only the most recent change can be undone, then the one before it, and so on:
undoing out of order could overwrite later edits. Files are only moved back
for changes that moved them (renames). Files sent to the Recycle Bin have to be
restored from the Recycle Bin; their library records come back straight away.
"""
import json
import logging
import os
import shutil
from datetime import datetime

from config import DATA_DIR
from database import (SessionLocal, Media, FaceLink, Album, AlbumMedia, LibraryRoot, UndoAction)

log = logging.getLogger(__name__)

KEEP = 30
CACHE_DIR = os.path.join(DATA_DIR, ".cache")
UNDO_DIR = os.path.join(CACHE_DIR, "undo")
_CHUNK = 500


def _ser(v):
    return {"__dt__": v.isoformat()} if isinstance(v, datetime) else v


def _de(v):
    return datetime.fromisoformat(v["__dt__"]) if isinstance(v, dict) and "__dt__" in v else v


def _row(obj):
    return {c.name: _ser(getattr(obj, c.name)) for c in obj.__table__.columns}


def _chunks(ids):
    ids = list(ids)
    for i in range(0, len(ids), _CHUNK):
        yield ids[i:i + _CHUNK]


def _snapshot(session, media_ids, album_ids, root_ids):
    snap = {"media": [], "faces": [], "links": [], "albums": [], "album_links": [], "roots": []}
    for part in _chunks(media_ids):
        snap["media"] += [_row(m) for m in session.query(Media).filter(Media.id.in_(part))]
        snap["faces"] += [_row(f) for f in session.query(FaceLink).filter(FaceLink.media_id.in_(part))]
        snap["links"] += [_row(a) for a in session.query(AlbumMedia).filter(AlbumMedia.media_id.in_(part))]
    if album_ids:
        snap["albums"] = [_row(a) for a in session.query(Album).filter(Album.id.in_(list(album_ids)))]
        snap["album_links"] = [_row(a) for a in
                               session.query(AlbumMedia).filter(AlbumMedia.album_id.in_(list(album_ids)))]
    if root_ids:
        snap["roots"] = [_row(r) for r in session.query(LibraryRoot).filter(LibraryRoot.id.in_(list(root_ids)))]
    return snap


def record(label, media_ids=(), album_ids=(), root_ids=(), moves_files=False,
           keep_previews=False, created_album=None):
    """Snapshot what a change is about to touch. Returns the undo id (or None)."""
    session = SessionLocal()
    try:
        payload = _snapshot(session, set(media_ids), set(album_ids), set(root_ids))
        payload.update(moves_files=bool(moves_files), created_album=created_album)
        act = UndoAction(created_at=datetime.now(), label=label, payload=json.dumps(payload))
        session.add(act)
        session.commit()
        aid = act.id
    except Exception as exc:
        session.rollback()
        log.error("Could not record undo for %r: %s", label, exc)
        return None
    finally:
        session.close()
    if keep_previews and media_ids:
        dst = os.path.join(UNDO_DIR, str(aid))
        os.makedirs(dst, exist_ok=True)
        for mid in media_ids:
            src = os.path.join(CACHE_DIR, f"thumb_{mid}.jpg")
            if os.path.exists(src):
                try:
                    shutil.copy2(src, dst)
                except OSError:
                    pass
    _prune()
    return aid


def discard(action_id):
    """Drop an undo entry whose change did not happen (e.g. it failed)."""
    if not action_id:
        return
    session = SessionLocal()
    try:
        session.query(UndoAction).filter(UndoAction.id == action_id).delete()
        session.commit()
    finally:
        session.close()
    shutil.rmtree(os.path.join(UNDO_DIR, str(action_id)), ignore_errors=True)


def _prune():
    session = SessionLocal()
    try:
        old = [a.id for a in session.query(UndoAction.id).order_by(UndoAction.id.desc()).offset(KEEP)]
        if old:
            session.query(UndoAction).filter(UndoAction.id.in_(old)).delete(synchronize_session=False)
            session.commit()
    finally:
        session.close()
    if os.path.isdir(UNDO_DIR):
        session = SessionLocal()
        try:
            live = {str(a.id) for a in session.query(UndoAction.id).filter(UndoAction.undone == 0)}
        finally:
            session.close()
        for d in os.listdir(UNDO_DIR):
            if d not in live:
                shutil.rmtree(os.path.join(UNDO_DIR, d), ignore_errors=True)


def last():
    """The change that Undo would reverse: {id, label, when, count} or None."""
    session = SessionLocal()
    try:
        a = (session.query(UndoAction).filter(UndoAction.undone == 0)
             .order_by(UndoAction.id.desc()).first())
        if not a:
            return None
        p = json.loads(a.payload)
        n = len(p.get("media", [])) or len(p.get("album_links", [])) or len(p.get("albums", []))
        return {"id": a.id, "label": a.label, "when": a.created_at, "count": n}
    finally:
        session.close()


def history(limit=10):
    session = SessionLocal()
    try:
        return [{"id": a.id, "label": a.label, "when": a.created_at, "undone": bool(a.undone)}
                for a in session.query(UndoAction).order_by(UndoAction.id.desc()).limit(limit)]
    finally:
        session.close()


def _move_back(cur, old):
    """Move a renamed file (and its sidecar) back. Returns True if `old` now holds it."""
    if os.path.normcase(cur) == os.path.normcase(old):
        return True
    if not os.path.exists(cur) or os.path.exists(old):
        return os.path.exists(old)
    try:
        os.makedirs(os.path.dirname(old), exist_ok=True)
        shutil.move(cur, old)
        for ext in (".xmp", ".XMP"):
            if os.path.exists(cur + ext) and not os.path.exists(old + ext):
                shutil.move(cur + ext, old + ext)
        return True
    except OSError as exc:
        log.warning("Undo could not move %s back: %s", cur, exc)
        return False


def undo_last():
    """Reverse the most recent change. Returns (ok, message)."""
    session = SessionLocal()
    try:
        act = (session.query(UndoAction).filter(UndoAction.undone == 0)
               .order_by(UndoAction.id.desc()).first())
        if not act:
            return False, "Nothing to undo."
        p = json.loads(act.payload)
        media = [{k: _de(v) for k, v in r.items()} for r in p.get("media", [])]
        ids = [r["id"] for r in media]
        restored = recreated = not_moved = 0

        for r in p.get("roots", []):
            root = session.get(LibraryRoot, r["id"])
            if root:
                root.path = r["path"]
            else:
                session.add(LibraryRoot(**{k: _de(v) for k, v in r.items()}))
        session.flush()

        for r in media:
            cur = session.get(Media, r["id"])
            if p.get("moves_files") and cur and not _move_back(cur.filepath, r["filepath"]):
                r = dict(r, filepath=cur.filepath, filename=cur.filename, rel_path=cur.rel_path,
                         root_id=cur.root_id)
                not_moved += 1
            if cur:
                for k, v in r.items():
                    setattr(cur, k, v)
                restored += 1
            elif not session.query(Media.id).filter(Media.filepath == r["filepath"]).first():
                session.add(Media(**r))
                recreated += 1
        session.flush()

        live_ids = {i for (i,) in session.query(Media.id).filter(Media.id.in_(ids))} if ids else set()
        for part in _chunks(ids):
            session.query(FaceLink).filter(FaceLink.media_id.in_(part)).delete(synchronize_session=False)
            session.query(AlbumMedia).filter(AlbumMedia.media_id.in_(part)).delete(synchronize_session=False)
        session.flush()
        for r in p.get("faces", []):
            if r["media_id"] in live_ids:
                session.add(FaceLink(**r))

        album_ids = [a["id"] for a in p.get("albums", [])]
        for r in p.get("albums", []):
            alb = session.get(Album, r["id"])
            r = {k: _de(v) for k, v in r.items()}
            if alb:
                for k, v in r.items():
                    setattr(alb, k, v)
            elif not session.query(Album.id).filter(Album.name == r["name"]).first():
                session.add(Album(**r))
        session.flush()
        if album_ids:
            session.query(AlbumMedia).filter(AlbumMedia.album_id.in_(album_ids)).delete(synchronize_session=False)
        existing_albums = {i for (i,) in session.query(Album.id)}
        seen = set()
        for r in p.get("links", []) + p.get("album_links", []):
            key = (r["album_id"], r["media_id"])
            if key in seen or r["album_id"] not in existing_albums:
                continue
            if r["media_id"] in live_ids or session.get(Media, r["media_id"]):
                seen.add(key)
                session.add(AlbumMedia(album_id=r["album_id"], media_id=r["media_id"]))

        if p.get("created_album"):
            alb = session.query(Album).filter(Album.name == p["created_album"]).first()
            if alb and not session.query(AlbumMedia.id).filter(AlbumMedia.album_id == alb.id).first():
                session.delete(alb)

        act.undone = 1
        session.commit()
        label = act.label
        aid = act.id
    except Exception as exc:
        session.rollback()
        log.error("Undo failed: %s", exc)
        return False, f"Undo failed: {exc}"
    finally:
        session.close()

    saved = os.path.join(UNDO_DIR, str(aid))
    if os.path.isdir(saved):
        for f in os.listdir(saved):
            dst = os.path.join(CACHE_DIR, f)
            if not os.path.exists(dst):
                try:
                    shutil.copy2(os.path.join(saved, f), dst)
                except OSError:
                    pass
        shutil.rmtree(saved, ignore_errors=True)

    msg = f"Undid “{label}”."
    if recreated:
        msg += f" {recreated:,} items are back in the library."
    if recreated and "Recycle Bin" in label:
        msg += " Restore the files themselves from the Recycle Bin."
    if not_moved:
        msg += f" {not_moved:,} files could not be moved back and keep their new name."
    log.info(msg)
    return True, msg
