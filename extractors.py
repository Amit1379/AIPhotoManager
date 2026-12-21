"""
extractors.py — Metadata extraction, face detection, and robust file I/O.
Does NOT manage files or folders directly.

Face detection uses facenet-pytorch (PyTorch-native, no TensorFlow dependency).
"""

import os
import re
import struct
import hashlib
import threading
import xml.sax.saxutils as _saxutils
from datetime import datetime, timedelta, timezone

import exifread
import numpy as np

from app_logger import get_logger
from config import FACE_EPS, FACE_MIN_SAMPLES, RAW_EXTENSIONS, VIDEO_EXTENSIONS, HASH_CHUNK

log = get_logger(__name__)

# Plausible capture-date window — rejects 0000:00:00 / 1970 / far-future junk.
_MIN_YEAR, _MAX_YEAR = 1826, datetime.now().year + 1


# ── Optional format support (HEIC/AVIF via pillow-heif, RAW via rawpy) ─

_HEIF_OK = False
try:  # pragma: no cover - depends on optional package
    import pillow_heif
    pillow_heif.register_heif_opener()
    try:
        pillow_heif.register_avif_opener()
    except Exception:
        pass
    _HEIF_OK = True
except Exception:
    pass


def open_image(path):
    """
    Open any supported still image as a PIL Image.

    RAW files use the embedded preview JPEG via rawpy when available (fast,
    already colour-rendered by the camera). Raises on failure.
    """
    from PIL import Image
    ext = os.path.splitext(path)[1].lower()
    if ext in RAW_EXTENSIONS:
        try:
            import io
            import rawpy
            with rawpy.imread(path) as raw:
                try:
                    thumb = raw.extract_thumb()
                    if thumb.format == rawpy.ThumbFormat.JPEG:
                        return Image.open(io.BytesIO(thumb.data))
                    return Image.fromarray(thumb.data)
                except Exception:
                    return Image.fromarray(raw.postprocess(half_size=True, use_camera_wb=True))
        except ImportError:
            pass  # fall through: DNG/TIFF-based RAWs often open with Pillow
    img = Image.open(path)
    return img


# ── EXIF ──────────────────────────────────────────────────────────────

def get_exif_data(image_path):
    try:
        with open(image_path, 'rb') as f:
            return exifread.process_file(f, details=False)
    except Exception as exc:
        log.debug("EXIF read failed for %s: %s", image_path, exc)
        return {}


def _parse_exif_datetime(value) -> datetime | None:
    s = str(value).strip().replace('\x00', '')
    for fmt in ('%Y:%m:%d %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y:%m:%d %H:%M', '%Y:%m:%d'):
        try:
            dt = datetime.strptime(s[:len(datetime.now().strftime(fmt))], fmt)
            if _MIN_YEAR <= dt.year <= _MAX_YEAR:
                return dt
        except (ValueError, TypeError):
            continue
    return None


def extract_datetime(tags) -> datetime | None:
    """
    Full capture timestamp from EXIF.

    DateTimeOriginal (shutter press) wins over DateTimeDigitized, and both win
    over 'Image DateTime', which editors overwrite on every save.
    """
    for tag in ('EXIF DateTimeOriginal', 'EXIF DateTimeDigitized', 'Image DateTime'):
        if tag in tags:
            dt = _parse_exif_datetime(tags[tag])
            if dt:
                return dt
    return None


def extract_date(tags):
    """Return (year, month) from EXIF tags, or (None, None). (Legacy API.)"""
    dt = extract_datetime(tags)
    return (dt.year, dt.month) if dt else (None, None)


_FILENAME_DT_PATTERNS = (
    # IMG_20230514_153012, PXL_20230514_153012123, 2023-05-14 15.30.12, 20230514-153012
    re.compile(r'(?<!\d)((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[ _\-T.]?(\d{2})[-_.:]?(\d{2})[-_.:]?(\d{2})(?:\d{3})?(?!\d)'),
    re.compile(r'(?<!\d)((?:19|20)\d{2})[-_.]?(\d{2})[-_.]?(\d{2})(?!\d)'),
)


def extract_datetime_from_filename(filename) -> datetime | None:
    """Parse a capture time from common camera/phone file naming schemes."""
    for pat in _FILENAME_DT_PATTERNS:
        m = pat.search(filename)
        if not m:
            continue
        try:
            parts = [int(g) for g in m.groups()]
            dt = datetime(*parts)
            if _MIN_YEAR <= dt.year <= _MAX_YEAR:
                return dt
        except ValueError:
            continue
    return None


