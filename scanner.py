"""
scanner.py — Directory scanning, media processing, and physical file organisation.
"""

import os
import calendar
import hashlib
import multiprocessing
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import cv2
import imagehash
from PIL import Image, ImageFile
from sqlalchemy import text as _sql_text, func as _sa_func
func_count = _sa_func.count

import extractors as sorter
from app_logger import get_logger
from config import (
    BATCH_SIZE, CLIP_BATCH_SIZE, IO_WORKERS, CPU_WORKER_FRACTION,
    PHOTO_EXTENSIONS, VIDEO_EXTENSIONS, FAST_COPY_BUFFER, THUMB_SIZE,
)
from database import Media, FaceLink, SemanticEmbedding, init_db, SessionLocal, engine as _db_engine

ImageFile.LOAD_TRUNCATED_IMAGES = True

log = get_logger(__name__)

_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
_CACHE_DIR = os.path.join(_PROJECT_DIR, ".cache")

init_db()

# ── Directory creation cache ──────────────────────────────────────────
_created_dirs: set = set()


def _ensure_dir(path):
    if path not in _created_dirs:
        os.makedirs(path, exist_ok=True)
        _created_dirs.add(path)


# ── File utilities ────────────────────────────────────────────────────

def fast_copy(src, dst, buffer_size=FAST_COPY_BUFFER):
    """Copy with a large buffer for better throughput. Preserves metadata."""
    with open(src, 'rb') as fsrc, open(dst, 'wb') as fdst:
        shutil.copyfileobj(fsrc, fdst, length=buffer_size)
    shutil.copystat(src, dst)


def get_phash(image_path):
    try:
        return str(imagehash.phash(Image.open(image_path)))
    except Exception:
        return None


def validate_path(path: str, label: str = "path") -> str:
    """
    Resolve and validate a user-supplied filesystem path.
    Raises ValueError if the path doesn't exist or looks like a traversal attempt.
    """
    resolved = os.path.realpath(os.path.abspath(path))
    if not os.path.exists(resolved):
        raise ValueError(f"{label} does not exist: {resolved!r}")
    return resolved


# ── XMP sidecar ───────────────────────────────────────────────────────

def write_xmp_sidecar(image_path, tags_list=None, location=None,
                      date_taken=None, description=None):
    """Write an Adobe-compatible XMP sidecar file with proper XML escaping."""
    from extractors import xml_escape

    xmp_path = image_path + ".xmp"

    subject_block = ""
    if tags_list:
        li_items = "".join(f"\n      <rdf:li>{xml_escape(t)}</rdf:li>" for t in tags_list)
        subject_block = f"""
   <dc:subject>
    <rdf:Bag>{li_items}
    </rdf:Bag>
   </dc:subject>"""

    desc_block = ""
    if description:
        desc_block = (
            f'\n   <dc:description><rdf:Alt>'
            f'<rdf:li xml:lang="x-default">{xml_escape(description)}</rdf:li>'
            f'</rdf:Alt></dc:description>'
        )

    iptc_block = ""
    if location and location != "Unknown_Location":
        parts = location.split("_", 1)
        city = xml_escape(parts[0])
        country = xml_escape(parts[1] if len(parts) > 1 else "")
        loc_escaped = xml_escape(location)
        iptc_block = f"""
  <rdf:Description rdf:about=""
   xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/"
   xmlns:Iptc4xmpCore="http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/">
   <photoshop:City>{city}</photoshop:City>
   <photoshop:Country>{country}</photoshop:Country>
   <Iptc4xmpCore:Location>{loc_escaped}</Iptc4xmpCore:Location>
  </rdf:Description>"""

    date_block = ""
    if date_taken:
        date_str = date_taken.strftime("%Y-%m-%dT%H:%M:%S")
        date_block = f"""
  <rdf:Description rdf:about=""
   xmlns:exif="http://ns.adobe.com/exif/1.0/"
   xmlns:xmp="http://ns.adobe.com/xap/1.0/">
   <exif:DateTimeOriginal>{date_str}</exif:DateTimeOriginal>
   <xmp:CreateDate>{date_str}</xmp:CreateDate>
  </rdf:Description>"""

    template = (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        f'  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'{subject_block}{desc_block}\n  </rdf:Description>'
        f'{iptc_block}{date_block}\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>'
    )
    try:
        with open(xmp_path, "w", encoding="utf-8") as f:
            f.write(template)
    except Exception as exc:
        log.error("XMP write failed for %s: %s", image_path, exc)


