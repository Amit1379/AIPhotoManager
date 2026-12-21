"""Undo journal: every kind of change can be reversed, newest first."""
import os
from datetime import timedelta

import scanner
import undo
import library_roots
from database import SessionLocal, Media, FaceLink, Album, AlbumMedia


def _import(tmp_path, make_jpeg):
    lib = tmp_path / "Pics"
    make_jpeg("a.jpg", folder=lib, pattern=1, dt_original="2021:06:01 12:00:00")
    make_jpeg("b.jpg", folder=lib / "sub", pattern=2, color=(0, 90, 200))
    make_jpeg("c.jpg", folder=lib, pattern=3, color=(20, 160, 40))
    scanner.scan_directory(str(lib), do_faces=False, process_semantic=False)
    s = SessionLocal()
    ids = sorted(m.id for m in s.query(Media))
    s.add(FaceLink(media_id=ids[0], person_label="Mum"))
    s.add(FaceLink(media_id=ids[1], person_label="Person_3"))
    alb = Album(name="Trip", album_type="custom")
    s.add(alb)
    s.flush()
    s.add_all([AlbumMedia(album_id=alb.id, media_id=i) for i in ids])
    s.commit()
    aid = alb.id
    s.close()
    return lib, ids, aid


def _media():
    s = SessionLocal()
    try:
        return {m.id: (m.filepath, m.rating, m.date_taken, sorted(f.person_label for f in m.faces))
                for m in s.query(Media)}
    finally:
        s.close()


def _album_members(aid):
    s = SessionLocal()
    try:
        return sorted(r[0] for r in s.query(AlbumMedia.media_id).filter_by(album_id=aid))
    finally:
        s.close()


def test_nothing_to_undo():
    assert undo.last() is None
    assert undo.undo_last()[0] is False


def test_rating_and_date_undo_in_order(tmp_path, make_jpeg):
    _, ids, _ = _import(tmp_path, make_jpeg)
    before = _media()
    undo.record("Rate", media_ids=ids)
    s = SessionLocal()
    for m in s.query(Media):
        m.rating = 5
    s.commit()
    s.close()
    undo.record("Shift", media_ids=ids)
    scanner.shift_dates(ids, timedelta(days=2))
    assert undo.last()["label"] == "Shift"

    assert undo.undo_last()[0]
    assert all(v[1] == 5 for v in _media().values()), "only the newest change is undone first"
    assert [v[2] for v in _media().values()] == [v[2] for v in before.values()]
    assert undo.undo_last()[0]
    assert _media() == before
    assert undo.last() is None


def test_rename_undo_moves_files_back(tmp_path, make_jpeg):
    _, ids, _ = _import(tmp_path, make_jpeg)
    before = _media()
    undo.record("Rename", media_ids=ids, moves_files=True)
    scanner.rename_by_template(ids, "new_{name}", apply=True)
    assert all(os.path.basename(v[0]).startswith("new_") for v in _media().values())
    ok, msg = undo.undo_last()
    assert ok, msg
    assert _media() == before
    assert all(os.path.exists(v[0]) for v in before.values())
    s = SessionLocal()
    for m in s.query(Media):
        assert m.filepath.endswith(m.rel_path), "relative path follows the move back"
    s.close()


def test_remove_undo_restores_records_faces_albums_and_previews(tmp_path, make_jpeg):
    _, ids, aid = _import(tmp_path, make_jpeg)
    before = _media()
    thumbs = {i: scanner.thumb_path_for(i) for i in ids}
    assert all(os.path.exists(t) for t in thumbs.values())
    undo.record("Remove 3 items from library", media_ids=ids, keep_previews=True)
    for i in ids:
        assert scanner.delete_media_record(i)
    assert _media() == {} and not any(os.path.exists(t) for t in thumbs.values())

    ok, msg = undo.undo_last()
    assert ok and "3 items are back" in msg, msg
    assert _media() == before
    assert _album_members(aid) == ids
    assert all(os.path.exists(t) for t in thumbs.values()), "previews come back too"


def test_trash_undo_restores_records_and_says_where_files_are(tmp_path, make_jpeg, monkeypatch):
    _, ids, _ = _import(tmp_path, make_jpeg)
    monkeypatch.setattr(scanner, "send_to_trash", lambda p: os.remove(p) is None)
    undo.record("Move 1 files to the Recycle Bin", media_ids=ids[:1], keep_previews=True)
    assert scanner.delete_media_record(ids[0], delete_file=True)
    ok, msg = undo.undo_last()
    assert ok and "Recycle Bin" in msg
    assert ids[0] in _media()


def test_album_delete_and_people_merge_undo(tmp_path, make_jpeg):
    _, ids, aid = _import(tmp_path, make_jpeg)
    undo.record("Delete album Trip", album_ids=[aid])
    s = SessionLocal()
    s.query(Album).filter_by(id=aid).delete()
    s.commit()
    s.close()
    assert _album_members(aid) == []
    assert undo.undo_last()[0]
    assert _album_members(aid) == ids

    undo.record("Rename Person_3 → Mum", media_ids=[ids[1]])
    scanner.merge_person_labels("Person_3", "Mum")
    assert _media()[ids[1]][3] == ["Mum"]
    assert undo.undo_last()[0]
    assert _media()[ids[1]][3] == ["Person_3"]


def test_new_album_is_removed_again_on_undo(tmp_path, make_jpeg):
    _, ids, _ = _import(tmp_path, make_jpeg)
    undo.record("Add to album", media_ids=ids, created_album="Fresh")
    s = SessionLocal()
    alb = Album(name="Fresh", album_type="custom")
    s.add(alb)
    s.flush()
    s.add_all([AlbumMedia(album_id=alb.id, media_id=i) for i in ids])
    s.commit()
    fresh_id = alb.id
    s.close()
    assert undo.undo_last()[0]
    s = SessionLocal()
    assert s.query(Album).filter_by(name="Fresh").first() is None
    assert s.query(AlbumMedia).filter_by(album_id=fresh_id).count() == 0
    s.close()


def test_relocate_undo_never_moves_files(tmp_path, make_jpeg):
    import shutil
    lib, ids, _ = _import(tmp_path, make_jpeg)
    moved = tmp_path / "Moved"
    shutil.move(str(lib), str(moved))
    rid = library_roots.summary()[0]["id"]
    undo.record("Change location", media_ids=ids, root_ids=[rid])
    assert library_roots.relocate(rid, str(moved), apply=True)["applied"]
    assert undo.undo_last()[0]
    assert library_roots.summary()[0]["path"] == os.path.realpath(lib)
    assert os.path.exists(moved / "a.jpg"), "files stay where the user put them"


def test_journal_is_capped(tmp_path, make_jpeg, monkeypatch):
    _, ids, _ = _import(tmp_path, make_jpeg)
    monkeypatch.setattr(undo, "KEEP", 3)
    for i in range(6):
        undo.record(f"step {i}", media_ids=ids[:1])
    assert [h["label"] for h in undo.history()] == ["step 5", "step 4", "step 3"]