def extract_date_from_filename(filename):
    """Legacy API: (year, month) parsed from a filename, or (None, None)."""
    dt = extract_datetime_from_filename(filename)
    return (dt.year, dt.month) if dt else (None, None)


def _clean_str(value, limit=120) -> str | None:
    s = str(value).strip().strip('\x00').strip()
    return s[:limit] or None


def extract_camera(tags) -> dict:
    """Camera make/model/lens from EXIF (values may be None)."""
    make = _clean_str(tags['Image Make']) if 'Image Make' in tags else None
    model = _clean_str(tags['Image Model']) if 'Image Model' in tags else None
    lens = _clean_str(tags['EXIF LensModel']) if 'EXIF LensModel' in tags else None
    # Many vendors repeat the make in the model ("Canon Canon EOS R5").
    if make and model and model.lower().startswith(make.split()[0].lower()):
        make = make.split()[0]
    return {"camera_make": make, "camera_model": model, "lens_model": lens}


def _convert_to_degrees(value):
    """EXIF rational triple → decimal degrees, or None when malformed."""
    try:
        vals = value.values
        d = float(vals[0].num) / float(vals[0].den)
        m = float(vals[1].num) / float(vals[1].den) if len(vals) > 1 else 0.0
        s = float(vals[2].num) / float(vals[2].den) if len(vals) > 2 else 0.0
        return d + (m / 60.0) + (s / 3600.0)
    except (AttributeError, ZeroDivisionError, IndexError, TypeError, ValueError):
        return None


_GEO_LOCK = threading.Lock()


def reverse_geocode(lat, lon) -> str | None:
    """Offline reverse geocoding → 'City_CC' (reverse_geocoder bundles its DB)."""
    try:
        import reverse_geocoder as rg
        with _GEO_LOCK:  # rg's lazy singleton is not thread-safe on first use
            results = rg.search([(lat, lon)], mode=1, verbose=False)
        if results:
            return f"{results[0]['name']}_{results[0]['cc']}"
    except Exception as exc:
        log.debug("Reverse geocode failed: %s", exc)
    return None


def extract_gps(tags):
    """Return (lat, lon) from GPS EXIF tags, or None."""
    required = ('GPS GPSLatitude', 'GPS GPSLatitudeRef', 'GPS GPSLongitude', 'GPS GPSLongitudeRef')
    if not all(k in tags for k in required):
        return None
    lat = _convert_to_degrees(tags['GPS GPSLatitude'])
    lon = _convert_to_degrees(tags['GPS GPSLongitude'])
    if lat is None or lon is None:
        return None
    if str(tags['GPS GPSLatitudeRef'].values).upper().startswith('S'):
        lat = -lat
    if str(tags['GPS GPSLongitudeRef'].values).upper().startswith('W'):
        lon = -lon
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:  # "Null Island" — no fix recorded
        return None
    return round(lat, 6), round(lon, 6)


def extract_location(tags):
    """
    Return (city_str, lat, lon) from GPS EXIF tags, or None.
    city_str format: 'CityName_CC'  e.g. 'Paris_FR'
    """
    gps = extract_gps(tags)
    if not gps:
        return None
    lat, lon = gps
    city = reverse_geocode(lat, lon)
    return (city or "Unknown_Location"), lat, lon


# ── Video metadata ────────────────────────────────────────────────────

_QT_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)


