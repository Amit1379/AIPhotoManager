"""
library_roots.py — top-level library folders and relative paths.

Every photo is stored as <library folder> + <relative path>. When a folder is
moved, renamed or a drive changes letter, the library is fixed in one step by
updating the folder's location (`relocate`) instead of thousands of paths.

`Media.filepath` stays the absolute path (everything else reads it); a
before_flush hook keeps root_id / rel_path in step with it automatically, so
no code path can forget to update them.
"""

import os
from datetime import datetime

from sqlalchemy import event, inspect as sa_inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app_logger import get_logger
from database import Media, LibraryRoot, SessionLocal

log = get_logger(__name__)

# Home-folder parents: group by C:\Users\<name>\<folder> instead of C:\Users.
_HOME_PARENTS = {"users", "home", "documents and settings"}


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _is_abs(p: str) -> bool:
    return bool(p) and os.path.isabs(p) and (os.name != "nt" or bool(os.path.splitdrive(p)[0]))


def _contains(parent: str, child: str) -> bool:
    p, c = _norm(parent), _norm(child)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def _deepest_root(roots, path):
    """roots: iterable of (id, path). Returns (id, path) of the deepest root containing path."""
    best = None
    for rid, rpath in roots:
        if _contains(rpath, path) and (best is None or len(rpath) > len(best[1])):
            best = (rid, rpath)
    return best


# ── Keep root_id / rel_path in step with filepath ─────────────────────
@event.listens_for(Session, "before_flush")
def _sync_relative_paths(session, _ctx, _instances):
    changed = [o for o in list(session.new) + list(session.dirty)
               if isinstance(o, Media) and o.filepath
               and (o in session.new or sa_inspect(o).attrs.filepath.history.has_changes())]
    if not changed:
        return
    with session.no_autoflush:
        roots = [tuple(r) for r in session.execute(select(LibraryRoot.id, LibraryRoot.path))]
    for m in changed:
        hit = _deepest_root(roots, m.filepath) if _is_abs(m.filepath) else None
        if hit:
            m.root_id, m.rel_path = hit[0], os.path.relpath(m.filepath, hit[1])
        else:
            m.root_id, m.rel_path = None, None


# ── Creating / nesting folders ────────────────────────────────────────
def ensure_root(folder: str) -> int:
    """
    Make `folder` part of a library folder and return that folder's id.
    - inside an existing library folder → that folder is used;
    - contains existing library folders → they merge into this one;
    - otherwise a new library folder is added.
    Photos not yet in any folder but stored under it are adopted.
    """
    folder = os.path.realpath(os.path.abspath(folder))
    s = SessionLocal()
    try:
        roots = [(r.id, r.path) for r in s.query(LibraryRoot)]
        hit = _deepest_root(roots, folder)
        if hit:
            root_id, root_path = hit
        else:
            root = LibraryRoot(path=folder, added_at=datetime.now())
            s.add(root)
            s.flush()
            root_id, root_path = root.id, folder
            children = [rid for rid, rpath in roots if _contains(folder, rpath)]
            if children:
                for m in s.query(Media).filter(Media.root_id.in_(children)):
                    m.root_id, m.rel_path = root_id, os.path.relpath(m.filepath, folder)
                s.query(LibraryRoot).filter(LibraryRoot.id.in_(children)).delete(synchronize_session=False)
                log.info("Merged %d library folders into %s", len(children), folder)
            else:
                log.info("Added library folder %s", folder)
        _adopt(s, root_id, root_path)
        s.commit()
        return root_id
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def _adopt(s, root_id, root_path):
    n = 0
    for m in s.query(Media).filter(Media.root_id.is_(None)):
        if _is_abs(m.filepath) and _contains(root_path, m.filepath):
            m.root_id, m.rel_path = root_id, os.path.relpath(m.filepath, root_path)
            n += 1
    if n:
        log.info("Adopted %d items into %s", n, root_path)


