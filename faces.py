"""
Face review: crops, confirming and correcting faces, suggestions, and
rebuilding faces from libraries imported before face positions were stored.
"""
import json
import logging
import os
import threading

import numpy as np

from config import DATA_DIR, FACE_MATCH_DISTANCE
from database import SessionLocal, Media, FaceLink

log = logging.getLogger(__name__)

CACHE_DIR = os.path.join(DATA_DIR, ".cache")
CROP_DIR = os.path.join(CACHE_DIR, "faces")
UNKNOWN = "Unknown"
SUGGEST_DISTANCE = 0.45      # looser than auto-matching: a human confirms it
REBUILD_DISTANCE = 0.55      # matching a rebuilt face to a name the photo already had


def is_auto_label(label):
    return label == UNKNOWN or label.startswith("Person_")


def _norm(m):
    m = np.asarray(m, dtype=np.float32)
    if m.ndim == 1:
        return m / max(np.linalg.norm(m), 1e-12)
    return m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-12, None)


def _vec(emb_json):
    try:
        return _norm(json.loads(emb_json)) if emb_json else None
    except Exception:
        return None


# ── Crops ─────────────────────────────────────────────────────────────
def crop_path(face_id):
    return os.path.join(CROP_DIR, f"face_{face_id}.jpg")


def _source_image(media):
    from PIL import ImageOps
    import extractors
    for path in (media.filepath, os.path.join(CACHE_DIR, f"thumb_{media.id}.jpg")):
        if path and os.path.exists(path):
            try:
                with extractors.open_image(path) as raw:
                    return ImageOps.exif_transpose(raw).convert("RGB")
            except Exception:
                continue
    return None


def face_crop(face_id, size=160):
    """Path to a square crop of the face (made on first use), or None."""
    out = crop_path(face_id)
    if os.path.exists(out):
        return out
    s = SessionLocal()
    try:
        f = s.get(FaceLink, face_id)
        if not f or not f.bbox:
            return None
        img = _source_image(f.media)
        if img is None:
            return None
        x1, y1, x2, y2 = json.loads(f.bbox)
        w, h = img.size
        cx, cy = (x1 + x2) / 2 * w, (y1 + y2) / 2 * h
        half = max((x2 - x1) * w, (y2 - y1) * h) * 0.75      # a little context around the face
        box = (int(max(0, cx - half)), int(max(0, cy - half)), int(min(w, cx + half)), int(min(h, cy + half)))
        crop = img.crop(box)
        crop.thumbnail((size, size))
        os.makedirs(CROP_DIR, exist_ok=True)
        crop.save(out, "JPEG", quality=88)
        return out
    except Exception as exc:
        log.debug("Face crop failed for %s: %s", face_id, exc)
        return None
    finally:
        s.close()


def drop_crops(face_ids):
    for fid in face_ids:
        try:
            os.remove(crop_path(fid))
        except OSError:
            pass


# ── Queries ───────────────────────────────────────────────────────────
def faces_of(label, limit=48, offset=0, unconfirmed_first=True):
    s = SessionLocal()
    try:
        q = s.query(FaceLink).filter(FaceLink.person_label == label)
        q = q.order_by(FaceLink.bbox.is_(None),            # faces that can be shown first
                       FaceLink.confirmed.asc() if unconfirmed_first else FaceLink.confirmed.desc(),
                       FaceLink.id.desc())
        total = q.count()
        rows = [{"id": f.id, "media_id": f.media_id, "has_box": bool(f.bbox), "confirmed": bool(f.confirmed)}
                for f in q.offset(offset).limit(limit)]
        return rows, total
    finally:
        s.close()