def _mp4_creation_time(path) -> datetime | None:
    """
    Read creation_time from the 'mvhd' atom of MP4/MOV/3GP/M4V files.

    Walks top-level boxes to 'moov' without loading the file. Returns a naive
    UTC datetime, or None.
    """
    try:
        size = os.path.getsize(path)
        with open(path, 'rb') as f:
            pos = 0
            while pos + 8 <= size:
                f.seek(pos)
                hdr = f.read(8)
                if len(hdr) < 8:
                    return None
                box_size, box_type = struct.unpack('>I4s', hdr)
                header_len = 8
                if box_size == 1:
                    box_size = struct.unpack('>Q', f.read(8))[0]
                    header_len = 16
                elif box_size == 0:
                    box_size = size - pos
                if box_size < header_len:
                    return None
                if box_type == b'moov':
                    end = pos + box_size
                    inner = pos + header_len
                    while inner + 8 <= end:
                        f.seek(inner)
                        ih = f.read(8)
                        isz, ityp = struct.unpack('>I4s', ih)
                        if isz < 8:
                            return None
                        if ityp == b'mvhd':
                            version = f.read(1)[0]
                            f.read(3)  # flags
                            if version == 1:
                                secs = struct.unpack('>Q', f.read(8))[0]
                            else:
                                secs = struct.unpack('>I', f.read(4))[0]
                            if secs == 0:
                                return None
                            dt = (_QT_EPOCH + timedelta(seconds=secs)).replace(tzinfo=None)
                            return dt if _MIN_YEAR <= dt.year <= _MAX_YEAR else None
                        inner += isz
                    return None
                pos += box_size
    except Exception as exc:
        log.debug("mvhd parse failed for %s: %s", path, exc)
    return None


def extract_datetime_video(video_path) -> datetime | None:
    """Capture time for a video: container metadata → filename → file mtime."""
    dt = None
    if os.path.splitext(video_path)[1].lower() in ('.mp4', '.mov', '.m4v', '.3gp', '.3g2'):
        dt = _mp4_creation_time(video_path)
    if not dt:
        dt = extract_datetime_from_filename(os.path.basename(video_path))
    if not dt:
        try:
            dt = datetime.fromtimestamp(os.path.getmtime(video_path))
        except OSError:
            dt = None
    return dt


def extract_date_video(video_path):
    """Legacy API: (year, month) for a video, or (None, None)."""
    dt = extract_datetime_video(video_path)
    return (dt.year, dt.month) if dt else (None, None)


# ── Hashing ───────────────────────────────────────────────────────────

def file_sha256(path) -> str | None:
    """SHA-256 of a file's bytes — the exact-duplicate fingerprint."""
    try:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(HASH_CHUNK), b''):
                h.update(chunk)
        return h.hexdigest()
    except OSError as exc:
        log.debug("Hash failed for %s: %s", path, exc)
        return None


def files_identical(a, b) -> bool:
    """True only if both files exist and have identical bytes."""
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
    except OSError:
        return False
    ha = file_sha256(a)
    return ha is not None and ha == file_sha256(b)


# ── Face extraction (facenet-pytorch — no TensorFlow) ─────────────────

_MTCNN = None
_RESNET = None
_FACE_DEVICE = None
_FACE_LOCK = threading.Lock()
_FACE_MAX_SIDE = 1600   # downscale huge photos before detection (speed, same accuracy)


def _get_face_models():
    """Load and cache MTCNN detector + FaceNet embedding model (PyTorch)."""
    global _MTCNN, _RESNET, _FACE_DEVICE
    if _MTCNN is None:
        with _FACE_LOCK:
            if _MTCNN is None:
                import torch
                from facenet_pytorch import MTCNN, InceptionResnetV1
                _FACE_DEVICE = 'cuda' if torch.cuda.is_available() else 'cpu'
                _RESNET = InceptionResnetV1(pretrained='vggface2').eval().to(_FACE_DEVICE)
                _MTCNN = MTCNN(keep_all=True, device=_FACE_DEVICE, post_process=False)
                log.info("FaceNet (facenet-pytorch) loaded on %s.", _FACE_DEVICE)
    return _MTCNN, _RESNET, _FACE_DEVICE


FACE_MIN_PROB = 0.92      # MTCNN confidence below this is usually not a face
FACE_MIN_PX = 24          # faces smaller than this (in the analysed image) are unreliable


