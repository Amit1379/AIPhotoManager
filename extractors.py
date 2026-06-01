"""
extractors.py — Metadata extraction, face detection, and robust file I/O.
Does NOT manage files or folders directly.

Face detection uses facenet-pytorch (PyTorch-native, no TensorFlow dependency).
"""

import os
import re
import xml.sax.saxutils as _saxutils
import exifread
import reverse_geocoder as rg
import cv2
import numpy as np
from datetime import datetime
from sklearn.cluster import DBSCAN

from app_logger import get_logger
from config import FACE_EPS, FACE_MIN_SAMPLES

log = get_logger(__name__)


# ── EXIF ──────────────────────────────────────────────────────────────

def get_exif_data(image_path):
    try:
        with open(image_path, 'rb') as f:
            return exifread.process_file(f, details=False)
    except Exception as exc:
        log.warning("EXIF read failed for %s: %s", image_path, exc)
        return {}


def extract_date(tags):
    """Return (year, month) from EXIF tags, or (None, None)."""
    for tag in ('Image DateTime', 'EXIF DateTimeOriginal', 'EXIF DateTimeDigitized'):
        if tag in tags:
            try:
                dt = datetime.strptime(str(tags[tag]), '%Y:%m:%d %H:%M:%S')
                return dt.year, dt.month
            except (ValueError, TypeError):
                pass
    return None, None


def extract_date_from_filename(filename):
    """Fallback: parse YYYY-MM-DD or YYYYMMDD from filename."""
    for pat in (r'(\d{4})[_\-](\d{2})[_\-](\d{2})', r'(\d{4})(\d{2})(\d{2})'):
        m = re.search(pat, filename)
        if m:
            try:
                y, mo = int(m.group(1)), int(m.group(2))
                if 1990 <= y <= 2100 and 1 <= mo <= 12:
                    return y, mo
            except ValueError:
                pass
    return None, None


def _convert_to_degrees(value):
    try:
        d = float(value.values[0].num) / float(value.values[0].den)
        m = float(value.values[1].num) / float(value.values[1].den)
        s = float(value.values[2].num) / float(value.values[2].den)
        return d + (m / 60.0) + (s / 3600.0)
    except (AttributeError, ZeroDivisionError, IndexError):
        return 0.0


def extract_location(tags):
    """
    Return (city_str, lat, lon) from GPS EXIF tags, or None.
    city_str format: 'CityName_CC'  e.g. 'Paris_FR'
    """
    required = ('GPS GPSLatitude', 'GPS GPSLatitudeRef', 'GPS GPSLongitude', 'GPS GPSLongitudeRef')
    if not all(k in tags for k in required):
        return None
    try:
        lat = _convert_to_degrees(tags['GPS GPSLatitude'])
        if tags['GPS GPSLatitudeRef'].values[0] != 'N':
            lat = -lat
        lon = _convert_to_degrees(tags['GPS GPSLongitude'])
        if tags['GPS GPSLongitudeRef'].values[0] != 'E':
            lon = -lon
        results = rg.search((lat, lon))
        if results:
            city_str = f"{results[0]['name']}_{results[0]['cc']}"
            return city_str, round(lat, 6), round(lon, 6)
    except Exception as exc:
        log.debug("Reverse geocode failed: %s", exc)
    return None


# ── Face extraction (facenet-pytorch — no TensorFlow) ─────────────────

_MTCNN = None
_RESNET = None
_FACE_DEVICE = None


def _get_face_models():
    """Load and cache MTCNN detector + FaceNet embedding model (PyTorch)."""
    global _MTCNN, _RESNET, _FACE_DEVICE
    if _MTCNN is None:
        import torch
        from facenet_pytorch import MTCNN, InceptionResnetV1
        _FACE_DEVICE = 'cuda' if torch.cuda.is_available() else 'cpu'
        _MTCNN   = MTCNN(keep_all=True, device=_FACE_DEVICE, post_process=False)
        _RESNET  = InceptionResnetV1(pretrained='vggface2').eval().to(_FACE_DEVICE)
        log.info("FaceNet (facenet-pytorch) loaded on %s.", _FACE_DEVICE)
    return _MTCNN, _RESNET, _FACE_DEVICE


def _embeddings_from_pil(img):
    """
    Detect faces in a PIL image and return a list of 512-dim numpy embeddings.
    Returns [] if no faces found or on any error.
    """
    try:
        import torch
        from PIL import Image as _PILImage
        mtcnn, resnet, device = _get_face_models()

        # MTCNN returns a batch tensor of aligned face crops (N, 3, 160, 160) or None
        faces = mtcnn(img)
        if faces is None:
            return []

        # Normalise to [-1, 1] as expected by InceptionResnetV1
        faces = faces.to(device)
        if faces.ndim == 3:          # single face — add batch dim
            faces = faces.unsqueeze(0)
        faces = (faces / 127.5) - 1.0

        with torch.no_grad():
            embeddings = resnet(faces)          # (N, 512)
        return embeddings.cpu().numpy().tolist()
    except Exception as exc:
        log.debug("_embeddings_from_pil failed: %s", exc)
        return []