def review_counts():
    """{'unnamed_people': n, 'unknown_faces': n, 'unconfirmed': n, 'legacy': n}"""
    from sqlalchemy import func
    s = SessionLocal()
    try:
        F = FaceLink
        return {
            "unnamed_people": s.query(func.count(func.distinct(F.person_label)))
                               .filter(F.person_label.like("Person\\_%", escape="\\")).scalar() or 0,
            "unknown_faces": s.query(func.count(F.id)).filter(F.person_label == UNKNOWN,
                                                              F.bbox.isnot(None)).scalar() or 0,
            "unconfirmed": s.query(func.count(F.id)).filter(F.confirmed == 0, F.bbox.isnot(None),
                                                            F.person_label != UNKNOWN).scalar() or 0,
            "legacy": len(legacy_media_ids()),
        }
    finally:
        s.close()


def _centroids(session, named_only=True):
    groups = {}
    q = session.query(FaceLink.person_label, FaceLink.embedding_json, FaceLink.confirmed).filter(
        FaceLink.embedding_json.isnot(None), FaceLink.person_label != UNKNOWN)
    for label, emb, conf in q:
        if named_only and is_auto_label(label):
            continue
        v = _vec(emb)
        if v is not None:
            # Faces the user confirmed count three times as much.
            groups.setdefault(label, []).extend([v] * (3 if conf else 1))
    names = list(groups)
    if not names:
        return [], None
    return names, _norm(np.vstack([np.mean(groups[n], axis=0) for n in names]))


def suggest(face_ids):
    """{face_id: (name, distance)} — the closest named person for each face, if close enough."""
    s = SessionLocal()
    try:
        names, cents = _centroids(s)
        if not names:
            return {}
        out = {}
        for f in s.query(FaceLink).filter(FaceLink.id.in_(list(face_ids))):
            v = _vec(f.embedding_json)
            if v is None:
                continue
            rejected = set(json.loads(f.rejected or "[]"))
            d = 1.0 - cents @ v
            for i in np.argsort(d):
                if names[i] in rejected or names[i] == f.person_label:
                    continue
                if d[i] <= SUGGEST_DISTANCE:
                    out[f.id] = (names[i], float(d[i]))
                break
        return out
    finally:
        s.close()


def unknown_queue(limit=36):
    """Unrecognised faces that have a crop, the ones with a suggestion first."""
    s = SessionLocal()
    try:
        ids = [i for (i,) in s.query(FaceLink.id).filter(FaceLink.person_label == UNKNOWN,
                                                        FaceLink.bbox.isnot(None))
               .order_by(FaceLink.id.desc()).limit(400)]
    finally:
        s.close()
    sug = suggest(ids)
    ids.sort(key=lambda i: (i not in sug, sug.get(i, ("", 9))[1]))
    return [{"id": i, "suggestion": sug.get(i)} for i in ids[:limit]]


# ── Changes ───────────────────────────────────────────────────────────
def set_label(face_ids, label, confirm=True):
    """Assign faces to a person (or UNKNOWN). Moving a face away from someone
    remembers that it is not them, so it is never suggested for them again."""
    label = (label or "").strip() or UNKNOWN
    s = SessionLocal()
    try:
        n = 0
        for f in s.query(FaceLink).filter(FaceLink.id.in_(list(face_ids))):
            if f.person_label != label and not is_auto_label(f.person_label):
                rej = set(json.loads(f.rejected or "[]"))
                rej.add(f.person_label)
                f.rejected = json.dumps(sorted(rej))
            f.person_label = label
            f.confirmed = 1 if (confirm and label != UNKNOWN) else 0
            n += 1
        s.commit()
        return n
    finally:
        s.close()


def confirm(face_ids):
    s = SessionLocal()
    try:
        n = (s.query(FaceLink).filter(FaceLink.id.in_(list(face_ids)))
             .update({FaceLink.confirmed: 1}, synchronize_session=False))
        s.commit()
        return n
    finally:
        s.close()


def not_a_face(face_ids):
    s = SessionLocal()
    try:
        n = s.query(FaceLink).filter(FaceLink.id.in_(list(face_ids))).delete(synchronize_session=False)
        s.commit()
    finally:
        s.close()
    drop_crops(face_ids)
    return n


def media_ids_for_faces(face_ids):
    s = SessionLocal()
    try:
        return sorted({m for (m,) in s.query(FaceLink.media_id).filter(FaceLink.id.in_(list(face_ids)))})
    finally:
        s.close()