def detect_faces_pil(img):
    """
    Detect faces in an upright PIL RGB image.
    Returns [{"embedding": [512 floats], "box": [x1, y1, x2, y2] (0–1 of the
    image size), "prob": float}], or [] when none are found or on error.
    """
    try:
        import torch
        mtcnn, resnet, device = _get_face_models()
        if max(img.size) > _FACE_MAX_SIDE:
            img = img.copy()
            img.thumbnail((_FACE_MAX_SIDE, _FACE_MAX_SIDE))
        w, h = img.size
        boxes, probs = mtcnn.detect(img)
        if boxes is None:
            return []
        keep = [i for i, (b, p) in enumerate(zip(boxes, probs))
                if p is not None and p >= FACE_MIN_PROB and min(b[2] - b[0], b[3] - b[1]) >= FACE_MIN_PX]
        if not keep:
            return []
        boxes, probs = boxes[keep], probs[keep]
        faces = mtcnn.extract(img, boxes, None)
        if faces is None:
            return []
        if faces.ndim == 3:
            faces = faces.unsqueeze(0)
        faces = (faces.to(device) / 127.5) - 1.0     # InceptionResnetV1 expects [-1, 1]
        with torch.no_grad():
            embs = resnet(faces).cpu().numpy().tolist()
        out = []
        for e, b, p in zip(embs, boxes, probs):
            box = [max(0.0, float(b[0]) / w), max(0.0, float(b[1]) / h),
                   min(1.0, float(b[2]) / w), min(1.0, float(b[3]) / h)]
            out.append({"embedding": e, "box": [round(v, 4) for v in box], "prob": round(float(p), 3)})
        return out
    except Exception as exc:
        log.debug("detect_faces_pil failed: %s", exc)
        return []


def _embeddings_from_pil(img):
    """Face embeddings only (kept for callers that do not need positions)."""
    return [d["embedding"] for d in detect_faces_pil(img)]


def detect_faces(image_path):
    """Faces (embedding + position) in a still image, upright as displayed."""
    try:
        from PIL import ImageOps
        with open_image(image_path) as raw:
            img = ImageOps.exif_transpose(raw).convert('RGB')
        return detect_faces_pil(img)
    except Exception as exc:
        log.debug("Face extraction failed for %s: %s", image_path, exc)
        return []


def extract_faces_deepface(image_path):
    """Extract 512-dim face embeddings from a still image."""
    return [d["embedding"] for d in detect_faces(image_path)]


def grab_video_frame(video_path, fraction=0.5):
    """Return a PIL RGB frame at `fraction` through the video, or None."""
    import cv2
    from PIL import Image as PILImage
    cap = cv2.VideoCapture(video_path)
    try:
        if not cap.isOpened():
            return None
        fc = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if fc > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(fc * fraction))
        ret, frame = cap.read()
        if not ret:
            return None
        return PILImage.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    finally:
        cap.release()


def extract_faces_deepface_video(video_path):
    """Extract face embeddings from 3 evenly-spaced video frames."""
    embeddings = []
    for pct in (0.25, 0.50, 0.75):
        frame = grab_video_frame(video_path, pct)
        if frame is not None:
            embeddings.extend(_embeddings_from_pil(frame))
    return embeddings


def detect_faces_video(video_path):
    """Faces in a video: 3 frames, the same person kept once per frame cluster.
    Positions are dropped (they belong to one frame, not to the video)."""
    found = []
    for pct in (0.25, 0.50, 0.75):
        frame = grab_video_frame(video_path, pct)
        if frame is None:
            continue
        for d in detect_faces_pil(frame):
            v = np.asarray(d["embedding"], dtype=np.float32)
            v /= max(np.linalg.norm(v), 1e-12)
            # Same face seen in another frame → keep one.
            if any(float(v @ f["_v"]) > 0.75 for f in found):
                continue
            found.append({"embedding": d["embedding"], "box": None, "prob": d["prob"], "_v": v})
    for f in found:
        f.pop("_v")
    return found


def group_faces(embeddings):
    """Cluster face embeddings with DBSCAN. Returns integer label array."""
    if not embeddings:
        return []
    from sklearn.cluster import DBSCAN
    X = np.array(embeddings, dtype=np.float32)
    clustering = DBSCAN(eps=FACE_EPS, min_samples=FACE_MIN_SAMPLES, metric="cosine")
    clustering.fit(X)
    return clustering.labels_


# ── File I/O ──────────────────────────────────────────────────────────

def robust_copy(src, dst):
    """
    Copy src → dst chunk-by-chunk, salvaging what can be read from a failing
    drive. Returns True for a complete copy, False for partial/failed.
    """
    complete = True
    try:
        with open(src, 'rb') as fsrc, open(dst, 'wb') as fdst:
            while True:
                try:
                    chunk = fsrc.read(65536)
                except OSError as exc:
                    log.warning("Chunk read error from %s (salvaged partial file): %s", src, exc)
                    complete = False
                    break
                if not chunk:
                    break
                fdst.write(chunk)
    except Exception as exc:
        log.error("robust_copy failed %s → %s: %s", src, dst, exc)
        return False
    return complete