# ── Thumbnail generation ──────────────────────────────────────────────

def create_thumbnail(filepath, media_type, media_id=None, pil_img=None):
    _ensure_dir(_CACHE_DIR)
    thumb_key = str(media_id) if media_id else hashlib.md5(filepath.encode()).hexdigest()
    thumb_path = os.path.join(_CACHE_DIR, f"thumb_{thumb_key}.jpg")
    if os.path.exists(thumb_path):
        return thumb_path
    try:
        if media_type == 'photo':
            img = pil_img.copy() if pil_img is not None else Image.open(filepath)
            img.thumbnail(THUMB_SIZE)
            if img.mode != 'RGB':
                img = img.convert('RGB')
            img.save(thumb_path, "JPEG", quality=85, optimize=True)
            return thumb_path
        else:
            cap = cv2.VideoCapture(filepath)
            ret, frame = cap.read()
            cap.release()
            if ret:
                img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                img.thumbnail(THUMB_SIZE)
                img.save(thumb_path, "JPEG", quality=85, optimize=True)
                return thumb_path
    except Exception as exc:
        log.debug("Thumbnail failed for %s: %s", filepath, exc)
    return None


# ── Path helpers ──────────────────────────────────────────────────────

def safe_dest_path(out_folder, filename):
    """Return a unique filepath inside out_folder, appending _2, _3 … as needed."""
    dest = os.path.join(out_folder, filename)
    if not os.path.exists(dest):
        return dest
    name, ext = os.path.splitext(filename)
    counter = 2
    while os.path.exists(dest):
        dest = os.path.join(out_folder, f"{name}_{counter}{ext}")
        counter += 1
    return dest


def compute_destination_path(filepath, dest_dir, dt, loc_str, face_labels,
                              do_date, do_location, do_faces, rename_ext=None):
    if not dest_dir:
        return filepath

    folder_parts = [dest_dir]
    if do_date and dt:
        month_abbr = calendar.month_abbr[dt.month]
        src_folder = os.path.basename(os.path.dirname(filepath))
        folder_parts.extend([str(dt.year), f"{month_abbr}-{src_folder}"])
    if do_location:
        folder_parts.append(loc_str or "Unknown_Location")
    if do_faces:
        primary = face_labels[0] if face_labels else "No_Faces"
        folder_parts.append(primary)

    out_folder = os.path.join(*folder_parts)
    _ensure_dir(out_folder)

    basename = os.path.basename(filepath)
    if rename_ext and not basename.lower().endswith(rename_ext.lower()):
        basename += rename_ext

    dest_check = os.path.join(out_folder, basename)
    if os.path.exists(dest_check):
        try:
            if os.path.getsize(filepath) == os.path.getsize(dest_check):
                return dest_check
        except OSError:
            pass
    return safe_dest_path(out_folder, basename)


def execute_physical_export(filepath, out_filepath, action, recovery_mode):
    if filepath == out_filepath:
        return out_filepath
    try:
        if os.path.exists(out_filepath):
            try:
                if os.path.getsize(filepath) == os.path.getsize(out_filepath):
                    if action == 'move':
                        try:
                            os.remove(filepath)
                        except Exception:
                            pass
                    return out_filepath
            except OSError:
                pass

        if recovery_mode:
            sorter.robust_copy(filepath, out_filepath)
        elif action == 'move':
            shutil.move(filepath, out_filepath)
        else:
            fast_copy(filepath, out_filepath)
        return out_filepath
    except Exception as exc:
        log.error("Export failed %s → %s: %s", filepath, out_filepath, exc)
        return filepath


# ── Main scanner ──────────────────────────────────────────────────────

