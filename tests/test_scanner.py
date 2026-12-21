import json
import os
import xml.etree.ElementTree as ET
from datetime import datetime

import numpy as np

import scanner
from database import SessionLocal, Media, FaceLink, SemanticEmbedding, Album, AlbumMedia


def _scan(src, **kw):
    kw.setdefault("do_faces", False)
    kw.setdefault("process_semantic", False)
    return scanner.scan_directory(src, **kw)


def _rows():
    s = SessionLocal()
    try:
        return s.query(Media).order_by(Media.id).all()
    finally:
        s.close()


def test_basic_import_sets_ids_dates_and_thumbnails(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, dt_original="2021:06:01 12:00:00", pattern=1, make="Nikon", model="Z6")
    make_jpeg("IMG_20200102_030405.jpg", folder=src, color=(10, 200, 10), pattern=2)
    (src / "notes.txt").write_text("not media")

    res = _scan(str(src))
    assert res["status"] == "success", res
    assert res["added"] == 2

    rows = _rows()
    by_name = {m.filename: m for m in rows}
    assert by_name["a.jpg"].date_taken == datetime(2021, 6, 1, 12, 0, 0)
    assert by_name["a.jpg"].camera_model == "Z6"
    assert by_name["a.jpg"].content_hash and len(by_name["a.jpg"].content_hash) == 64
    assert by_name["IMG_20200102_030405.jpg"].date_taken == datetime(2020, 1, 2, 3, 4, 5)
    for m in rows:
        assert m.width and m.height
        assert os.path.exists(scanner.thumb_path_for(m.id)), "thumbnail must be keyed by media id"


def test_rescan_is_idempotent(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, pattern=1)
    _scan(str(src))
    res = _scan(str(src))
    assert res["added"] == 0 and res["skipped"] == 1
    assert len(_rows()) == 1


def test_exact_duplicates_skipped_but_similar_photos_kept(tmp_path, make_jpeg):
    src = tmp_path / "src"
    a = make_jpeg("a.jpg", folder=src, pattern=1)
    (src / "sub").mkdir()
    with open(a, "rb") as f:
        (src / "sub" / "copy_of_a.jpg").write_bytes(f.read())
    # Visually identical (same pHash) but different bytes — e.g. a burst shot.
    make_jpeg("burst.jpg", folder=src, pattern=1, dt_original="2020:01:01 00:00:01")
    res = _scan(str(src))
    names = sorted(m.filename for m in _rows())
    assert res["added"] == 2
    assert "burst.jpg" in names
    assert len([n for n in names if n in ("a.jpg", "copy_of_a.jpg")]) == 1


def test_copy_to_destination_never_overwrites(tmp_path, make_jpeg):
    src, dest = tmp_path / "src", tmp_path / "dest"
    p = make_jpeg("same.jpg", folder=src, pattern=1)
    # Pre-existing different file at the would-be destination, SAME SIZE.
    res_dir = dest / "Unknown_Location"
    res_dir.mkdir(parents=True)
    other = res_dir / "same.jpg"
    size = os.path.getsize(p)
    other.write_bytes(b"Z" * size)

    res = _scan(str(src), dest_dir=str(dest), do_date=False, do_location=True, action="copy")
    assert res["added"] == 1
    assert other.read_bytes() == b"Z" * size, "existing file must not be overwritten"
    m = _rows()[0]
    assert m.filepath != str(other)
    assert os.path.exists(m.filepath)
    assert os.path.exists(p), "copy must keep the original"


def test_move_relocates_and_db_points_to_new_file(tmp_path, make_jpeg):
    src, dest = tmp_path / "src", tmp_path / "dest"
    p = make_jpeg("m.jpg", folder=src, pattern=1, dt_original="2018:05:06 07:08:09")
    with open(p + ".xmp", "w") as f:
        f.write("<x/>")
    res = _scan(str(src), dest_dir=str(dest), do_date=True, do_location=False, action="move")
    assert res["status"] == "success", res
    m = _rows()[0]
    assert not os.path.exists(p)
    assert os.path.exists(m.filepath)
    assert os.path.join("2018", "May-src") in m.filepath
    assert os.path.exists(m.filepath + ".xmp"), "sidecar travels with the file"


def test_destination_inside_source_is_not_reimported(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, pattern=1)
    dest = src / "sorted"
    _scan(str(src), dest_dir=str(dest), do_date=False, do_location=True)
    res = _scan(str(src))
    assert res["added"] == 0
    assert len(_rows()) == 1


def test_xmp_sidecar_is_well_formed(tmp_path, make_jpeg):
    p = make_jpeg("x.jpg", folder=tmp_path)
    path = scanner.write_xmp_sidecar(p, location="São Paulo_BR", date_taken=datetime(2020, 1, 2, 3, 4, 5),
                                     description='Fish & "chips" <yum>', rating=4,
                                     people=["Ana & Bo"], keywords=["beach", "sun<set>"])
    root = ET.parse(path).getroot()
    text = ET.tostring(root, encoding="unicode")
    assert "Ana &amp; Bo" in text and "sun&lt;set&gt;" in text
    assert "<xmp:Rating>4</xmp:Rating>" in open(path, encoding="utf-8").read()


