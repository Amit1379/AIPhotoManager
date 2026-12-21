"""
Test configuration: every test runs against a throw-away data directory so
the real library.db, thumbnails and .security.json are never touched.
"""
import os
import sys
import tempfile

_DATA = tempfile.mkdtemp(prefix="aipm_test_")
os.environ["AIPM_DATA_DIR"] = _DATA
os.environ.setdefault("HF_HUB_OFFLINE", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def clean_db():
    """Empty every table before each test (schema stays)."""
    import database
    database.init_db()
    with database.engine.begin() as conn:
        for table in reversed(database.Base.metadata.sorted_tables):
            conn.execute(table.delete())
    import streamlit as st
    st.cache_data.clear()   # cached lookups must not leak between tests
    yield


@pytest.fixture
def data_dir():
    return _DATA


@pytest.fixture
def make_jpeg(tmp_path):
    """Factory: write a JPEG with optional EXIF fields and return its path."""
    from PIL import Image

    def _make(name="img.jpg", color=(200, 30, 30), size=(64, 48), folder=None,
              dt_original=None, dt_modified=None, orientation=None, gps=None,
              make=None, model=None, pattern=0):
        folder = folder or tmp_path
        os.makedirs(folder, exist_ok=True)
        img = Image.new("RGB", size, color)
        if pattern:
            # Draw a distinctive pattern so pHashes differ between images.
            px = img.load()
            for x in range(size[0]):
                for y in range(size[1]):
                    if ((x // (4 + pattern)) + (y // (3 + pattern))) % 2:
                        px[x, y] = (255 - color[0], 255 - color[1], 255 - color[2])
        exif = Image.Exif()
        if dt_modified:
            exif[0x0132] = dt_modified           # Image DateTime
        if make:
            exif[0x010F] = make
        if model:
            exif[0x0110] = model
        if orientation:
            exif[0x0112] = orientation
        ifd = exif.get_ifd(0x8769)
        if dt_original:
            ifd[0x9003] = dt_original            # DateTimeOriginal
        if gps:
            lat, lon = gps
            g = exif.get_ifd(0x8825)
            g[1] = "N" if lat >= 0 else "S"
            g[2] = (abs(int(lat)), int(abs(lat) * 60) % 60, 0.0)
            g[3] = "E" if lon >= 0 else "W"
            g[4] = (abs(int(lon)), int(abs(lon) * 60) % 60, 0.0)
        path = os.path.join(folder, name)
        img.save(path, "JPEG", exif=exif, quality=90)
        return path

    return _make