# ── Rebuilding faces imported before 1.4 ──────────────────────────────
def _legacy_filter():
    # Pre-1.4 face records: no embedding, never confirmed. (Names typed by hand
    # are stored confirmed, so they are not mistaken for these.)
    return (FaceLink.embedding_json.is_(None), FaceLink.confirmed == 0)


def legacy_media_ids():
    """Photos with pre-1.4 face records that can be rebuilt (original or preview present)."""
    s = SessionLocal()
    try:
        rows = (s.query(Media.id, Media.filepath).join(FaceLink, FaceLink.media_id == Media.id)
                .filter(*_legacy_filter(), Media.media_type == "photo").distinct())
        return sorted(mid for mid, fp in rows
                      if os.path.exists(os.path.join(CACHE_DIR, f"thumb_{mid}.jpg")) or os.path.exists(fp))
    finally:
        s.close()


def rebuild_legacy(media_ids=None, detect=None, progress_callback=None):
    """
    Re-detect faces for photos whose face records have no embedding/position
    (imported by older versions), using the original or else the preview.
    Existing names are kept: a single-face photo anchors its person, then each
    multi-face photo's names go to the closest detected faces. A name that no
    face can be matched to stays on the photo, so no person tag is lost.
    Returns {"photos", "matched", "new_unknown", "kept_without_face", "no_source"}.
    """
    import extractors
    detect = detect or extractors.detect_faces_pil
    ids = media_ids if media_ids is not None else legacy_media_ids()
    stats = {"photos": 0, "matched": 0, "new_unknown": 0, "kept_without_face": 0, "no_source": 0}
    s = SessionLocal()
    try:
        found = {}                                   # media_id → detections
        for k, mid in enumerate(ids):
            m = s.get(Media, mid)
            if m is None or m.media_type != "photo":
                continue
            img = _source_image(m)
            if img is None:
                stats["no_source"] += 1
                continue
            found[mid] = detect(img)
            if progress_callback and k % 10 == 0:
                progress_callback(0.9 * k / max(len(ids), 1), f"Finding faces… {k:,}/{len(ids):,}")

        legacy = {}
        for f in s.query(FaceLink).filter(FaceLink.media_id.in_(list(found)), *_legacy_filter()):
            legacy.setdefault(f.media_id, []).append(f)

        # 1 — anchors: one name, one face.
        anchors = {}
        for mid, dets in found.items():
            rows = legacy.get(mid, [])
            if len(rows) == 1 and len(dets) == 1:
                anchors.setdefault(rows[0].person_label, []).append(_norm(dets[0]["embedding"]))
        names, cents = list(anchors), None
        if names:
            cents = _norm(np.vstack([np.mean(anchors[n], axis=0) for n in names]))
        # Already-known faces help too.
        known_names, known_cents = _centroids(s, named_only=False)

        def dist_to(label, v):
            if label in names:
                return float(1.0 - cents[names.index(label)] @ v)
            if label in known_names:
                return float(1.0 - known_cents[known_names.index(label)] @ v)
            return None

        for mid, dets in found.items():
            rows = list(legacy.get(mid, []))
            stats["photos"] += 1
            free = list(range(len(dets)))
            vecs = [_norm(d["embedding"]) for d in dets]
            pairs = []
            for r_i, row in enumerate(rows):
                for d_i in free:
                    d = dist_to(row.person_label, vecs[d_i])
                    if d is not None and d <= REBUILD_DISTANCE:
                        pairs.append((d, r_i, d_i))
            used_r, used_d = set(), set()
            for d, r_i, d_i in sorted(pairs):
                if r_i in used_r or d_i in used_d:
                    continue
                used_r.add(r_i)
                used_d.add(d_i)
                _fill(rows[r_i], dets[d_i])
            # One name left and one face left: they belong together.
            left_r = [i for i in range(len(rows)) if i not in used_r]
            left_d = [i for i in free if i not in used_d]
            if len(left_r) == 1 and len(left_d) == 1:
                _fill(rows[left_r[0]], dets[left_d[0]])
                used_r.add(left_r[0])
                used_d.add(left_d[0])
                left_r, left_d = [], []
            stats["matched"] += len(used_r)
            stats["kept_without_face"] += len(left_r)
            for r_i in left_r:
                rows[r_i].confirmed = 1          # a name the user gave, kept as a photo tag
            for d_i in left_d:
                d = dets[d_i]
                s.add(FaceLink(media_id=mid, person_label=UNKNOWN,
                               embedding_json=json.dumps([round(float(x), 6) for x in d["embedding"]]),
                               bbox=json.dumps(d["box"]) if d.get("box") else None))
                stats["new_unknown"] += 1
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
    if progress_callback:
        progress_callback(1.0, "Done")
    log.info("Face rebuild: %s", stats)
    return stats


