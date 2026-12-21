"""Date sources, approximate dates and refreshing details from files."""
from datetime import datetime

import metadata
import scanner
from database import SessionLocal, Media


def _import(tmp_path, make_jpeg):
    lib = tmp_path / "lib"
    make_jpeg("exif.jpg", folder=lib, pattern=1, dt_original="2019:05:04 10:11:12")
    make_jpeg("IMG_20200102_030405.jpg", folder=lib, pattern=2, color=(0, 90, 200))
    make_jpeg("plain.jpg", folder=lib, pattern=3, color=(20, 160, 40))
    scanner.scan_directory(str(lib), do_faces=False, process_semantic=False)
    s = SessionLocal()
    rows = {m.filename: m.id for m in s.query(Media)}
    s.close()
    return rows


def _get(mid):
    s = SessionLocal()
    try:
        m = s.get(Media, mid)
        s.expunge(m)
        return m
    finally:
        s.close()


def test_import_records_where_dates_come_from(tmp_path, make_jpeg):
    ids = _import(tmp_path, make_jpeg)
    assert _get(ids["exif.jpg"]).date_source == "exif"
    assert _get(ids["IMG_20200102_030405.jpg"]).date_source == "filename"
    assert _get(ids["plain.jpg"]).date_source is None


def test_legacy_folder_dates_are_marked_approximate(tmp_path, make_jpeg):
    ids = _import(tmp_path, make_jpeg)
    s = SessionLocal()
    s.query(Media).update({"date_source": None})
    s.get(Media, ids["plain.jpg"]).date_taken = datetime(2010, 7, 1)
    s.commit()
    s.close()
    assert metadata.classify_legacy_dates() == 3
    m = _get(ids["plain.jpg"])
    assert m.date_source == "folder" and metadata.format_date(m) == "Jul 2010 (approx.)"
    assert _get(ids["exif.jpg"]).date_source == "legacy"
    assert metadata.classify_legacy_dates() == 0, "idempotent"


def test_refresh_prefers_camera_dates_and_keeps_manual_ones(tmp_path, make_jpeg):
    ids = _import(tmp_path, make_jpeg)
    s = SessionLocal()
    a = s.get(Media, ids["exif.jpg"])
    a.date_taken, a.date_source = datetime(2019, 5, 1), "folder"
    b = s.get(Media, ids["IMG_20200102_030405.jpg"])
    b.date_taken, b.date_source = datetime(1999, 1, 1, 9), "manual"
    s.commit()
    s.close()

    res = metadata.refresh_from_files(list(ids.values()))
    assert res["checked"] == 3 and res["dates"] == 1
    assert _get(ids["exif.jpg"]).date_taken == datetime(2019, 5, 4, 10, 11, 12)
    assert _get(ids["exif.jpg"]).date_source == "exif"
    assert _get(ids["IMG_20200102_030405.jpg"]).date_taken == datetime(1999, 1, 1, 9), "your date wins"


def test_refresh_adds_gps_place_and_camera(tmp_path, make_jpeg):
    ids = _import(tmp_path, make_jpeg)
    fake = {"camera_make": "Canon", "camera_model": "EOS R5", "lat": 48.8584, "lon": 2.2945,
            "_place": "Paris_FR"}
    res = metadata.refresh_from_files([ids["plain.jpg"]], read=lambda p, t: dict(fake))
    m = _get(ids["plain.jpg"])
    assert (m.camera_model, m.location_str, m.lat) == ("EOS R5", "Paris_FR", 48.8584)
    assert res["places"] == 1 and res["cameras"] == 1


def test_refresh_skips_missing_files(tmp_path, make_jpeg):
    import os
    ids = _import(tmp_path, make_jpeg)
    os.remove(tmp_path / "lib" / "plain.jpg")
    assert ids["plain.jpg"] not in metadata.refresh_candidates()
    assert metadata.refresh_from_files([ids["plain.jpg"]])["missing"] == 1