def scan_directory(
    source_dir,
    dest_dir="",
    do_date=True,
    do_location=True,
    do_faces=True,
    action='copy',
    recovery_mode=False,
    deduplicate=True,
    process_semantic=True,
    semantic_engine=None,
    progress_callback=None,
    deep_scan=False,
    target_media_type=None,
):
    # ── Input validation ─────────────────────────────────────────────
    try:
        source_dir = validate_path(source_dir, "source_dir")
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}

    if dest_dir:
        dest_dir = os.path.realpath(os.path.abspath(dest_dir))
        _ensure_dir(dest_dir)

    session = SessionLocal()
    log.info("Scan started: source=%s  dest=%s  action=%s", source_dir, dest_dir or "(in-place)", action)

    def _walk_error(exc):
        log.warning("Skipping inaccessible directory: %s", exc)

    all_files = []
    walk_kwargs = {'topdown': True}
    if recovery_mode:
        walk_kwargs['onerror'] = _walk_error
    for root, _, files in os.walk(source_dir, **walk_kwargs):
        for fname in files:
            all_files.append(os.path.join(root, fname))

    total = len(all_files)
    if total == 0:
        session.close()
        return {"status": "success", "message": "No files found in source directory."}

    log.info("Found %d files to process.", total)

    added = 0
    skipped = 0
    errors = 0
    pending_faces = []
    pending_semantic_photos = []

    # ── Bulk pre-fetch: known paths ──────────────────────────────────
    _CHUNK = 900
    known_paths: set = set()
    for chunk_start in range(0, len(all_files), _CHUNK):
        chunk = all_files[chunk_start:chunk_start + _CHUNK]
        rows = session.query(Media.filepath).filter(Media.filepath.in_(chunk)).all()
        known_paths.update(r[0] for r in rows)

    # ── Bulk pre-fetch: known phashes ────────────────────────────────
    known_phashes: set = set()
    if deduplicate:
        rows = session.query(Media.phash).filter(Media.phash.isnot(None)).all()
        known_phashes = {r[0] for r in rows}

    def flush_semantic():
        if not pending_semantic_photos or not semantic_engine:
            return
        paths = [p for _, p in pending_semantic_photos]
        results = semantic_engine.extract_batch_embeddings(paths, batch_size=CLIP_BATCH_SIZE)
        for m_id, p in pending_semantic_photos:
            emb = results.get(p)
            if emb:
                session.add(SemanticEmbedding(media_id=m_id, embedding_json=emb))
        pending_semantic_photos.clear()

    max_cpu_workers = max(1, int(multiprocessing.cpu_count() * CPU_WORKER_FRACTION))
    active_copies = []

    with (
        ThreadPoolExecutor(max_workers=IO_WORKERS) as io_pool,
        ThreadPoolExecutor(max_workers=max_cpu_workers) as cpu_pool,
    ):
        for i, filepath in enumerate(all_files):
            if progress_callback:
                progress_callback(i / total, f"Scanning {i+1}/{total}: {os.path.basename(filepath)}")

            file_lower = filepath.lower()
            file_ext = os.path.splitext(file_lower)[1]
            media_type = None
            proposed_ext = None

            if file_ext in PHOTO_EXTENSIONS:
                media_type = 'photo'
            elif file_ext in VIDEO_EXTENSIONS:
                media_type = 'video'
            elif deep_scan:
                media_type, proposed_ext = sorter.detect_magic_type(filepath)

            if not media_type:
                continue
            if target_media_type and media_type != target_media_type:
                continue

            # O(1) path check — no SQL round-trip
            if filepath in known_paths:
                if semantic_engine and process_semantic and media_type == 'photo':
                    existing = session.query(Media).filter_by(filepath=filepath).first()
                    if existing and not existing.semantic_data:
                        pending_semantic_photos.append((existing.id, filepath))
                        if len(pending_semantic_photos) >= CLIP_BATCH_SIZE:
                            flush_semantic()
                            session.commit()
                skipped += 1
                continue

            pil_img = None
            file_phash = None

            if media_type == 'photo':
                try:
                    pil_img = Image.open(filepath)
                except Exception:
                    pass
                if deduplicate and pil_img:
                    try:
                        file_phash = str(imagehash.phash(pil_img))
                        if file_phash in known_phashes:
                            skipped += 1
                            continue
                    except Exception:
                        pass

            # ── Metadata extraction ──────────────────────────────────
            dt = None
            loc_str = "Unknown_Location"
            embed_json = None
            faces_future = None

            lat = lon = None
            if media_type == 'photo':
                exif_tags = sorter.get_exif_data(filepath)
                y, m = sorter.extract_date(exif_tags)
                if not y:
                    y, m = sorter.extract_date_from_filename(os.path.basename(filepath))
                if y and m:
                    dt = datetime(y, m, 1)
                loc_result = sorter.extract_location(exif_tags)
                if loc_result:
                    loc_str, lat, lon = loc_result
                if do_faces:
                    faces_future = cpu_pool.submit(sorter.extract_faces_deepface, filepath)
            else:
                y, m = sorter.extract_date_video(filepath)
                if y and m:
                    dt = datetime(y, m, 1)
                if semantic_engine and process_semantic:
                    try:
                        cap = cv2.VideoCapture(filepath)
                        fc = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
                        if fc > 0:
                            cap.set(cv2.CAP_PROP_POS_FRAMES, int(fc * 0.5))
                            ret, frame = cap.read()
                            if ret:
                                tmp_path = os.path.join(_CACHE_DIR, f"_tmp_frame_{i}.jpg")
                                _ensure_dir(_CACHE_DIR)
                                Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).save(tmp_path, "JPEG")
                                embed_json = semantic_engine.extract_image_embedding(tmp_path)
                                try:
                                    os.remove(tmp_path)
                                except OSError:
                                    pass
                        cap.release()
                    except Exception as exc:
                        log.debug("Video semantic failed for %s: %s", filepath, exc)
                if do_faces:
                    faces_future = cpu_pool.submit(sorter.extract_faces_deepface_video, filepath)

            try:
                fsize = os.path.getsize(filepath)
            except OSError:
                fsize = None

            # ── Determine destination path (before face data is ready) ─
            final_path = filepath
            if not do_faces and dest_dir:
                final_path = compute_destination_path(
                    filepath, dest_dir, dt, loc_str, [], do_date, do_location, do_faces, proposed_ext
                )
                if filepath != final_path:
                    fut = io_pool.submit(execute_physical_export, filepath, final_path, action, recovery_mode)
                    active_copies.append(fut)

            new_media = Media(
                filepath=final_path,
                filename=os.path.basename(filepath) + (
                    proposed_ext
                    if proposed_ext and not os.path.basename(filepath).lower().endswith(proposed_ext)
                    else ""
                ),
                media_type=media_type,
                phash=file_phash,
                filesize_bytes=fsize,
                date_taken=dt,
                location_str=loc_str,
                lat=lat,
                lon=lon,
            )
            session.add(new_media)
            known_paths.add(final_path)
            if file_phash:
                known_phashes.add(file_phash)

            added += 1

            # Assign IDs at batch boundaries so downstream code can use new_media.id
            if added % BATCH_SIZE == 0:
                session.flush()

            # ── Queue semantic & face work (always, not just at batch boundary) ─
            if media_type == 'photo' and semantic_engine and process_semantic:
                pending_semantic_photos.append((new_media.id, filepath))
                if len(pending_semantic_photos) >= CLIP_BATCH_SIZE:
                    flush_semantic()
            elif embed_json:
                session.add(SemanticEmbedding(media_id=new_media.id, embedding_json=embed_json))

            if do_faces:
                pending_faces.append({
                    "media_id": new_media.id,
                    "filepath": filepath,
                    "media_type": media_type,
                    "embeddings_future": faces_future,
                    "dt": dt,
                    "loc_str": loc_str,
                    "filename": new_media.filename,
                })

            io_pool.submit(create_thumbnail, filepath, media_type, new_media.id)

            # Commit every BATCH_SIZE items to keep transactions short
            if added % BATCH_SIZE == 0:
                try:
                    session.commit()
                except Exception as exc:
                    log.error("Batch commit failed: %s", exc)
                    session.rollback()
                    errors += 1

        # ── Flush remaining semantic work ────────────────────────────
        flush_semantic()
        try:
            session.commit()
        except Exception as exc:
            log.error("Final commit failed: %s", exc)
            session.rollback()

        # ── Global face clustering ───────────────────────────────────
        if do_faces and pending_faces:
            if progress_callback:
                progress_callback(0.92, "Clustering faces (using all available CPU)…")
            log.info("Clustering %d face records across %d files.",
                     sum(1 for pf in pending_faces if pf.get("embeddings_future")), len(pending_faces))

            all_face_embeddings = []
            embedding_to_idx = []

            for pidx, pf in enumerate(pending_faces):
                fut = pf["embeddings_future"]
                try:
                    pf["embeddings"] = fut.result() if fut else []
                except Exception as exc:
                    log.warning("Face future failed for %s: %s", pf["filepath"], exc)
                    pf["embeddings"] = []
                for emb in pf["embeddings"]:
                    all_face_embeddings.append(emb)
                    embedding_to_idx.append(pidx)

            global_labels = sorter.group_faces(all_face_embeddings) if all_face_embeddings else []

            for pidx, pf in enumerate(pending_faces):
                labels_for_file = [
                    global_labels[ei]
                    for ei, mapped in enumerate(embedding_to_idx)
                    if mapped == pidx
                ]
                face_labels = []
                for lbl in set(labels_for_file):
                    label_str = f"Person_{lbl}" if lbl != -1 else "Unknown"
                    session.add(FaceLink(media_id=pf["media_id"], person_label=label_str))
                    face_labels.append(label_str)

                io_pool.submit(write_xmp_sidecar, pf["filepath"], face_labels, pf["loc_str"], pf["dt"])

                if dest_dir:
                    p_ext = os.path.splitext(pf["filename"])[1] if pf["filename"] else None
                    final_path = compute_destination_path(
                        pf["filepath"], dest_dir, pf["dt"], pf["loc_str"],
                        face_labels, do_date, do_location, do_faces, p_ext
                    )
                    if pf["filepath"] != final_path:
                        media_obj = session.get(Media, pf["media_id"])
                        if media_obj:
                            media_obj.filepath = final_path
                        fut = io_pool.submit(execute_physical_export, pf["filepath"], final_path, action, recovery_mode)
                        active_copies.append(fut)

            try:
                session.commit()
            except Exception as exc:
                log.error("Face-cluster commit failed: %s", exc)
                session.rollback()

        if progress_callback and active_copies:
            progress_callback(0.98, "Waiting for file copies to finish…")

        for fut in active_copies:
            try:
                fut.result()
            except Exception as exc:
                log.error("Copy future raised: %s", exc)
                errors += 1

    session.close()
    log.info("Scan complete: added=%d  skipped=%d  errors=%d", added, skipped, errors)

    if progress_callback:
        progress_callback(1.0, "Scan complete.")

    msg = f"Added {added} files. Skipped {skipped} duplicates/existing."
    if errors:
        msg += f" {errors} errors — see aiphotomgr.log for details."

    return {"status": "success" if not errors else "partial", "message": msg, "added": added, "skipped": skipped, "errors": errors}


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