def _fill(row, det):
    row.embedding_json = json.dumps([round(float(x), 6) for x in det["embedding"]])
    row.bbox = json.dumps(det["box"]) if det.get("box") else None
    drop_crops([row.id])


def auto_match_unknown():
    """Label unrecognised faces that are clearly a named person (same rule as import)."""
    s = SessionLocal()
    try:
        names, cents = _centroids(s)
        if not names:
            return 0
        n = 0
        for f in s.query(FaceLink).filter(FaceLink.person_label == UNKNOWN, FaceLink.embedding_json.isnot(None)):
            v = _vec(f.embedding_json)
            if v is None:
                continue
            rejected = set(json.loads(f.rejected or "[]"))
            d = 1.0 - cents @ v
            i = int(np.argmin(d))
            if d[i] <= FACE_MATCH_DISTANCE and names[i] not in rejected:
                f.person_label = names[i]
                n += 1
        s.commit()
        return n
    finally:
        s.close()


# ── Scanning photos that were never checked for faces ─────────────────
PREVIEW_MIN_PX = 20
_scan = {"running": False, "done": 0, "total": 0, "faces": 0, "error": None, "finished": False}
_scan_lock = threading.Lock()


def scan_candidates():
    """Photos never checked for faces (and with no face records), plus preview-only
    scans whose original is available again. Returns [(media_id, filepath)]."""
    s = SessionLocal()
    try:
        has_faces = s.query(FaceLink.media_id)
        rows = (s.query(Media.id, Media.filepath, Media.faces_scanned)
                .filter(Media.media_type == "photo")
                .filter(((Media.faces_scanned.is_(None)) & ~Media.id.in_(has_faces)) | (Media.faces_scanned == 2))
                .all())
    finally:
        s.close()
    out = []
    for mid, fp, done in rows:
        online = os.path.exists(fp)
        if done == 2 and not online:
            continue
        if online or os.path.exists(os.path.join(CACHE_DIR, f"thumb_{mid}.jpg")):
            out.append((mid, fp))
    return out


def scan_state():
    with _scan_lock:
        return dict(_scan)


def _scan_one(mid, fp):
    import extractors
    from PIL import ImageOps
    if os.path.exists(fp):
        return extractors.detect_faces(fp), 1
    old = extractors.FACE_MIN_PX
    try:
        with extractors.open_image(os.path.join(CACHE_DIR, f"thumb_{mid}.jpg")) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")
        extractors.FACE_MIN_PX = PREVIEW_MIN_PX
        return extractors.detect_faces_pil(img), 2
    except Exception:
        return [], 2
    finally:
        extractors.FACE_MIN_PX = old


