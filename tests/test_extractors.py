import os
import struct
import xml.etree.ElementTree as ET
from datetime import datetime

import pytest
from PIL import Image

import extractors


def test_datetime_original_beats_modified(make_jpeg):
    p = make_jpeg(dt_original="2019:07:04 18:30:12", dt_modified="2024:01:01 09:00:00")
    dt = extractors.extract_datetime(extractors.get_exif_data(p))
    assert dt == datetime(2019, 7, 4, 18, 30, 12)


def test_invalid_exif_date_is_rejected(make_jpeg):
    p = make_jpeg(dt_original="0000:00:00 00:00:00")
    assert extractors.extract_datetime(extractors.get_exif_data(p)) is None


@pytest.mark.parametrize("name,expected", [
    ("IMG_20230514_153012.jpg", datetime(2023, 5, 14, 15, 30, 12)),
    ("PXL_20211231_235959123.jpg", datetime(2021, 12, 31, 23, 59, 59)),
    ("2020-02-29 10.11.12.png", datetime(2020, 2, 29, 10, 11, 12)),
    ("Scan 2018-03-07.tif", datetime(2018, 3, 7)),
    ("DSC01234.JPG", None),
    ("20231340_bad.jpg", None),
])
def test_filename_dates(name, expected):
    assert extractors.extract_datetime_from_filename(name) == expected


def test_camera_fields(make_jpeg):
    p = make_jpeg(make="Canon", model="Canon EOS R5")
    cam = extractors.extract_camera(extractors.get_exif_data(p))
    assert cam["camera_model"] == "Canon EOS R5"
    assert cam["camera_make"] == "Canon"


class _R:
    def __init__(self, num, den=1):
        self.num, self.den = num, den


class _Tag:
    def __init__(self, values):
        self.values = values


def _gps(lat, lon):
    def dms(v):
        d = int(abs(v)); m = int((abs(v) - d) * 60); s = round(((abs(v) - d) * 60 - m) * 60 * 100)
        return _Tag([_R(d), _R(m), _R(s, 100)])
    return {
        "GPS GPSLatitude": dms(lat), "GPS GPSLatitudeRef": _Tag("N" if lat >= 0 else "S"),
        "GPS GPSLongitude": dms(lon), "GPS GPSLongitudeRef": _Tag("E" if lon >= 0 else "W"),
    }


def test_gps_southern_western_hemisphere():
    lat, lon = extractors.extract_gps(_gps(-33.8568, -70.6483))
    assert lat == pytest.approx(-33.8568, abs=1e-3)
    assert lon == pytest.approx(-70.6483, abs=1e-3)


def test_gps_null_island_and_malformed_rejected():
    assert extractors.extract_gps(_gps(0.0, 0.0)) is None
    bad = _gps(10, 10)
    bad["GPS GPSLatitude"] = _Tag([_R(1, 0)])
    assert extractors.extract_gps(bad) is None


def _mp4_with_mvhd(path, when: datetime, version=0):
    secs = int((when - datetime(1904, 1, 1)).total_seconds())
    if version == 0:
        body = bytes([0, 0, 0, 0]) + struct.pack(">II", secs, secs) + b"\0" * 80
    else:
        body = bytes([1, 0, 0, 0]) + struct.pack(">QQ", secs, secs) + b"\0" * 80
    mvhd = struct.pack(">I4s", 8 + len(body), b"mvhd") + body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    ftyp = struct.pack(">I4s", 16, b"ftyp") + b"isom\0\0\0\0"
    mdat = struct.pack(">I4s", 16, b"mdat") + b"\0" * 8
    with open(path, "wb") as f:
        f.write(ftyp + mdat + moov)


@pytest.mark.parametrize("version", [0, 1])
def test_video_creation_time_from_mvhd(tmp_path, version):
    p = str(tmp_path / "clip.mp4")
    _mp4_with_mvhd(p, datetime(2022, 8, 9, 10, 11, 12), version)
    assert extractors.extract_datetime_video(p) == datetime(2022, 8, 9, 10, 11, 12)


def test_video_without_metadata_falls_back(tmp_path):
    p = tmp_path / "VID_20200101_080000.mp4"
    p.write_bytes(b"\0\0\0\x10ftypisom\0\0\0\0")
    assert extractors.extract_datetime_video(str(p)) == datetime(2020, 1, 1, 8, 0, 0)


def test_strip_metadata_removes_exif_and_keeps_orientation(make_jpeg, tmp_path):
    src = make_jpeg(size=(80, 40), dt_original="2019:07:04 18:30:12", gps=(48.85, 2.35),
                    orientation=6, make="Apple", model="iPhone")
    dst = str(tmp_path / "out.jpg")
    assert extractors.strip_metadata_copy(src, dst)
    with Image.open(dst) as im:
        assert len(im.getexif()) == 0
        assert "exif" not in im.info
        assert im.size == (40, 80)       # rotated per orientation 6 → upright


def test_strip_metadata_refuses_video(tmp_path):
    src = tmp_path / "a.mp4"
    src.write_bytes(b"not really")
    dst = str(tmp_path / "b.mp4")
    assert extractors.strip_metadata_copy(str(src), dst) is False
    assert not os.path.exists(dst)


def test_strip_metadata_failure_leaves_nothing(tmp_path):
    src = tmp_path / "broken.jpg"
    src.write_bytes(b"\xff\xd8\xff garbage with GPS")
    dst = str(tmp_path / "out.jpg")
    assert extractors.strip_metadata_copy(str(src), dst) is False
    assert not os.path.exists(dst)   # never falls back to copying the original


def test_xml_escape_produces_valid_xml():
    nasty = 'Tom & "Jerry" <script>\x01 \'x\''
    doc = f"<a b=\"{extractors.xml_escape(nasty)}\">{extractors.xml_escape(nasty)}</a>"
    el = ET.fromstring(doc)
    assert el.text == nasty.replace("\x01", "")
    assert el.get("b") == nasty.replace("\x01", "")


@pytest.mark.parametrize("header,expected", [
    (b"\xff\xd8\xff\xe0" + b"\0" * 12, ("photo", ".jpg")),
    (b"\x89PNG\r\n\x1a\n" + b"\0" * 8, ("photo", ".png")),
    (b"\0\0\0\x18ftypheic" + b"\0" * 4, ("photo", ".heic")),
    (b"\0\0\0\x18ftypqt  " + b"\0" * 4, ("video", ".mov")),
    (b"\0\0\0\x18ftypM4A " + b"\0" * 4, (None, None)),
    (b"hello world, not media", (None, None)),
])
def test_magic_detection(tmp_path, header, expected):
    p = tmp_path / "blob"
    p.write_bytes(header)
    assert extractors.detect_magic_type(str(p)) == expected


def test_files_identical(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    a.write_bytes(b"x" * 100)
    b.write_bytes(b"x" * 100)
    c.write_bytes(b"y" * 100)            # same size, different bytes
    assert extractors.files_identical(str(a), str(b))
    assert not extractors.files_identical(str(a), str(c))
