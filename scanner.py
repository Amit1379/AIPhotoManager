"""
scanner.py — Directory scanning, media processing, and physical file organisation.

Safety rules followed throughout (the same ones professional DAMs use):
  • Originals are never overwritten. A name clash with different content gets
    a unique "_2" suffix; "identical" means identical bytes (SHA-256), never
    just identical size.
  • 'move' is a rename on the same volume, or copy → verify hash → delete
    across volumes. The source is only removed after a verified copy.
  • Deleting a file sends it to the Recycle Bin / app trash, never unlinks it.
  • Exact duplicates are detected by content hash. Perceptual hashes are only
    used to *suggest* near-duplicates for human review.
"""

import os
import json
import calendar
import hashlib
import multiprocessing
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import imagehash
import numpy as np
from PIL import Image, ImageFile, ImageOps
from sqlalchemy import func as _sa_func

import extractors as sorter
from app_logger import get_logger
from config import (
    BATCH_SIZE, CLIP_BATCH_SIZE, IO_WORKERS, CPU_WORKER_FRACTION,
    PHOTO_EXTENSIONS, VIDEO_EXTENSIONS, FAST_COPY_BUFFER, THUMB_SIZE,
    DATA_DIR, SKIP_DIR_NAMES, FACE_EPS, FACE_MIN_SAMPLES, FACE_MATCH_DISTANCE,
    WRITE_XMP_ON_IMPORT,
)
from database import Media, FaceLink, SemanticEmbedding, init_db, SessionLocal

func_count = _sa_func.count
ImageFile.LOAD_TRUNCATED_IMAGES = True
Image.MAX_IMAGE_PIXELS = 300_000_000   # allow big panoramas, still stop decompression bombs

log = get_logger(__name__)

_CACHE_DIR = os.path.join(DATA_DIR, ".cache")
_TRASH_DIR = os.path.join(DATA_DIR, ".trash")

init_db()

# ── Directory creation cache ──────────────────────────────────────────
_created_dirs: set = set()


def _ensure_dir(path):
    if path not in _created_dirs or not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
        _created_dirs.add(path)


def thumb_path_for(media_id) -> str:
    return os.path.join(_CACHE_DIR, f"thumb_{media_id}.jpg")


# ── File utilities ────────────────────────────────────────────────────

def fast_copy(src, dst, buffer_size=FAST_COPY_BUFFER):
    """Copy with a large buffer for better throughput. Preserves timestamps."""
    with open(src, 'rb') as fsrc, open(dst, 'xb') as fdst:   # 'x' → never clobber
        shutil.copyfileobj(fsrc, fdst, length=buffer_size)
    shutil.copystat(src, dst)


def get_phash(image_path):
    try:
        with sorter.open_image(image_path) as img:
            return str(imagehash.phash(img))
    except Exception:
        return None


def validate_path(path: str, label: str = "path") -> str:
    """
    Resolve and validate a user-supplied filesystem path.
    Raises ValueError if the path is empty or doesn't exist.
    """
    if not path or not str(path).strip():
        raise ValueError(f"{label} is required.")
    resolved = os.path.realpath(os.path.abspath(str(path).strip().strip('"')))
    if not os.path.exists(resolved):
        raise ValueError(f"{label} does not exist: {resolved!r}")
    return resolved


def _is_within(child: str, parent: str) -> bool:
    try:
        child = os.path.normcase(os.path.realpath(child))
        parent = os.path.normcase(os.path.realpath(parent))
        return os.path.commonpath([child, parent]) == parent
    except ValueError:   # different drives on Windows
        return False


def send_to_trash(path: str) -> bool:
    """
    Remove a file recoverably: Windows Recycle Bin when available, otherwise
    move it into the app's .trash folder. Never permanently deletes.
    """
    if not os.path.exists(path):
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                            ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                            ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
            FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
            op = SHFILEOPSTRUCTW()
            op.wFunc = FO_DELETE
            op.pFrom = os.path.abspath(path) + "\0"   # double-NUL terminated list
            op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
            if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not os.path.exists(path):
                return True
        except Exception as exc:
            log.debug("Recycle Bin unavailable (%s) — using app trash.", exc)
    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest_dir = os.path.join(_TRASH_DIR, stamp)
        _ensure_dir(dest_dir)
        shutil.move(path, safe_dest_path(dest_dir, os.path.basename(path)))
        return True
    except Exception as exc:
        log.error("Could not move %s to trash: %s", path, exc)
        return False