def run_scan(items=None, batch=32, detect_one=None):
    """Find faces in `items` (default: scan_candidates()), labelling them like an import."""
    import scanner
    detect_one = detect_one or _scan_one
    items = scan_candidates() if items is None else items
    with _scan_lock:
        _scan.update(running=True, done=0, total=len(items), faces=0, error=None, finished=False)
    try:
        for i in range(0, len(items), batch):
            part = items[i:i + batch]
            results = [(mid, *detect_one(mid, fp)) for mid, fp in part]
            s = SessionLocal()
            try:
                # Rescanning from the original replaces the preview-quality faces.
                upgraded = [mid for mid, _, q in results if q == 1]
                if upgraded:
                    old = [f for f in s.query(FaceLink).filter(FaceLink.media_id.in_(upgraded),
                                                               FaceLink.confirmed == 0)]
                    for f in old:
                        s.delete(f)
                    s.flush()
                    drop_crops([f.id for f in old])
                embs, owners = [], []
                for mid, dets, _ in results:
                    for d in dets:
                        embs.append(d["embedding"])
                        owners.append((mid, d.get("box")))
                labels = scanner.assign_face_labels(s, embs) if embs else []
                for (mid, box), emb, lbl in zip(owners, embs, labels):
                    s.add(FaceLink(media_id=mid, person_label=lbl, bbox=json.dumps(box) if box else None,
                                   embedding_json=json.dumps([round(float(x), 6) for x in emb])))
                for mid, _, q in results:
                    m = s.get(Media, mid)
                    if m:
                        m.faces_scanned = q
                s.commit()
            except Exception:
                s.rollback()
                raise
            finally:
                s.close()
            with _scan_lock:
                _scan["done"] += len(part)
                _scan["faces"] += len(embs)
    except Exception as exc:
        log.error("Face scan failed: %s", exc)
        with _scan_lock:
            _scan["error"] = str(exc)
    finally:
        with _scan_lock:
            _scan.update(running=False, finished=True)
    return scan_state()


def start_scan():
    """Run the face scan in the background. False if one is already running."""
    with _scan_lock:
        if _scan["running"]:
            return False
        _scan["running"] = True
    threading.Thread(target=run_scan, name="face-scan", daemon=True).start()
    return True


# ── "Same person?" suggestions ────────────────────────────────────────
MERGE_DISTANCE = 0.30
_NOT_SAME = os.path.join(CACHE_DIR, "faces_not_same.json")


def _not_same():
    try:
        with open(_NOT_SAME, encoding="utf-8") as fh:
            return {tuple(sorted(p)) for p in json.load(fh)}
    except (OSError, ValueError):
        return set()


def mark_different(a, b):
    pairs = _not_same() | {tuple(sorted((a, b)))}
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(_NOT_SAME, "w", encoding="utf-8") as fh:
        json.dump(sorted(pairs), fh)


def merge_suggestions(limit=6, max_dist=MERGE_DISTANCE):
    """Pairs of face groups that are probably one person (at least one unnamed):
    [(keep, merge, distance)] — `keep` is the named or the larger group."""
    from sqlalchemy import func
    s = SessionLocal()
    try:
        names, cents = _centroids(s, named_only=False)
        if len(names) < 2:
            return []
        sizes = dict(s.query(FaceLink.person_label, func.count(FaceLink.id)).group_by(FaceLink.person_label).all())
    finally:
        s.close()
    d = 1.0 - cents @ cents.T
    np.fill_diagonal(d, 9)
    skip = _not_same()
    out, used = [], set()
    for i, j in zip(*np.unravel_index(np.argsort(d, axis=None), d.shape)):
        if d[i, j] > max_dist or len(out) >= limit:
            break
        a, b = names[i], names[j]
        if i >= j or a in used or b in used or tuple(sorted((a, b))) in skip:
            continue
        if not is_auto_label(a) and not is_auto_label(b):
            continue                       # two named people: the user decided
        keep, merge = (a, b) if (not is_auto_label(a) or (is_auto_label(b) and sizes.get(a, 0) >= sizes.get(b, 0))) \
            else (b, a)
        out.append((keep, merge, float(d[i, j])))
        used |= {a, b}
    return out


def labels_with_faces():
    """People/groups that have at least one face with a position (so a crop can be shown)."""
    s = SessionLocal()
    try:
        return {l for (l,) in s.query(FaceLink.person_label).filter(FaceLink.bbox.isnot(None)).distinct()}
    finally:
        s.close()