def test_purge_cascades_and_orphan_cleanup(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, pattern=1)
    _scan(str(src))
    s = SessionLocal()
    mid = s.query(Media.id).scalar()
    s.add_all([FaceLink(media_id=mid, person_label="Ana"),
               SemanticEmbedding(media_id=mid, embedding_json="[1, 0]")])
    alb = Album(name="A", album_type="custom")
    s.add(alb)
    s.flush()
    s.add(AlbumMedia(album_id=alb.id, media_id=mid))
    s.commit()
    s.close()

    assert scanner.purge_missing_records([mid]) == 1
    s = SessionLocal()
    assert s.query(FaceLink).count() == 0
    assert s.query(SemanticEmbedding).count() == 0
    assert s.query(AlbumMedia).count() == 0
    s.close()
    assert scanner.cleanup_orphaned_records() == (0, 0)


def test_delete_with_file_goes_to_trash_not_unlink(tmp_path, make_jpeg, monkeypatch):
    monkeypatch.setattr(scanner.sys, "platform", "linux")   # use app trash in tests
    src = tmp_path / "src"
    p = make_jpeg("a.jpg", folder=src, pattern=1)
    _scan(str(src))
    mid = _rows()[0].id
    assert scanner.delete_media_record(mid, delete_file=True)
    assert not os.path.exists(p)
    trashed = [os.path.join(r, f) for r, _, fs in os.walk(scanner._TRASH_DIR) for f in fs]
    assert any(f.endswith("a.jpg") for f in trashed)
    assert _rows() == []


def test_duplicate_groups_union_and_best_first(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("small.jpg", folder=src, pattern=1, size=(64, 48))
    make_jpeg("large.jpg", folder=src, pattern=1, size=(128, 96))
    make_jpeg("other.jpg", folder=src, pattern=5, color=(0, 0, 250))
    _scan(str(src), deduplicate=False)
    groups = scanner.find_duplicate_groups(threshold=8)
    assert len(groups) == 1
    assert [g["filename"] for g in groups[0]][0] == "large.jpg"


def test_popcount():
    x = np.array([0, 1, 0xFF, 0xFFFFFFFFFFFFFFFF], dtype=np.uint64)
    assert scanner._popcount64(x).tolist() == [0, 1, 8, 64]


def _unit(v):
    v = np.asarray(v, dtype=np.float32)
    return (v / np.linalg.norm(v)).tolist()


def test_face_labels_match_known_people_and_never_collide(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, pattern=1)
    _scan(str(src))
    mid = _rows()[0].id
    rng = np.random.default_rng(0)
    mom = rng.normal(size=512)
    stranger = rng.normal(size=512)
    s = SessionLocal()
    s.add(FaceLink(media_id=mid, person_label="Mom", embedding_json=json.dumps(_unit(mom))))
    s.add(FaceLink(media_id=mid, person_label="Person_0", embedding_json=json.dumps(_unit(rng.normal(size=512)))))
    s.commit()

    new = [_unit(mom + rng.normal(scale=0.05, size=512)),
           _unit(stranger), _unit(stranger + rng.normal(scale=0.05, size=512)),
           _unit(rng.normal(size=512))]
    labels = scanner.assign_face_labels(s, new)
    s.close()
    assert labels[0] == "Mom"
    assert labels[1] == labels[2] and labels[1] == "Person_1"   # fresh number, no clash with Person_0
    assert labels[3] == "Unknown"


def test_smart_albums_are_idempotent(tmp_path, make_jpeg):
    src = tmp_path / "src"
    for i in range(4):
        make_jpeg(f"e{i}.jpg", folder=src, pattern=i + 1, color=(i * 40, 10, 10),
                  dt_original=f"2022:03:0{i + 1} 10:00:00")
    _scan(str(src), deduplicate=False)
    r1 = scanner.create_smart_albums()
    r2 = scanner.create_smart_albums()
    assert r1["event"] == r2["event"] == 1
    s = SessionLocal()
    assert s.query(Album).filter_by(album_type="event").count() == 1
    s.close()


def test_privacy_export_skips_videos_and_strips_photos(tmp_path, make_jpeg):
    src, out = tmp_path / "src", tmp_path / "out"
    out.mkdir()
    make_jpeg("g.jpg", folder=src, gps=(48.85, 2.35), pattern=1)
    (src / "clip.mp4").write_bytes(b"\0\0\0\x10ftypisom\0\0\0\0")
    _scan(str(src))
    ids = [m.id for m in _rows()]
    res = scanner.export_privacy_copies(ids, str(out))
    assert res["stripped"] == 1 and res["videos_skipped"] == 1 and res["failed"] == 0
    assert sorted(os.listdir(out)) == ["g.jpg"]


def test_invalid_source_returns_error():
    res = scanner.scan_directory("Z:/definitely/not/here")
    assert res["status"] == "error"


def test_smart_albums_group_folder_dates_by_month(tmp_path, make_jpeg):
    from datetime import datetime as _dt
    src = tmp_path / "src"
    for i in range(6):
        make_jpeg(f"f{i}.jpg", folder=src, pattern=i + 1, color=(i * 30, 20, 20))
    _scan(str(src), deduplicate=False)
    s = SessionLocal()
    for i, m in enumerate(s.query(Media).order_by(Media.id)):
        # three photos from an "Apr 2014" folder, three from "Jun 2014"
        m.date_taken, m.date_source = _dt(2014, 4 if i < 3 else 6, 1), "folder"
    s.commit()
    s.close()
    scanner.create_smart_albums()
    s = SessionLocal()
    names = sorted(a.name for a in s.query(Album).filter_by(album_type="event"))
    s.close()
    assert names == ["📅 Apr 2014", "📅 Jun 2014"], names