def _guess_root(dirs):
    """Common folder for a group of directories (used to migrate old libraries)."""
    try:
        return os.path.commonpath(dirs)
    except ValueError:
        return None


def assign_unrooted() -> int:
    """
    One-off migration for libraries created before library folders existed:
    group photos without a folder by drive + top folder (or by user home
    folder) and create a library folder at their common parent.
    """
    s = SessionLocal()
    try:
        unrooted = [fp for (fp,) in s.query(Media.filepath).filter(Media.root_id.is_(None))]
    finally:
        s.close()
    unrooted = [p for p in unrooted if _is_abs(p)]
    if not unrooted:
        return 0
    groups = {}
    for p in unrooted:
        d = os.path.dirname(p)
        drive, rest = os.path.splitdrive(d)
        parts = [x for x in rest.replace("\\", "/").split("/") if x]
        depth = 3 if parts and parts[0].lower() in _HOME_PARENTS else 1
        key = _norm(os.path.join(drive + os.sep, *parts[:depth])) if parts else _norm(drive + os.sep)
        groups.setdefault(key, []).append(d)
    created = 0
    for dirs in groups.values():
        root = _guess_root(dirs)
        if root:
            ensure_root(root)
            created += 1
    log.info("Library folders assigned for %d unrooted items (%d groups).", len(unrooted), created)
    return created


# ── Status and relocation ─────────────────────────────────────────────
def summary() -> list:
    """[{id, path, count, online}] for every library folder."""
    from sqlalchemy import func
    s = SessionLocal()
    try:
        counts = dict(s.query(Media.root_id, func.count(Media.id)).group_by(Media.root_id).all())
        out = [{"id": r.id, "path": r.path, "count": counts.get(r.id, 0), "online": os.path.isdir(r.path)}
               for r in s.query(LibraryRoot).order_by(LibraryRoot.path)]
        unrooted = counts.get(None, 0)
        if unrooted:
            out.append({"id": None, "path": "(not in a library folder)", "count": unrooted, "online": None})
        return out
    finally:
        s.close()


def relocate(root_id: int, new_path: str, apply: bool = False) -> dict:
    """
    Point a library folder at its new location. With apply=False only reports
    how many of its files exist there. Nothing on disk is changed.
    """
    new_path = os.path.realpath(os.path.abspath(new_path or ""))
    if not os.path.isdir(new_path):
        return {"error": f"Folder not found: {new_path}"}
    s = SessionLocal()
    try:
        root = s.get(LibraryRoot, root_id)
        if not root:
            return {"error": "That library folder no longer exists."}
        for other in s.query(LibraryRoot).filter(LibraryRoot.id != root_id):
            if _contains(other.path, new_path) or _contains(new_path, other.path):
                return {"error": f"That location overlaps another library folder: {other.path}"}
        rels = [r for (r,) in s.query(Media.rel_path).filter(Media.root_id == root_id)]
        found = sum(1 for r in rels if r and os.path.exists(os.path.join(new_path, r)))
        still_there = sum(1 for r in rels if r and os.path.exists(os.path.join(root.path, r)))
        res = {"total": len(rels), "found": found, "still_there": still_there,
               "old": root.path, "new": new_path, "applied": False}
        if still_there > found:
            # Repointing would break more files than it fixes.
            res["error"] = (f"{still_there:,} files are still at the current location but only {found:,} "
                            "at the new one. Use 'Reconnect moved files' for files that were moved "
                            "individually.")
            return res
        if apply:
            prefix = new_path.rstrip("\\/") + os.sep
            try:
                s.execute(text("UPDATE media SET filepath = :p || rel_path WHERE root_id = :rid"),
                          {"p": prefix, "rid": root_id})
                root.path = new_path
                s.commit()
            except IntegrityError:
                s.rollback()
                return {**res, "error": "Some files at the new location are already in the library "
                                        "under another folder."}
            res["applied"] = True
            log.info("Relocated library folder %s -> %s (%d/%d files present)",
                     res["old"], new_path, found, len(rels))
        return res
    finally:
        s.close()
