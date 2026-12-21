"""
library_ops.py — Operations on an existing library: health checks, reconnecting
moved files, date fixes, renaming, removing, duplicates, smart albums and
exports. Split out of scanner.py (which handles importing); scanner re-exports
these names so `scanner.<name>` keeps working.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np
from sqlalchemy import func as _sa_func

import extractors as sorter
import scanner as _sc
from app_logger import get_logger
from config import DATA_DIR, IO_WORKERS, SKIP_DIR_NAMES, VIDEO_EXTENSIONS
from database import Media, FaceLink, SemanticEmbedding, SessionLocal
from scanner import (thumb_path_for, create_thumbnail, safe_dest_path, _sidecars_for, _safe_folder_name,
                     validate_path, _ensure_dir)

func_count = _sa_func.count
log = get_logger(__name__)
_CACHE_DIR = os.path.join(DATA_DIR, ".cache")


# ── Maintenance helpers ───────────────────────────────────────────────

def check_library_health(progress_callback=None):
    """
    Verify that every filepath stored in the DB still exists on disk.
    Returns a list of dicts: {id, filename, filepath} for every missing file.
    """
    session = SessionLocal()
    try:
        all_media = session.query(Media.id, Media.filename, Media.filepath).all()
        total = len(all_media)
        missing = []
        for i, (mid, fname, fpath) in enumerate(all_media):
            if progress_callback and i % 200 == 0:
                progress_callback(i / max(total, 1), f"Checking {i+1}/{total}…")
            if not os.path.exists(fpath):
                missing.append({"id": mid, "filename": fname, "filepath": fpath})
        log.info("Health check: %d/%d files missing.", len(missing), total)
        return missing
    finally:
        session.close()


def suggest_missing_root(missing_paths) -> str:
    """The folder most missing files have in common — what probably moved."""
    paths = [p for p in missing_paths if p and os.path.isabs(p)]
    if not paths:
        return ""
    from collections import Counter
    drives = Counter(os.path.splitdrive(p)[0].lower() for p in paths)
    drive = drives.most_common(1)[0][0]
    same = [p for p in paths if os.path.splitdrive(p)[0].lower() == drive]
    try:
        root = os.path.commonpath(same)
    except ValueError:
        return ""
    # A file path itself is not a folder: go up one level.
    return os.path.dirname(root) if len(same) == 1 else root


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def relink_missing(old_root: str, new_root: str, apply: bool = False, progress_callback=None) -> dict:
    """
    Reconnect library items whose files were moved (Lightroom: "Find Missing Folder").

    1. Same layout: <old_root>/sub/x.jpg  ->  <new_root>/sub/x.jpg
    2. Otherwise search <new_root> recursively for a file with the same name and
       size (and the same content hash when several candidates match).
    Files already linked to another library item are never reused.
    With apply=False nothing is changed — returns what would happen.
    """
    new_root = os.path.realpath(os.path.abspath(new_root))
    if not os.path.isdir(new_root):
        return {"error": f"Folder not found: {new_root}"}
    old_root_n = _norm(old_root) if old_root else ""

    session = SessionLocal()
    try:
        rows = session.query(Media.id, Media.filepath, Media.filename,
                             Media.filesize_bytes, Media.content_hash).all()
        taken = {_norm(r.filepath) for r in rows if r.filepath and os.path.exists(r.filepath)}
        missing = [r for r in rows if not (r.filepath and os.path.exists(r.filepath))]
        total = len(missing)
        matches, ambiguous = {}, 0

        # 1 — same relative layout
        for r in missing:
            fp_n = _norm(r.filepath or "")
            if old_root_n and (fp_n == old_root_n or fp_n.startswith(old_root_n + os.sep)):
                cand = os.path.join(new_root, os.path.relpath(r.filepath, old_root))
                if os.path.isfile(cand) and _norm(cand) not in taken:
                    matches[r.id] = cand
                    taken.add(_norm(cand))
        by_path = len(matches)

        # 2 — search by name + size (+ hash)
        rest = [r for r in missing if r.id not in matches]
        if rest:
            index = {}
            n = 0
            for dirpath, dirnames, files in os.walk(new_root):
                dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIR_NAMES]
                for f in files:
                    full = os.path.join(dirpath, f)
                    index.setdefault(f.lower(), []).append(full)
                    n += 1
                    if progress_callback and n % 2000 == 0:
                        progress_callback(0.5, f"Scanning new folder… {n:,} files")
            for i, r in enumerate(rest):
                if progress_callback and i % 200 == 0:
                    progress_callback(0.5 + 0.5 * i / max(len(rest), 1), f"Matching {i + 1}/{len(rest)}…")
                cands = [c for c in index.get((r.filename or "").lower(), []) if _norm(c) not in taken]
                if r.filesize_bytes:
                    cands = [c for c in cands if _safe_size(c) == r.filesize_bytes]
                if len(cands) > 1 and r.content_hash:
                    cands = [c for c in cands if sorter.file_sha256(c) == r.content_hash]
                if len(cands) == 1:
                    matches[r.id] = cands[0]
                    taken.add(_norm(cands[0]))
                elif len(cands) > 1:
                    ambiguous += 1

        if apply and matches:
            for m in session.query(Media).filter(Media.id.in_(list(matches))):
                m.filepath = matches[m.id]
                m.filename = os.path.basename(m.filepath)
            session.commit()
            import library_roots
            library_roots.ensure_root(new_root)   # reconnected files join a library folder
            log.info("Relinked %d of %d missing items to %s", len(matches), total, new_root)

        sample_ids = list(matches)[:5]
        by_id = {r.id: r.filepath for r in missing}
        return {
            "missing": total, "matched": len(matches), "by_path": by_path,
            "by_search": len(matches) - by_path, "ambiguous": ambiguous,
            "still_missing": total - len(matches), "applied": bool(apply and matches),
            "samples": [(by_id[i], matches[i]) for i in sample_ids],
        }
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def shift_dates(media_ids, delta) -> int:
    """Shift capture times by a timedelta (wrong camera clock / time zone).
    Items without a date are left alone. Returns how many changed."""
    session = SessionLocal()
    try:
        n = 0
        for m in session.query(Media).filter(Media.id.in_(list(media_ids)), Media.date_taken.isnot(None)):
            m.date_taken = m.date_taken + delta
            n += 1
        session.commit()
        log.info("Shifted dates of %d items by %s", n, delta)
        return n
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


RENAME_TOKENS = "{date} {time} {name} {n} {place} {camera}"


def _render_name(template, m, n):
    dt = m.date_taken
    fields = {
        "date": dt.strftime("%Y-%m-%d") if dt else "undated",
        "time": dt.strftime("%H%M%S") if dt else "000000",
        "name": os.path.splitext(m.filename or "")[0],
        "n": f"{n:04d}",
        "place": (m.location_str or "").split("_")[0] if m.location_str not in (None, "", "Unknown_Location") else "",
        "camera": m.camera_model or "",
    }
    out = template
    for k, v in fields.items():
        out = out.replace("{" + k + "}", v)
    out = _safe_folder_name(out).replace(" ", "_").strip("_-") or fields["name"]
    return out[:150]


def rename_by_template(media_ids, template: str, apply: bool = False) -> dict:
    """
    Rename files from a template, e.g. "{date}_{time}_{name}".
    Tokens: {date} {time} {name} {n} {place} {camera}. The extension is kept,
    names never overwrite existing files (a _2, _3 … suffix is added), XMP
    sidecars are renamed alongside, and the library is updated.
    With apply=False nothing changes — returns the planned renames.
    """
    if not template or not template.strip():
        return {"error": "Enter a name pattern."}
    session = SessionLocal()
    try:
        items = (session.query(Media).filter(Media.id.in_(list(media_ids)))
                 .order_by(Media.date_taken.is_(None), Media.date_taken, Media.id).all())
        plan, skipped, claimed = [], 0, set()
        for i, m in enumerate(items, start=1):
            if not (m.filepath and os.path.exists(m.filepath)):
                skipped += 1
                continue
            folder, old_name = os.path.split(m.filepath)
            ext = os.path.splitext(old_name)[1]
            new_name = _render_name(template.strip(), m, i) + ext
            if new_name.lower() == old_name.lower():
                continue
            dest = os.path.join(folder, new_name)
            stem, counter = os.path.splitext(new_name)[0], 2
            while os.path.exists(dest) or _norm(dest) in claimed:
                dest = os.path.join(folder, f"{stem}_{counter}{ext}")
                counter += 1
            claimed.add(_norm(dest))
            plan.append((m.id, m.filepath, dest))

        renamed = failed = 0
        if apply:
            by_id = {m.id: m for m in items}
            for mid, old, new in plan:
                try:
                    sidecars = []
                    seen = set()
                    for sc in _sidecars_for(old):
                        if _norm(sc) in seen:
                            continue
                        seen.add(_norm(sc))
                        new_sc = (new + ".xmp") if sc.lower().endswith(os.path.basename(old).lower() + ".xmp") \
                            else os.path.splitext(new)[0] + os.path.splitext(sc)[1]
                        sidecars.append((sc, new_sc))
                    os.rename(old, new)
                    for sc, new_sc in sidecars:
                        if not os.path.exists(new_sc):
                            os.rename(sc, new_sc)
                    by_id[mid].filepath = new
                    by_id[mid].filename = os.path.basename(new)
                    session.commit()
                    renamed += 1
                except OSError as exc:
                    session.rollback()
                    failed += 1
                    log.warning("Rename failed %s -> %s: %s", old, new, exc)
            log.info("Renamed %d files (%d failed, %d unavailable)", renamed, failed, skipped)
        return {"plan": [(os.path.basename(o), os.path.basename(n)) for _, o, n in plan],
                "renamed": renamed, "failed": failed, "skipped": skipped}
    finally:
        session.close()


def _remove_thumbs(media_ids):
    for mid in media_ids:
        try:
            os.remove(thumb_path_for(mid))
        except OSError:
            pass


def purge_missing_records(media_ids: list):
    """Remove DB records (and related face/embedding/album rows) for the given media IDs."""
    if not media_ids:
        return 0
    session = SessionLocal()
    try:
        deleted = 0
        for i in range(0, len(media_ids), 500):
            chunk = media_ids[i:i + 500]
            deleted += session.query(Media).filter(Media.id.in_(chunk)).delete(synchronize_session=False)
        session.commit()
        _remove_thumbs(media_ids)
        log.info("Purged %d missing-file records from DB.", deleted)
        return deleted
    except Exception as exc:
        session.rollback()
        log.error("purge_missing_records failed: %s", exc)
        return 0
    finally:
        session.close()


def rebuild_all_thumbnails(progress_callback=None):
    """Regenerate thumbnails for every media record in the DB (overwrites)."""
    _ensure_dir(_CACHE_DIR)
    session = SessionLocal()
    try:
        all_media = session.query(Media.id, Media.filepath, Media.media_type).all()
    finally:
        session.close()
    total = len(all_media)
    valid = {f"thumb_{mid}.jpg" for mid, _, _ in all_media}
    # Drop thumbnails of records that no longer exist.
    for name in os.listdir(_CACHE_DIR):
        if name.startswith("thumb_") and name not in valid:
            try:
                os.remove(os.path.join(_CACHE_DIR, name))
            except OSError:
                pass
    # A preview whose original is missing is the only copy left: keep it untouched.
    all_media = [r for r in all_media if r[1] and os.path.exists(r[1])]
    rebuild_all_thumbnails.skipped = total - len(all_media)
    total = len(all_media)
    done = ok = 0
    with ThreadPoolExecutor(max_workers=IO_WORKERS) as pool:
        futures = [pool.submit(create_thumbnail, fpath, mtype, mid, None, True)
                   for mid, fpath, mtype in all_media]
        for fut in futures:
            try:
                if fut.result():
                    ok += 1
            except Exception as exc:
                log.debug("Thumbnail rebuild failed: %s", exc)
            done += 1
            if progress_callback and done % 50 == 0:
                progress_callback(done / max(total, 1), f"Rebuilt {done}/{total} thumbnails…")
    log.info("Thumbnail rebuild complete: %d/%d succeeded.", ok, total)
    return ok


def cleanup_orphaned_records():
    """
    Remove SemanticEmbedding and FaceLink rows whose parent Media no longer
    exists (including rows with a NULL media_id). Returns (emb, faces) removed.
    """
    from database import AlbumMedia
    session = SessionLocal()
    try:
        media_ids = session.query(Media.id)
        emb_del = (
            session.query(SemanticEmbedding)
            .filter(SemanticEmbedding.media_id.is_(None) | ~SemanticEmbedding.media_id.in_(media_ids))
            .delete(synchronize_session=False)
        )
        face_del = (
            session.query(FaceLink)
            .filter(FaceLink.media_id.is_(None) | ~FaceLink.media_id.in_(media_ids))
            .delete(synchronize_session=False)
        )
        session.query(AlbumMedia).filter(
            AlbumMedia.media_id.is_(None) | ~AlbumMedia.media_id.in_(media_ids)
        ).delete(synchronize_session=False)
        session.commit()
        log.info("Orphan cleanup: %d embeddings, %d face links removed.", emb_del, face_del)
        return emb_del, face_del
    except Exception as exc:
        session.rollback()
        log.error("cleanup_orphaned_records failed: %s", exc)
        return 0, 0
    finally:
        session.close()


def merge_person_labels(source_label: str, target_label: str):
    """Rename all FaceLink rows with source_label to target_label (merge two people)."""
    source_label = (source_label or "").strip()
    target_label = (target_label or "").strip()
    if not source_label or not target_label or source_label == target_label:
        return 0
    session = SessionLocal()
    try:
        updated = (
            session.query(FaceLink)
            .filter(FaceLink.person_label == source_label)
            .update({FaceLink.person_label: target_label}, synchronize_session=False)
        )
        session.commit()
        log.info("Merged '%s' → '%s': %d face links updated.", source_label, target_label, updated)
        return updated
    except Exception as exc:
        session.rollback()
        log.error("merge_person_labels failed: %s", exc)
        return 0
    finally:
        session.close()


def _popcount64(x: np.ndarray) -> np.ndarray:
    """Vectorised popcount for uint64 arrays."""
    x = x - ((x >> np.uint64(1)) & np.uint64(0x5555555555555555))
    x = (x & np.uint64(0x3333333333333333)) + ((x >> np.uint64(2)) & np.uint64(0x3333333333333333))
    x = (x + (x >> np.uint64(4))) & np.uint64(0x0F0F0F0F0F0F0F0F)
    return ((x * np.uint64(0x0101010101010101)) >> np.uint64(56)).astype(np.uint8)


def find_duplicate_groups(threshold: int = None):
    """
    Find groups of near-duplicate photos using pHash hamming distance.

    Vectorised (numpy XOR + popcount) and grouped with union-find so the
    result is the same regardless of row order. Exact byte-identical copies
    always group together, even without a pHash.
    Returns a list of groups; each group is a list of dicts with media info,
    best candidate to keep first (highest resolution, then largest file).
    """
    from config import DUPLICATE_PHASH_THRESHOLD
    if threshold is None:
        threshold = DUPLICATE_PHASH_THRESHOLD

    session = SessionLocal()
    try:
        rows = session.query(
            Media.id, Media.filename, Media.filepath, Media.phash, Media.content_hash,
            Media.filesize_bytes, Media.date_taken, Media.width, Media.height, Media.rating,
        ).filter(Media.media_type == 'photo').all()
    finally:
        session.close()

    n = len(rows)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    # Exact duplicates by content hash
    by_hash = {}
    for i, r in enumerate(rows):
        if r.content_hash:
            if r.content_hash in by_hash:
                union(by_hash[r.content_hash], i)
            else:
                by_hash[r.content_hash] = i

    # Near duplicates by pHash
    idx, vals = [], []
    for i, r in enumerate(rows):
        if r.phash:
            try:
                vals.append(int(r.phash, 16))
                idx.append(i)
            except ValueError:
                continue
    if vals:
        h = np.asarray(vals, dtype=np.uint64)
        block = 2048
        for start in range(0, len(h), block):
            part = h[start:start + block]
            dist = _popcount64(part[:, None] ^ h[None, :])
            ii, jj = np.nonzero(dist <= threshold)
            for a, b in zip(ii, jj):
                a_g = start + int(a)
                if a_g < b:
                    union(idx[a_g], idx[int(b)])

    clusters = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)

    groups = []
    for members in clusters.values():
        if len(members) < 2:
            continue
        items = [{
            "id": rows[i].id,
            "filename": rows[i].filename,
            "filepath": rows[i].filepath,
            "size": rows[i].filesize_bytes or 0,
            "date": rows[i].date_taken,
            "pixels": (rows[i].width or 0) * (rows[i].height or 0),
            "rating": rows[i].rating or 0,
            "exact": bool(rows[i].content_hash) and sum(
                1 for j in members if rows[j].content_hash == rows[i].content_hash) > 1,
        } for i in members]
        items.sort(key=lambda d: (d["rating"], d["pixels"], d["size"]), reverse=True)
        groups.append(items)
    groups.sort(key=len, reverse=True)
    log.info("Duplicate scan: %d groups found (threshold=%d).", len(groups), threshold)
    return groups


def delete_media_record(media_id: int, delete_file: bool = False) -> bool:
    """
    Remove a Media record (and related rows) from the library.
    With delete_file=True the file and its sidecar go to the Recycle Bin /
    app trash — they are never permanently deleted.
    """
    session = SessionLocal()
    try:
        media = session.get(Media, media_id)
        if not media:
            return False
        fpath = media.filepath
        if delete_file and os.path.exists(fpath):
            if not _sc.send_to_trash(fpath):
                return False   # keep the record if the file couldn't be trashed
            for sc in _sidecars_for(fpath):
                _sc.send_to_trash(sc)
        session.delete(media)
        session.commit()
        _remove_thumbs([media_id])
        log.info("Deleted media_id=%d  file_trashed=%s", media_id, delete_file)
        return True
    except Exception as exc:
        session.rollback()
        log.error("delete_media_record failed id=%d: %s", media_id, exc)
        return False
    finally:
        session.close()


def create_smart_albums(progress_callback=None) -> dict:
    """
    Auto-generate two album types:
      • Event albums  — photos clustered by time proximity + location
      • Person albums — one album per person with >= ALBUM_PERSON_MIN appearances
    Re-running is idempotent: event albums are regenerated, person albums are
    synced. Custom (user-made) albums are never touched.
    Returns {"event": N, "person": M} counts of albums now present.
    """
    from config import ALBUM_MIN_PHOTOS, ALBUM_EVENT_GAP_DAYS, ALBUM_PERSON_MIN
    from database import Album, AlbumMedia

    session = SessionLocal()
    try:
        # ── Person albums ─────────────────────────────────────────────
        if progress_callback:
            progress_callback(0.05, "Building person albums…")

        person_counts = (
            session.query(FaceLink.person_label, func_count(_sa_func.distinct(FaceLink.media_id)))
            .group_by(FaceLink.person_label)
            .having(func_count(_sa_func.distinct(FaceLink.media_id)) >= ALBUM_PERSON_MIN)
            .all()
        )
        person_albums = 0
        for label, _count in person_counts:
            if label == "Unknown":
                continue
            album_name = f"👤 {label}"
            album = session.query(Album).filter_by(name=album_name).first()
            if not album:
                album = Album(name=album_name, album_type='person',
                              description=f"All photos featuring {label}",
                              created_at=datetime.now())
                session.add(album)
                session.flush()
            person_albums += 1

            media_ids = {r[0] for r in
                         session.query(FaceLink.media_id).filter(FaceLink.person_label == label).distinct()}
            existing_ids = {r[0] for r in session.query(AlbumMedia.media_id).filter_by(album_id=album.id)}
            for mid in media_ids - existing_ids:
                session.add(AlbumMedia(album_id=album.id, media_id=mid))
            stale = existing_ids - media_ids
            if stale:
                session.query(AlbumMedia).filter(AlbumMedia.album_id == album.id,
                                                 AlbumMedia.media_id.in_(stale)).delete(synchronize_session=False)
        session.commit()

        # ── Event albums (regenerated from scratch) ───────────────────
        if progress_callback:
            progress_callback(0.3, "Building event albums…")
        session.query(Album).filter(Album.album_type == 'event').delete(synchronize_session=False)
        session.flush()

        photos = (
            session.query(Media)
            .filter(Media.media_type == 'photo', Media.date_taken.isnot(None))
            .order_by(Media.date_taken)
            .all()
        )

        import metadata as _md
        # A date guessed from a folder name ("2014-04") says nothing about the day,
        # so those photos can't be split into real events: group them by month.
        by_month = {}
        for p in [p for p in photos if _md.is_approximate(p)]:
            by_month.setdefault((p.date_taken.year, p.date_taken.month), []).append(p)
        photos = [p for p in photos if not _md.is_approximate(p)]

        events, current_event = [], []
        prev_date = prev_loc = None
        for photo in photos:
            dt = photo.date_taken
            loc = photo.location_str or "Unknown_Location"
            if prev_date is None:
                current_event.append(photo)
            else:
                gap_days = (dt - prev_date).total_seconds() / 86400
                loc_changed = (loc != prev_loc) and loc != "Unknown_Location" and prev_loc != "Unknown_Location"
                if gap_days > ALBUM_EVENT_GAP_DAYS or loc_changed:
                    if len(current_event) >= ALBUM_MIN_PHOTOS:
                        events.append(current_event)
                    current_event = [photo]
                else:
                    current_event.append(photo)
            prev_date = dt
            if loc != "Unknown_Location":
                prev_loc = loc
        if len(current_event) >= ALBUM_MIN_PHOTOS:
            events.append(current_event)
        month_events = {id(g) for g in by_month.values() if len(g) >= ALBUM_MIN_PHOTOS}
        events.extend(g for g in by_month.values() if id(g) in month_events)
        events.sort(key=lambda g: g[0].date_taken)

        used_names = {n for (n,) in session.query(Album.name)}
        for idx, event_photos in enumerate(events):
            if progress_callback and idx % 10 == 0:
                progress_callback(0.3 + 0.65 * idx / max(len(events), 1), f"Event album {idx+1}/{len(events)}…")
            first, last = event_photos[0], event_photos[-1]
            loc_str = next((p.location_str for p in event_photos
                            if p.location_str and p.location_str != "Unknown_Location"), None)
            city = loc_str.split("_")[0] if loc_str else None
            if id(event_photos) in month_events:
                when = first.date_taken.strftime("%b %Y")
            elif first.date_taken.date() == last.date_taken.date():
                when = first.date_taken.strftime("%d %b %Y")
            else:
                when = f"{first.date_taken.strftime('%d %b')} – {last.date_taken.strftime('%d %b %Y')}"
            base_name = f"📅 {city + ' — ' if city else ''}{when}"
            album_name, suffix = base_name, 2
            while album_name in used_names:
                album_name = f"{base_name} ({suffix})"
                suffix += 1
            used_names.add(album_name)

            album = Album(
                name=album_name, album_type='event',
                description=f"{len(event_photos)} photos",
                cover_media_id=max(event_photos, key=lambda p: (p.rating or 0, p.is_favorite or 0)).id,
                created_at=datetime.now(),
            )
            session.add(album)
            session.flush()
            session.add_all([AlbumMedia(album_id=album.id, media_id=p.id) for p in event_photos])

        session.commit()
        if progress_callback:
            progress_callback(1.0, "Albums ready.")
        log.info("Smart albums: %d event, %d person albums.", len(events), person_albums)
        return {"event": len(events), "person": person_albums}

    except Exception as exc:
        session.rollback()
        log.error("create_smart_albums failed: %s", exc)
        return {"event": 0, "person": 0, "error": str(exc)}
    finally:
        session.close()


def export_privacy_copies(media_ids: list, dest_dir: str, progress_callback=None) -> dict:
    """
    Export selected photos to dest_dir with all EXIF/GPS/XMP metadata stripped.

    Photos are re-encoded without metadata. Videos are *skipped* (their
    container metadata, including GPS, can't be stripped here) and counted in
    'videos_skipped'. A photo that fails to strip is never copied as-is.
    Returns {stripped, videos_skipped, failed, dest}.
    """
    dest_dir = validate_path(dest_dir, "Export folder")
    _ensure_dir(dest_dir)

    session = SessionLocal()
    try:
        rows = []
        for i in range(0, len(media_ids), 500):
            rows += session.query(Media.id, Media.filename, Media.filepath, Media.media_type).filter(
                Media.id.in_(media_ids[i:i + 500])).all()
    finally:
        session.close()

    stripped = videos_skipped = failed = 0
    total = len(rows) or 1
    for i, row in enumerate(rows):
        if row.media_type == 'video' or os.path.splitext(row.filepath)[1].lower() in VIDEO_EXTENSIONS:
            videos_skipped += 1
        elif not os.path.exists(row.filepath):
            failed += 1
        else:
            out_path = safe_dest_path(dest_dir, row.filename)
            try:
                if sorter.strip_metadata_copy(row.filepath, out_path):
                    stripped += 1
                else:
                    failed += 1
            except Exception as exc:
                log.error("Privacy export failed for %s: %s", row.filepath, exc)
                failed += 1
        if progress_callback:
            progress_callback((i + 1) / total, f"Exported {i + 1}/{len(rows)}…")

    log.info("Privacy export: %d stripped, %d videos skipped, %d failed → %s",
             stripped, videos_skipped, failed, dest_dir)
    return {"stripped": stripped, "videos_skipped": videos_skipped,
            "videos_copied": 0, "failed": failed, "dest": dest_dir}


def export_album_zip(media_ids: list, zip_path: str, strip_metadata: bool = False) -> dict:
    """Export the given items into a ZIP archive (optionally metadata-stripped)."""
    import tempfile
    import zipfile
    session = SessionLocal()
    try:
        rows = session.query(Media.filename, Media.filepath, Media.media_type).filter(
            Media.id.in_(media_ids)).all()
    finally:
        session.close()
    added = failed = 0
    used = set()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for fname, fpath, mtype in rows:
            if not os.path.exists(fpath):
                failed += 1
                continue
            arc = fname
            n = 2
            while arc.lower() in used:
                stem, ext = os.path.splitext(fname)
                arc = f"{stem}_{n}{ext}"
                n += 1
            used.add(arc.lower())
            try:
                if strip_metadata:
                    if mtype == 'video':
                        failed += 1
                        continue
                    with tempfile.TemporaryDirectory() as td:
                        tmp = os.path.join(td, arc)
                        if not sorter.strip_metadata_copy(fpath, tmp):
                            failed += 1
                            continue
                        written = [os.path.join(td, f) for f in os.listdir(td)][0]
                        zf.write(written, os.path.basename(written))
                else:
                    zf.write(fpath, arc)
                added += 1
            except Exception as exc:
                log.error("ZIP export failed for %s: %s", fpath, exc)
                failed += 1
    return {"added": added, "failed": failed, "path": zip_path}