def extract_faces_deepface(image_path):
    """Extract 512-dim face embeddings from a still image."""
    try:
        from PIL import Image
        img = Image.open(image_path).convert('RGB')
        return _embeddings_from_pil(img)
    except Exception as exc:
        log.debug("Face extraction failed for %s: %s", image_path, exc)
        return []


def extract_date_video(video_path):
    """Return (year, month) from video file mtime."""
    try:
        dt = datetime.fromtimestamp(os.path.getmtime(video_path))
        return dt.year, dt.month
    except OSError:
        return None, None


def extract_faces_deepface_video(video_path):
    """Extract face embeddings from 3 evenly-spaced video frames."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []
    from PIL import Image as PILImage
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    embeddings = []
    if frame_count > 0:
        for pct in (0.25, 0.50, 0.75):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(frame_count * pct))
            ret, frame = cap.read()
            if ret:
                img = PILImage.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                embeddings.extend(_embeddings_from_pil(img))
    cap.release()
    return embeddings


def group_faces(embeddings):
    """Cluster face embeddings with DBSCAN. Returns integer label array."""
    if not embeddings:
        return []
    X = np.array(embeddings, dtype=np.float32)
    clustering = DBSCAN(eps=FACE_EPS, min_samples=FACE_MIN_SAMPLES, metric="cosine")
    clustering.fit(X)
    return clustering.labels_


# ── File I/O ──────────────────────────────────────────────────────────

def robust_copy(src, dst):
    """Copy src → dst chunk-by-chunk, salvaging partial data from corrupted drives."""
    try:
        with open(src, 'rb') as fsrc, open(dst, 'wb') as fdst:
            while True:
                try:
                    chunk = fsrc.read(65536)
                    if not chunk:
                        break
                    fdst.write(chunk)
                except OSError as exc:
                    log.warning("Chunk read error from %s (recovering): %s", src, exc)
                    break
    except Exception as exc:
        log.error("robust_copy failed %s → %s: %s", src, dst, exc)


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
    if header[:2] == b'BM':                                   return 'photo', '.bmp'
    if header[:4] in (b'II*\x00', b'MM\x00*'):               return 'photo', '.tiff'
    if header[:4] == b'RIFF' and header[8:12] == b'WEBP':    return 'photo', '.webp'

    if len(header) >= 12 and header[4:8] == b'ftyp':
        brand = header[8:12]
        if brand in (b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1'):
            return 'photo', '.heic'
        if brand in (b'isom', b'iso2', b'mp41', b'mp42', b'M4V ', b'M4A ', b'qt  ', b'avc1'):
            return 'video', '.mp4'
        return 'video', '.mp4'

    if header[:4] == b'RIFF' and header[8:12] == b'AVI ':    return 'video', '.avi'
    if header[:4] == b'\x1a\x45\xdf\xa3':                    return 'video', '.mkv'

    return None, None


# ── Privacy: metadata stripping ───────────────────────────────────────

def strip_metadata_copy(src_path: str, dst_path: str) -> bool:
    """
    Write a copy of an image to dst_path with ALL EXIF/GPS/metadata removed.

    Re-encodes the pixel data only, so location, camera, timestamps and any
    other embedded metadata are gone. Returns True on success.

    For video files (which PIL cannot re-encode) the file is copied verbatim
    and False is returned so the caller can warn the user.
    """
    from PIL import Image as _PILImage

    ext = os.path.splitext(src_path)[1].lower()
    if ext in ('.mp4', '.mov', '.avi', '.mkv', '.wmv', '.flv', '.webm', '.m4v', '.3gp'):
        try:
            robust_copy(src_path, dst_path)
        except Exception as exc:
            log.error("Video copy failed %s: %s", src_path, exc)
        return False

    try:
        with _PILImage.open(src_path) as im:
            # Drop the EXIF block by copying pixel data into a fresh image.
            clean = _PILImage.new(im.mode, im.size)
            clean.putdata(list(im.getdata()))
            save_kwargs = {}
            if im.format == 'JPEG' or ext in ('.jpg', '.jpeg'):
                save_kwargs = {'quality': 95, 'subsampling': 0}
            # exif is intentionally omitted → metadata removed
            clean.save(dst_path, format=im.format, **save_kwargs)
        return True
    except Exception as exc:
        log.error("strip_metadata_copy failed for %s: %s", src_path, exc)
        try:
            robust_copy(src_path, dst_path)
        except Exception:
            pass
        return False


# ── XML safety ────────────────────────────────────────────────────────

def xml_escape(value: str) -> str:
    """Escape a string for safe embedding in XML/XMP content."""
    return _saxutils.escape(value) if value else ""