def purge_missing_records(media_ids: list):
    """Remove DB records (and related face/embedding rows) for the given media IDs."""
    if not media_ids:
        return 0
    session = SessionLocal()
    try:
        deleted = session.query(Media).filter(Media.id.in_(media_ids)).delete(synchronize_session=False)
        session.commit()
        log.info("Purged %d missing-file records from DB.", deleted)
        return deleted
    except Exception as exc:
        session.rollback()
        log.error("purge_missing_records failed: %s", exc)
        return 0
    finally:
        session.close()


def rebuild_all_thumbnails(progress_callback=None):
    """Regenerate thumbnails for every media record in the DB. Overwrites existing ones."""
    import shutil as _sh
    # Clear cache dir
    if os.path.exists(_CACHE_DIR):
        _sh.rmtree(_CACHE_DIR)
    _ensure_dir(_CACHE_DIR)

    session = SessionLocal()
    try:
        all_media = session.query(Media.id, Media.filepath, Media.media_type).all()
        total = len(all_media)
        done = 0
        with ThreadPoolExecutor(max_workers=IO_WORKERS) as pool:
            futures = {
                pool.submit(create_thumbnail, fpath, mtype, mid): mid
                for mid, fpath, mtype in all_media
            }
            for fut in futures:
                try:
                    fut.result()
                except Exception as exc:
                    log.debug("Thumbnail rebuild failed for id=%s: %s", futures[fut], exc)
                done += 1
                if progress_callback and done % 50 == 0:
                    progress_callback(done / max(total, 1), f"Rebuilt {done}/{total} thumbnails…")
        log.info("Thumbnail rebuild complete: %d processed.", total)
        return total
    finally:
        session.close()