def detect_magic_type(filepath):
    """
    Detect file type by magic bytes for files without reliable extensions.
    Returns (media_type, canonical_extension) or (None, None).
    """
    try:
        with open(filepath, 'rb') as f:
            header = f.read(16)
    except Exception:
        return None, None

    if len(header) < 4:
        return None, None

    if header[:3] == b'\xff\xd8\xff':                         return 'photo', '.jpg'
    if header[:8] == b'\x89PNG\r\n\x1a\n':                   return 'photo', '.png'
    if header[:6] in (b'GIF87a', b'GIF89a'):                 return 'photo', '.gif'
    if header[:2] == b'BM' and len(header) >= 6:             return 'photo', '.bmp'
    if header[:4] in (b'II*\x00', b'MM\x00*'):               return 'photo', '.tiff'
    if header[:4] == b'RIFF' and header[8:12] == b'WEBP':    return 'photo', '.webp'

    if len(header) >= 12 and header[4:8] == b'ftyp':
        brand = header[8:12]
        if brand in (b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1'):
            return 'photo', '.heic'
        if brand in (b'avif', b'avis'):
            return 'photo', '.avif'
        if brand in (b'M4A ', b'M4B ', b'M4P '):
            return None, None  # audio — not a library item
        if brand in (b'qt  ',):
            return 'video', '.mov'
        if brand in (b'3gp4', b'3gp5', b'3gp6', b'3g2a'):
            return 'video', '.3gp'
        return 'video', '.mp4'

    if header[:4] == b'RIFF' and header[8:12] == b'AVI ':    return 'video', '.avi'
    if header[:4] == b'\x1a\x45\xdf\xa3':                    return 'video', '.mkv'

    return None, None


# ── Privacy: metadata stripping ───────────────────────────────────────

_STRIP_FORMATS = {'JPEG': 'JPEG', 'MPO': 'JPEG', 'PNG': 'PNG', 'WEBP': 'WEBP',
                  'TIFF': 'TIFF', 'BMP': 'BMP', 'GIF': 'GIF'}


def strip_metadata_copy(src_path: str, dst_path: str) -> bool:
    """
    Write a copy of an image to dst_path with ALL EXIF/GPS/XMP/IPTC removed.

    Pixels are re-encoded into a brand-new image object, so nothing from the
    original container survives. Orientation is baked into the pixels first so
    the stripped copy is not displayed sideways. Formats that can't be written
    (HEIC, RAW) are converted to JPEG and dst_path's extension is adjusted.

    Returns True on success. On ANY failure nothing is left at dst_path —
    never falls back to copying the original, which would leak its metadata.
    Video files are refused (return False): their metadata can't be stripped.
    """
    from PIL import Image as _PILImage, ImageOps

    ext = os.path.splitext(src_path)[1].lower()
    if ext in VIDEO_EXTENSIONS:
        return False

    try:
        with open_image(src_path) as im:
            fmt = _STRIP_FORMATS.get((im.format or '').upper())
            upright = ImageOps.exif_transpose(im)
            mode = upright.mode
            if fmt in (None, 'JPEG') and mode not in ('RGB', 'L'):
                upright = upright.convert('RGB')
            clean = _PILImage.new(upright.mode, upright.size)
            clean.paste(upright)
            if upright.mode == 'P' and upright.getpalette():
                clean.putpalette(upright.getpalette())
        if fmt is None:
            fmt = 'JPEG'
            dst_path = os.path.splitext(dst_path)[0] + '.jpg'
        save_kwargs = {}
        if fmt == 'JPEG':
            save_kwargs = {'quality': 95, 'subsampling': 0, 'optimize': True}
        # exif / icc_profile / pnginfo intentionally omitted → metadata removed
        clean.save(dst_path, format=fmt, **save_kwargs)
        return True
    except Exception as exc:
        log.error("strip_metadata_copy failed for %s: %s", src_path, exc)
        try:
            if os.path.exists(dst_path):
                os.remove(dst_path)
        except OSError:
            pass
        return False


# ── XML safety ────────────────────────────────────────────────────────

_XML_INVALID = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f]')


def xml_escape(value: str) -> str:
    """Escape a string for safe embedding in XML/XMP content (attrs too)."""
    if not value:
        return ""
    value = _XML_INVALID.sub('', str(value))
    return _saxutils.escape(value, {'"': '&quot;', "'": '&apos;'})