# ── XMP sidecar ───────────────────────────────────────────────────────

def write_xmp_sidecar(image_path, tags_list=None, location=None,
                      date_taken=None, description=None, rating=None,
                      people=None, keywords=None):
    """
    Write an Adobe-compatible XMP sidecar (<file>.<ext>.xmp) with proper XML
    escaping. `tags_list` is kept for backward compatibility (= people).
    Written atomically so a crash never leaves a truncated sidecar.
    """
    from extractors import xml_escape

    people = list(people if people is not None else (tags_list or []))
    keywords = list(keywords or [])
    subjects = list(dict.fromkeys([*keywords, *people]))   # dedupe, keep order
    xmp_path = image_path + ".xmp"

    subject_block = ""
    if subjects:
        li_items = "".join(f"\n      <rdf:li>{xml_escape(t)}</rdf:li>" for t in subjects)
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

    people_block = ""
    if people:
        li_items = "".join(f"\n      <rdf:li>{xml_escape(p)}</rdf:li>" for p in people)
        people_block = f"""
  <rdf:Description rdf:about=""
   xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">
   <Iptc4xmpExt:PersonInImage>
    <rdf:Bag>{li_items}
    </rdf:Bag>
   </Iptc4xmpExt:PersonInImage>
  </rdf:Description>"""

    rating_block = ""
    if rating:
        rating_block = f"""
  <rdf:Description rdf:about=""
   xmlns:xmp="http://ns.adobe.com/xap/1.0/">
   <xmp:Rating>{int(rating)}</xmp:Rating>
  </rdf:Description>"""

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
   xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/">
   <exif:DateTimeOriginal>{date_str}</exif:DateTimeOriginal>
   <photoshop:DateCreated>{date_str}</photoshop:DateCreated>
  </rdf:Description>"""

    template = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        f'  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'{subject_block}{desc_block}\n  </rdf:Description>'
        f'{people_block}{rating_block}{iptc_block}{date_block}\n'
        ' </rdf:RDF>\n'
        '</x:xmpmeta>\n'
        '<?xpacket end="w"?>'
    )
    tmp = xmp_path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(template)
        os.replace(tmp, xmp_path)
        return xmp_path
    except Exception as exc:
        log.error("XMP write failed for %s: %s", image_path, exc)
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


# ── Thumbnail generation ──────────────────────────────────────────────

def _save_thumb(img, thumb_path):
    img = ImageOps.exif_transpose(img)
    img.thumbnail(THUMB_SIZE)
    if img.mode not in ('RGB', 'L'):
        img = img.convert('RGB')
    tmp = thumb_path + ".tmp"
    img.save(tmp, "JPEG", quality=85, optimize=True)
    os.replace(tmp, thumb_path)


def create_thumbnail(filepath, media_type, media_id=None, pil_img=None, overwrite=False):
    _ensure_dir(_CACHE_DIR)
    thumb_key = str(media_id) if media_id else hashlib.md5(filepath.encode()).hexdigest()
    thumb_path = os.path.join(_CACHE_DIR, f"thumb_{thumb_key}.jpg")
    if os.path.exists(thumb_path) and not overwrite:
        return thumb_path
    try:
        if media_type == 'photo':
            if pil_img is not None:
                _save_thumb(pil_img.copy(), thumb_path)
            else:
                with sorter.open_image(filepath) as img:
                    img.draft('RGB', (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
                    _save_thumb(img, thumb_path)
            return thumb_path
        frame = sorter.grab_video_frame(filepath, 0.1)
        if frame is not None:
            _save_thumb(frame, thumb_path)
            return thumb_path
    except Exception as exc:
        log.debug("Thumbnail failed for %s: %s", filepath, exc)
    return None


# ── Path helpers ──────────────────────────────────────────────────────

_INVALID_NAME_CHARS = '<>:"/\\|?*'


def _safe_folder_name(name: str) -> str:
    cleaned = "".join("_" if (c in _INVALID_NAME_CHARS or ord(c) < 32) else c for c in str(name))
    cleaned = cleaned.strip(" .")
    return cleaned[:80] or "_"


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
    if do_date:
        if dt:
            month_abbr = calendar.month_abbr[dt.month]
            src_folder = _safe_folder_name(os.path.basename(os.path.dirname(filepath)))
            folder_parts.extend([str(dt.year), f"{month_abbr}-{src_folder}"])
        else:
            folder_parts.append("Undated")
    if do_location:
        folder_parts.append(_safe_folder_name(loc_str or "Unknown_Location"))
    if do_faces:
        primary = face_labels[0] if face_labels else "No_Faces"
        folder_parts.append(_safe_folder_name(primary))

    out_folder = os.path.join(*folder_parts)
    _ensure_dir(out_folder)

    basename = os.path.basename(filepath)
    if rename_ext and not basename.lower().endswith(rename_ext.lower()):
        basename += rename_ext

    dest_check = os.path.join(out_folder, basename)
    if os.path.exists(dest_check):
        if os.path.normcase(os.path.abspath(dest_check)) == os.path.normcase(os.path.abspath(filepath)):
            return filepath
        if sorter.files_identical(filepath, dest_check):
            return dest_check
    return safe_dest_path(out_folder, basename)


def _sidecars_for(filepath):
    """Existing XMP sidecars belonging to a file (both naming conventions)."""
    stem = os.path.splitext(filepath)[0]
    return [p for p in (filepath + ".xmp", stem + ".xmp", stem + ".XMP") if os.path.exists(p)]


def _transfer(src, dst, action, recovery_mode) -> bool:
    """Copy or move one file without ever clobbering dst. Returns success."""
    if recovery_mode:
        ok = sorter.robust_copy(src, dst)
        return ok
    if action == 'move':
        try:
            # Same volume → atomic rename, no data copy, no risk.
            if os.path.exists(dst):
                return False
            os.rename(src, dst)
            return True
        except OSError:
            pass
        # Cross-volume → copy, verify, then delete the source.
        fast_copy(src, dst)
        if not sorter.files_identical(src, dst):
            log.error("Verification failed after copy %s → %s; source kept.", src, dst)
            try:
                os.remove(dst)
            except OSError:
                pass
            return False
        os.remove(src)
        return True
    fast_copy(src, dst)
    return os.path.getsize(src) == os.path.getsize(dst)


def execute_physical_export(filepath, out_filepath, action, recovery_mode):
    """
    Copy/move filepath → out_filepath. Returns the path the file now lives at
    (out_filepath on success, the original filepath on failure).
    """
    if os.path.normcase(os.path.abspath(filepath)) == os.path.normcase(os.path.abspath(out_filepath)):
        return out_filepath
    try:
        if os.path.exists(out_filepath):
            if sorter.files_identical(filepath, out_filepath):
                if action == 'move' and not recovery_mode:
                    try:
                        os.remove(filepath)   # verified byte-identical copy exists
                    except OSError:
                        pass
                return out_filepath
            out_filepath = safe_dest_path(os.path.dirname(out_filepath), os.path.basename(out_filepath))

        if not _transfer(filepath, out_filepath, action, recovery_mode) and not recovery_mode:
            return filepath

        # Bring existing XMP sidecars along (Lightroom/darktable edits live there).
        for sc in _sidecars_for(filepath):
            target = out_filepath + ".xmp" if sc.endswith(os.path.basename(filepath) + ".xmp") \
                else os.path.splitext(out_filepath)[0] + ".xmp"
            if os.path.exists(target):
                continue
            try:
                if action == 'move' and not recovery_mode:
                    shutil.move(sc, target)
                else:
                    shutil.copy2(sc, target)
            except OSError as exc:
                log.warning("Sidecar transfer failed %s: %s", sc, exc)
        return out_filepath
    except Exception as exc:
        log.error("Export failed %s → %s: %s", filepath, out_filepath, exc)
        return filepath


# ── Face identity ─────────────────────────────────────────────────────

def _normalise(mat: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    return mat / np.clip(norms, 1e-12, None)


def _next_person_number(session) -> int:
    n = -1
    for (label,) in session.query(FaceLink.person_label).filter(
            FaceLink.person_label.like("Person\\_%", escape="\\")).distinct():
        try:
            n = max(n, int(label.split("_", 1)[1]))
        except (ValueError, IndexError):
            continue
    return n + 1


def assign_face_labels(session, new_embeddings: list) -> list:
    """
    Give each new face embedding a stable person label.

      1. Match against every known (non-Unknown) person's centroid — a face of
         someone already named "Mom" is labelled "Mom", not a new Person_N.
      2. Cluster the rest together with previously-unknown faces (DBSCAN), so
         someone seen once before and once now becomes a person.
      3. New clusters get fresh Person_N numbers that never collide with
         existing labels; previously-unknown faces that joined are relabelled.
    """
    if not new_embeddings:
        return []
    new = _normalise(np.asarray(new_embeddings, dtype=np.float32))
    labels = [None] * len(new)

    # 1 — known people
    known = {}
    for label, emb in session.query(FaceLink.person_label, FaceLink.embedding_json).filter(
            FaceLink.embedding_json.isnot(None), FaceLink.person_label != "Unknown"):
        try:
            known.setdefault(label, []).append(json.loads(emb))
        except Exception:
            continue
    if known:
        names = list(known)
        centroids = _normalise(np.vstack([np.mean(_normalise(np.asarray(known[n], dtype=np.float32)), axis=0)
                                          for n in names]))
        dist = 1.0 - new @ centroids.T
        best = dist.argmin(axis=1)
        for i, b in enumerate(best):
            if dist[i, b] <= FACE_MATCH_DISTANCE:
                labels[i] = names[b]

    # 2 — cluster the unmatched with prior unknowns
    unmatched = [i for i, l in enumerate(labels) if l is None]
    if unmatched:
        prior = session.query(FaceLink.id, FaceLink.embedding_json).filter(
            FaceLink.embedding_json.isnot(None), FaceLink.person_label == "Unknown"
        ).order_by(FaceLink.id.desc()).limit(20000).all()
        prior_ids, prior_vecs = [], []
        for fid, emb in prior:
            try:
                prior_vecs.append(json.loads(emb))
                prior_ids.append(fid)
            except Exception:
                continue
        pool = new[unmatched]
        if prior_vecs:
            pool = np.vstack([pool, _normalise(np.asarray(prior_vecs, dtype=np.float32))])
        if len(pool) >= FACE_MIN_SAMPLES:
            from sklearn.cluster import DBSCAN
            cl = DBSCAN(eps=FACE_EPS, min_samples=FACE_MIN_SAMPLES, metric="cosine").fit(pool).labels_
        else:
            cl = np.full(len(pool), -1)

        next_n = _next_person_number(session)
        cluster_names = {}
        for k in sorted(set(int(c) for c in cl) - {-1}):
            cluster_names[k] = f"Person_{next_n}"
            next_n += 1
        for j, i in enumerate(unmatched):
            labels[i] = cluster_names.get(int(cl[j]), "Unknown")
        # Relabel prior unknown faces that now belong to a cluster.
        for j, fid in enumerate(prior_ids):
            c = int(cl[len(unmatched) + j])
            if c != -1:
                session.query(FaceLink).filter(FaceLink.id == fid).update(
                    {FaceLink.person_label: cluster_names[c]}, synchronize_session=False)
    return labels


# ── Main scanner ──────────────────────────────────────────────────────

def _iter_media_files(source_dir, skip_roots, onerror=None):
    """os.walk with pruning of app/system folders and the destination tree."""
    skip_norm = [os.path.normcase(os.path.realpath(p)) for p in skip_roots if p]
    for root, dirs, files in os.walk(source_dir, topdown=True, onerror=onerror):
        kept = []
        for d in dirs:
            full = os.path.normcase(os.path.realpath(os.path.join(root, d)))
            if d.lower() in SKIP_DIR_NAMES or d.startswith('.'):
                continue
            if any(full == s or full.startswith(s + os.sep) for s in skip_norm):
                continue
            kept.append(d)
        dirs[:] = kept
        for fname in files:
            if fname.startswith('._'):   # macOS resource forks
                continue
            yield os.path.join(root, fname)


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
    write_xmp=None,
    face_folders=None,
):
    """
    Index (and optionally organise) every photo/video under source_dir.

    do_faces      — run face recognition.
    face_folders  — add a per-person folder level when organising
                    (defaults to do_faces for backward compatibility).
    """
    if face_folders is None:
        face_folders = do_faces
    face_folders = bool(face_folders and do_faces)
    # ── Input validation ─────────────────────────────────────────────
    try:
        source_dir = validate_path(source_dir, "Source folder")
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    if not os.path.isdir(source_dir):
        return {"status": "error", "message": f"Source is not a folder: {source_dir!r}"}
    if action not in ('copy', 'move'):
        return {"status": "error", "message": f"Unknown action {action!r}"}
    if write_xmp is None:
        write_xmp = WRITE_XMP_ON_IMPORT

    if dest_dir:
        dest_dir = os.path.realpath(os.path.abspath(str(dest_dir).strip().strip('"')))
        try:
            _ensure_dir(dest_dir)
        except OSError as exc:
            return {"status": "error", "message": f"Cannot create destination: {exc}"}
    if recovery_mode:
        action = 'copy'   # never delete originals from a failing drive

    session = SessionLocal()
    log.info("Scan started: source=%s  dest=%s  action=%s", source_dir, dest_dir or "(in-place)", action)

    def _walk_error(exc):
        log.warning("Skipping inaccessible directory: %s", exc)

    skip_roots = [_CACHE_DIR, _TRASH_DIR]
    if dest_dir and _is_within(dest_dir, source_dir) and os.path.normcase(dest_dir) != os.path.normcase(source_dir):
        skip_roots.append(dest_dir)   # don't re-import what we just sorted
    all_files = list(_iter_media_files(source_dir, skip_roots, _walk_error))

    total = len(all_files)
    if total == 0:
        session.close()
        return {"status": "success", "message": "No files found in source folder.",
                "added": 0, "skipped": 0, "errors": 0}

    log.info("Found %d files to process.", total)

    # Register the library folder first so every new item is stored relative to it.
    try:
        import library_roots
        library_roots.ensure_root(dest_dir or source_dir)
    except Exception as exc:
        log.warning("Could not register library folder: %s", exc)

    added = skipped = errors = 0
    pending_faces = []          # {media_id, filepath, media_type, future, dt, loc_str, filename}
    pending_semantic = []       # (media_id, path)
    pending_exports = []        # (media_id, src, future)

    # ── Bulk pre-fetch: known paths & hashes ─────────────────────────
    _CHUNK = 900
    known_paths: set = set()
    for chunk_start in range(0, len(all_files), _CHUNK):
        chunk = all_files[chunk_start:chunk_start + _CHUNK]
        rows = session.query(Media.filepath).filter(Media.filepath.in_(chunk)).all()
        known_paths.update(r[0] for r in rows)

    known_hashes: set = set()
    legacy_phash_size: set = set()   # rows imported before content hashing existed
    if deduplicate:
        for ch, ph, sz in session.query(Media.content_hash, Media.phash, Media.filesize_bytes):
            if ch:
                known_hashes.add(ch)
            elif ph and sz:
                legacy_phash_size.add((ph, sz))

    def flush_semantic():
        if not pending_semantic or not semantic_engine:
            pending_semantic.clear()
            return
        paths = [p for _, p in pending_semantic]
        try:
            results = semantic_engine.extract_batch_embeddings(paths, batch_size=CLIP_BATCH_SIZE)
        except Exception as exc:
            log.warning("CLIP batch failed: %s", exc)
            results = {}
        for m_id, p in pending_semantic:
            emb = results.get(p)
            if emb:
                session.add(SemanticEmbedding(media_id=m_id, embedding_json=emb))
        pending_semantic.clear()

    max_cpu_workers = max(1, int(multiprocessing.cpu_count() * CPU_WORKER_FRACTION))
    # Face models are heavy; >4 threads mostly contend on the GIL/BLAS.
    max_cpu_workers = min(max_cpu_workers, 4)
    now = datetime.now()

    with (
        ThreadPoolExecutor(max_workers=IO_WORKERS) as io_pool,
        ThreadPoolExecutor(max_workers=max_cpu_workers) as cpu_pool,
    ):
        for i, filepath in enumerate(all_files):
            if progress_callback and (i % 5 == 0 or i == total - 1):
                progress_callback(0.9 * i / total, f"Scanning {i+1}/{total}: {os.path.basename(filepath)}")

            file_ext = os.path.splitext(filepath.lower())[1]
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
                    existing = session.query(Media.id).filter_by(filepath=filepath).first()
                    if existing and not session.query(SemanticEmbedding.id).filter_by(media_id=existing[0]).first():
                        pending_semantic.append((existing[0], filepath))
                        if len(pending_semantic) >= CLIP_BATCH_SIZE:
                            flush_semantic()
                            session.commit()
                skipped += 1
                continue

            try:
                fsize = os.path.getsize(filepath)
            except OSError:
                errors += 1
                continue
            if fsize == 0:
                skipped += 1
                continue

            content_hash = sorter.file_sha256(filepath)
            if deduplicate and content_hash and content_hash in known_hashes:
                skipped += 1
                continue

            # ── Metadata extraction ──────────────────────────────────
            dt = None
            loc_str = "Unknown_Location"
            lat = lon = None
            file_phash = None
            width = height = None
            camera = {}
            thumb_img = None

            try:
                if media_type == 'photo':
                    try:
                        with sorter.open_image(filepath) as img:
                            img.load()
                            width, height = img.size
                            try:
                                file_phash = str(imagehash.phash(img))
                            except Exception:
                                file_phash = None
                            thumb_img = img.copy()   # keeps info['exif'] → orientation honoured
                            thumb_img.thumbnail((THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
                    except Exception as exc:
                        log.debug("Cannot decode %s: %s", filepath, exc)

                    if deduplicate and file_phash and (file_phash, fsize) in legacy_phash_size:
                        skipped += 1
                        continue

                    exif_tags = sorter.get_exif_data(filepath)
                    dt = sorter.extract_datetime(exif_tags) or \
                        sorter.extract_datetime_from_filename(os.path.basename(filepath))
                    loc_result = sorter.extract_location(exif_tags)
                    if loc_result:
                        loc_str, lat, lon = loc_result
                    camera = sorter.extract_camera(exif_tags)
                else:
                    dt = sorter.extract_datetime_video(filepath)
            except Exception as exc:
                log.warning("Metadata extraction failed for %s: %s", filepath, exc)
                errors += 1

            new_media = Media(
                filepath=filepath,
                filename=os.path.basename(filepath) + (
                    proposed_ext
                    if proposed_ext and not os.path.basename(filepath).lower().endswith(proposed_ext)
                    else ""
                ),
                media_type=media_type,
                phash=file_phash,
                content_hash=content_hash,
                filesize_bytes=fsize,
                date_taken=dt,
                location_str=loc_str,
                lat=lat,
                lon=lon,
                width=width,
                height=height,
                imported_at=now,
                is_favorite=0,
                rating=0,
                **camera,
            )
            session.add(new_media)
            try:
                session.flush()   # assigns new_media.id NOW — faces/CLIP/thumbs depend on it
            except Exception as exc:
                log.error("Insert failed for %s: %s", filepath, exc)
                session.rollback()
                errors += 1
                continue
            media_id = new_media.id

            known_paths.add(filepath)
            if content_hash:
                known_hashes.add(content_hash)
            added += 1

            # ── Thumbnail (from the already-decoded image) ────────────
            io_pool.submit(create_thumbnail, filepath, media_type, media_id, thumb_img)

            # ── Semantic ─────────────────────────────────────────────
            if semantic_engine and process_semantic:
                if media_type == 'photo':
                    pending_semantic.append((media_id, filepath))
                    if len(pending_semantic) >= CLIP_BATCH_SIZE:
                        flush_semantic()
                else:
                    frame = sorter.grab_video_frame(filepath, 0.5)
                    if frame is not None:
                        emb = semantic_engine.embed_pil(frame)
                        if emb:
                            session.add(SemanticEmbedding(media_id=media_id, embedding_json=emb))

            # ── Faces / destination ──────────────────────────────────
            if do_faces:
                fut = cpu_pool.submit(
                    sorter.extract_faces_deepface if media_type == 'photo' else sorter.extract_faces_deepface_video,
                    filepath)
                pending_faces.append({
                    "media_id": media_id, "filepath": filepath, "media_type": media_type,
                    "future": fut, "dt": dt, "loc_str": loc_str, "filename": new_media.filename,
                })
            elif dest_dir:
                final_path = compute_destination_path(
                    filepath, dest_dir, dt, loc_str, [], do_date, do_location, False, proposed_ext
                )
                if final_path != filepath:
                    pending_exports.append((media_id, filepath, final_path,
                                            io_pool.submit(execute_physical_export, filepath, final_path,
                                                           action, recovery_mode)))

            if added % BATCH_SIZE == 0:
                try:
                    session.commit()
                except Exception as exc:
                    log.error("Batch commit failed: %s", exc)
                    session.rollback()
                    errors += 1

        # ── Flush remaining semantic work ────────────────────────────
        if progress_callback and pending_semantic:
            progress_callback(0.9, "Computing search embeddings…")
        flush_semantic()
        try:
            session.commit()
        except Exception as exc:
            log.error("Final commit failed: %s", exc)
            session.rollback()
            errors += 1

        # ── Face identity assignment ─────────────────────────────────
        if do_faces and pending_faces:
            if progress_callback:
                progress_callback(0.92, "Recognising faces…")
            all_embs, owner = [], []
            for pidx, pf in enumerate(pending_faces):
                try:
                    embs = pf["future"].result() or []
                except Exception as exc:
                    log.warning("Face extraction failed for %s: %s", pf["filepath"], exc)
                    embs = []
                for e in embs:
                    all_embs.append(e)
                    owner.append(pidx)
            log.info("Assigning identities to %d faces across %d files.", len(all_embs), len(pending_faces))

            try:
                labels = assign_face_labels(session, all_embs)
            except Exception as exc:
                log.error("Face labelling failed: %s", exc)
                labels = ["Unknown"] * len(all_embs)

            per_file = {}
            for e, pidx, lbl in zip(all_embs, owner, labels):
                pf = pending_faces[pidx]
                session.add(FaceLink(media_id=pf["media_id"], person_label=lbl,
                                     embedding_json=json.dumps([round(float(x), 6) for x in e])))
                per_file.setdefault(pidx, [])
                if lbl not in per_file[pidx]:
                    per_file[pidx].append(lbl)

            for pidx, pf in enumerate(pending_faces):
                face_labels = per_file.get(pidx, [])
                named = [l for l in face_labels if l != "Unknown"] or face_labels
                if dest_dir:
                    p_ext = os.path.splitext(pf["filename"])[1] if pf["filename"] else None
                    final_path = compute_destination_path(
                        pf["filepath"], dest_dir, pf["dt"], pf["loc_str"],
                        named, do_date, do_location, face_folders, p_ext
                    )
                    if final_path != pf["filepath"]:
                        pending_exports.append((pf["media_id"], pf["filepath"], final_path,
                                                io_pool.submit(execute_physical_export, pf["filepath"],
                                                               final_path, action, recovery_mode)))

            try:
                session.commit()
            except Exception as exc:
                log.error("Face commit failed: %s", exc)
                session.rollback()
                errors += 1

        # ── Settle physical exports and point the DB at real files ───
        if progress_callback and pending_exports:
            progress_callback(0.97, "Finishing file copies…")
        for media_id, src, intended, fut in pending_exports:
            try:
                actual = fut.result()
            except Exception as exc:
                log.error("Copy future raised: %s", exc)
                actual = src
            if actual != intended and actual == src:
                errors += 1
            if actual != src:
                m = session.get(Media, media_id)
                if m:
                    # If another record already owns this path (identical file
                    # already in the library), keep the source path instead.
                    clash = session.query(Media.id).filter(Media.filepath == actual, Media.id != media_id).first()
                    if clash is None:
                        m.filepath = actual
        try:
            session.commit()
        except Exception as exc:
            log.error("Path update commit failed: %s", exc)
            session.rollback()
            errors += 1

        # ── Optional XMP sidecars (written next to the final file) ───
        if write_xmp:
            new_rows = session.query(Media).filter(Media.imported_at == now).all()
            for m in new_rows:
                io_pool.submit(write_xmp_sidecar, m.filepath, None, m.location_str, m.date_taken,
                               None, None, sorted({f.person_label for f in m.faces if f.person_label != "Unknown"}))

    session.close()
    log.info("Scan complete: added=%d  skipped=%d  errors=%d", added, skipped, errors)

    if progress_callback:
        progress_callback(1.0, "Scan complete.")

    msg = f"Added {added} files. Skipped {skipped} duplicates/existing."
    if errors:
        msg += f" {errors} errors — see aiphotomgr.log for details."

    return {"status": "success" if not errors else "partial", "message": msg,
            "added": added, "skipped": skipped, "errors": errors}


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
            if not send_to_trash(fpath):
                return False   # keep the record if the file couldn't be trashed
            for sc in _sidecars_for(fpath):
                send_to_trash(sc)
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

        used_names = {n for (n,) in session.query(Album.name)}
        for idx, event_photos in enumerate(events):
            if progress_callback and idx % 10 == 0:
                progress_callback(0.3 + 0.65 * idx / max(len(events), 1), f"Event album {idx+1}/{len(events)}…")
            first, last = event_photos[0], event_photos[-1]
            loc_str = next((p.location_str for p in event_photos
                            if p.location_str and p.location_str != "Unknown_Location"), None)
            city = loc_str.split("_")[0] if loc_str else None
            if first.date_taken.date() == last.date_taken.date():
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