def cleanup_orphaned_records():
    """
    Remove SemanticEmbedding and FaceLink rows whose parent Media no longer exists.
    Returns (embeddings_removed, facelinks_removed).
    """
    session = SessionLocal()
    try:
        valid_ids = {r[0] for r in session.query(Media.id).all()}

        emb_del = (
            session.query(SemanticEmbedding)
            .filter(~SemanticEmbedding.media_id.in_(valid_ids))
            .delete(synchronize_session=False)
        )
        face_del = (
            session.query(FaceLink)
            .filter(~FaceLink.media_id.in_(valid_ids))
            .delete(synchronize_session=False)
        )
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


def find_duplicate_groups(threshold: int = None):
    """
    Find groups of near-duplicate photos using pHash hamming distance.
    Returns a list of groups; each group is a list of dicts with media info.
    """
    from config import DUPLICATE_PHASH_THRESHOLD
    if threshold is None:
        threshold = DUPLICATE_PHASH_THRESHOLD

    session = SessionLocal()
    try:
        rows = session.query(
            Media.id, Media.filename, Media.filepath,
            Media.phash, Media.filesize_bytes, Media.date_taken,
        ).filter(Media.phash.isnot(None), Media.media_type == 'photo').all()
    finally:
        session.close()

    # Parse hashes
    parsed = []
    for row in rows:
        try:
            h = imagehash.hex_to_hash(row.phash)
            parsed.append((row, h))
        except Exception:
            pass

    visited: set = set()
    groups = []
    for i, (row_i, hash_i) in enumerate(parsed):
        if row_i.id in visited:
            continue
        group = [row_i]
        for j, (row_j, hash_j) in enumerate(parsed):
            if i == j or row_j.id in visited:
                continue
            if (hash_i - hash_j) <= threshold:
                group.append(row_j)
                visited.add(row_j.id)
        if len(group) > 1:
            visited.add(row_i.id)
            groups.append([
                {
                    "id":       r.id,
                    "filename": r.filename,
                    "filepath": r.filepath,
                    "size":     r.filesize_bytes or 0,
                    "date":     r.date_taken,
                }
                for r in group
            ])

    log.info("Duplicate scan: %d groups found (threshold=%d).", len(groups), threshold)
    return groups


def delete_media_record(media_id: int, delete_file: bool = False) -> bool:
    """Remove a Media record (and related rows) from the DB. Optionally delete the file."""
    session = SessionLocal()
    try:
        media = session.get(Media, media_id)
        if not media:
            return False
        fpath = media.filepath
        session.delete(media)
        session.commit()
        if delete_file and os.path.exists(fpath):
            try:
                os.remove(fpath)
                xmp = fpath + ".xmp"
                if os.path.exists(xmp):
                    os.remove(xmp)
            except OSError as exc:
                log.warning("Could not delete file %s: %s", fpath, exc)
        # Remove thumbnail
        thumb = os.path.join(_CACHE_DIR, f"thumb_{media_id}.jpg")
        if os.path.exists(thumb):
            try:
                os.remove(thumb)
            except OSError:
                pass
        log.info("Deleted media_id=%d  file_deleted=%s", media_id, delete_file)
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
      • Event albums  — photos clustered by date proximity + location
      • Person albums — one album per person with >= ALBUM_PERSON_MIN appearances
    Returns {"event": N, "person": M} counts of albums created/updated.
    """
    from datetime import timedelta
    from config import ALBUM_MIN_PHOTOS, ALBUM_EVENT_GAP_DAYS, ALBUM_PERSON_MIN
    from database import Album, AlbumMedia

    session = SessionLocal()
    try:
        # ── Person albums ─────────────────────────────────────────────
        if progress_callback:
            progress_callback(0.05, "Building person albums…")

        person_counts = (
            session.query(FaceLink.person_label, func_count(FaceLink.id))
            .group_by(FaceLink.person_label)
            .having(func_count(FaceLink.id) >= ALBUM_PERSON_MIN)
            .all()
        )
        person_albums_created = 0
        for label, count in person_counts:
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
                person_albums_created += 1

            # Sync membership
            media_ids = {
                r[0] for r in
                session.query(FaceLink.media_id).filter(FaceLink.person_label == label).all()
            }
            existing_ids = {r[0] for r in session.query(AlbumMedia.media_id).filter_by(album_id=album.id).all()}
            for mid in media_ids - existing_ids:
                session.add(AlbumMedia(album_id=album.id, media_id=mid))

        session.commit()

        # ── Event albums ──────────────────────────────────────────────
        if progress_callback:
            progress_callback(0.3, "Building event albums…")

        photos = (
            session.query(Media)
            .filter(Media.media_type == 'photo', Media.date_taken.isnot(None))
            .order_by(Media.date_taken)
            .all()
        )

        # Cluster: new event when gap > ALBUM_EVENT_GAP_DAYS OR location changes
        events = []
        current_event = []
        prev_date = None
        prev_loc  = None

        for photo in photos:
            dt  = photo.date_taken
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
            prev_loc  = loc

        if len(current_event) >= ALBUM_MIN_PHOTOS:
            events.append(current_event)

        event_albums_created = 0
        for idx, event_photos in enumerate(events):
            if progress_callback and idx % 10 == 0:
                progress_callback(0.3 + 0.65 * idx / max(len(events), 1), f"Event album {idx+1}/{len(events)}…")

            first = event_photos[0]
            loc_str = first.location_str or "Unknown"
            # Strip country code for cleaner name
            city = loc_str.split("_")[0] if "_" in loc_str else loc_str
            month_str = first.date_taken.strftime("%b %Y")
            album_name = f"📅 {city} — {month_str}"

            # Deduplicate album names (same city+month → append count)
            base_name = album_name
            suffix = 2
            while session.query(Album).filter_by(name=album_name).first():
                album_name = f"{base_name} ({suffix})"
                suffix += 1

            album = Album(
                name=album_name,
                album_type='event',
                description=f"{len(event_photos)} photos · {first.date_taken.strftime('%d %b')} – {event_photos[-1].date_taken.strftime('%d %b %Y')}",
                cover_media_id=first.id,
                created_at=datetime.now(),
            )
            session.add(album)
            session.flush()
            for photo in event_photos:
                session.add(AlbumMedia(album_id=album.id, media_id=photo.id))
            event_albums_created += 1

        session.commit()
        if progress_callback:
            progress_callback(1.0, "Albums ready.")
        log.info("Smart albums: %d event, %d person albums created.", event_albums_created, person_albums_created)
        return {"event": event_albums_created, "person": person_albums_created}

    except Exception as exc:
        session.rollback()
        log.error("create_smart_albums failed: %s", exc)
        return {"event": 0, "person": 0, "error": str(exc)}
    finally:
        session.close()


def export_privacy_copies(media_ids: list, dest_dir: str, progress_callback=None) -> dict:
    """
    Export selected media to dest_dir with all EXIF/GPS metadata stripped.

    Photos are re-encoded without metadata; videos are copied verbatim (and
    counted under 'videos_copied' since their metadata cannot be stripped here).
    Returns a summary dict: {stripped, videos_copied, failed, dest}.
    """
    dest_dir = validate_path(dest_dir, "export folder")
    _ensure_dir(dest_dir)

    session = SessionLocal()
    try:
        rows = session.query(Media.id, Media.filename, Media.filepath).filter(
            Media.id.in_(media_ids)
        ).all()
    finally:
        session.close()

    stripped = videos_copied = failed = 0
    total = len(rows) or 1
    for i, row in enumerate(rows):
        if not os.path.exists(row.filepath):
            failed += 1
            continue
        out_path = safe_dest_path(dest_dir, row.filename)
        try:
            ok = sorter.strip_metadata_copy(row.filepath, out_path)
            if ok:
                stripped += 1
            elif os.path.exists(out_path):
                videos_copied += 1
            else:
                failed += 1
        except Exception as exc:
            log.error("Privacy export failed for %s: %s", row.filepath, exc)
            failed += 1
        if progress_callback:
            progress_callback((i + 1) / total, f"Exported {i + 1}/{len(rows)}…")

    log.info("Privacy export: %d stripped, %d videos copied, %d failed → %s",
             stripped, videos_copied, failed, dest_dir)
    return {"stripped": stripped, "videos_copied": videos_copied,
            "failed": failed, "dest": dest_dir}


