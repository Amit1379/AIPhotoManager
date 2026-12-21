"""End-to-end UI flows driven through Streamlit's AppTest: every action a user
can take on each page, checked against the database and the file system."""
import os

import pytest

pytest.importorskip("streamlit.testing.v1")
from streamlit.testing.v1 import AppTest  # noqa: E402

import config  # noqa: E402
import security  # noqa: E402
import database  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


@pytest.fixture(autouse=True)
def no_backfill(monkeypatch):
    monkeypatch.setattr(config, "BACKFILL_ON_STARTUP", False)
    import backfill
    monkeypatch.setattr(backfill, "BACKFILL_ON_STARTUP", False)
    security.reset()
    yield
    security.reset()


def _app(page="Library"):
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["auth_disabled"] = True
    at.run()
    if page != "Library":
        at.radio(key="nav").set_value(page).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _text(at):
    return " ".join([m.value for m in at.markdown] + [c.value for c in at.caption]
                    + [x.value for x in at.success] + [x.value for x in at.warning]
                    + [x.value for x in at.error] + [x.value for x in at.info])


def _media():
    s = database.SessionLocal()
    try:
        return s.query(database.Media).order_by(database.Media.filename).all()
    finally:
        s.close()


def _sample(tmp_path, make_jpeg):
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, pattern=1, dt_original="2021:06:01 12:00:00", model="Z6",
              gps=(48.85, 2.35))
    make_jpeg("b.jpg", folder=src, pattern=2, color=(0, 90, 200), dt_original="2022:07:02 08:30:00")
    make_jpeg("c.jpg", folder=src, pattern=3, color=(20, 160, 40))
    return src


def _import(tmp_path, make_jpeg):
    src = _sample(tmp_path, make_jpeg)
    at = _app("Import")
    at.text_input(key="imp_src").set_value(str(src))
    at.checkbox(key="imp_faces").uncheck()
    at.checkbox(key="imp_sem").uncheck()
    at.button(key="imp_go").click().run()
    assert not at.exception, [e.value for e in at.exception]
    return at, src


# ── Import ────────────────────────────────────────────────────────────
def test_import_in_place(tmp_path, make_jpeg):
    at, src = _import(tmp_path, make_jpeg)
    assert "Added 3" in _text(at)
    media = _media()
    assert [m.filename for m in media] == ["a.jpg", "b.jpg", "c.jpg"]
    assert all(m.filepath.startswith(str(src)) for m in media), "in-place import must not move files"
    # Importing again skips everything.
    at.button(key="imp_go").click().run()
    assert "Added 0" in _text(at) or "Skipped 3" in _text(at)
    assert len(_media()) == 3


def test_import_organise_copy(tmp_path, make_jpeg):
    src = _sample(tmp_path, make_jpeg)
    dest = tmp_path / "sorted"
    at = _app("Import")
    at.text_input(key="imp_src").set_value(str(src))
    at.toggle(key="imp_org").set_value(True).run()
    at.text_input(key="imp_dest").set_value(str(dest))
    at.checkbox(key="imp_faces").uncheck()
    at.checkbox(key="imp_sem").uncheck()
    at.button(key="imp_go").click().run()
    assert not at.exception
    assert len(os.listdir(src)) == 3, "copy must keep originals"
    copied = [os.path.join(r, f) for r, _, fs in os.walk(dest) for f in fs if f.endswith(".jpg")]
    assert len(copied) == 3
    assert any(os.sep + "2021" + os.sep in p for p in copied), copied
    assert all(os.path.exists(m.filepath) and m.filepath.startswith(str(dest)) for m in _media())


def test_import_rejects_bad_folder(tmp_path):
    at = _app("Import")
    at.text_input(key="imp_src").set_value(str(tmp_path / "nope"))
    at.button(key="imp_go").click().run()
    assert "not an existing folder" in _text(at)
    assert _media() == []


# ── Library: viewer/editor, bulk actions ──────────────────────────────
def test_viewer_opens_with_editor(tmp_path, make_jpeg):
    # AppTest can't rerun a dialog on its own (a browser does), so saving is
    # covered in the browser checks; here we check the dialog renders fully.
    _import(tmp_path, make_jpeg)
    m = _media()[0]
    at = _app()
    at.button(key=f"open_{m.id}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    labels = {t.label for t in at.text_input}
    assert {"People", "Keywords", "Place"} <= labels
    assert any(b.label == "Save" for b in at.button)
    assert "Camera" in _text(at) and "Z6" in _text(at)


def test_kind_switch_and_favorites(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    s = database.SessionLocal()
    s.query(database.Media).filter_by(filename="b.jpg").update({"is_favorite": 1})
    s.commit()
    s.close()
    at = _app()
    at.segmented_control(key="lib_kind").set_value("Favorites").run()
    assert "1 item" in _text(at)
    at.segmented_control(key="lib_kind").set_value("Videos").run()
    assert "Nothing here" in _text(at)


def test_bulk_new_album_and_open_from_albums(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app()
    at.toggle(key="lib_select").set_value(True).run()
    for cb in at.checkbox:
        if str(cb.key).startswith("sel_"):
            cb.check()
    at.run()
    at.selectbox(key="bulk_album").set_value("New album…").run()
    at.text_input(key="bulk_album_new").set_value("Trip")
    at.button(key="bulk_album_go").click().run()
    assert not at.exception
    s = database.SessionLocal()
    try:
        alb = s.query(database.Album).filter_by(name="Trip").one()
        assert s.query(database.AlbumMedia).filter_by(album_id=alb.id).count() == 3
        aid = alb.id
    finally:
        s.close()
    at.radio(key="nav").set_value("Albums").run()
    assert "Trip" in _text(at)
    at.button(key=f"alb_open_{aid}").click().run()
    assert at.radio(key="nav").value == "Library"
    assert "Album: Trip" in _text(at) and "3 items" in _text(at)


def test_bulk_remove_from_library_keeps_files(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app()
    at.toggle(key="lib_select").set_value(True).run()
    first = next(cb for cb in at.checkbox if str(cb.key).startswith("sel_"))
    first.check()
    at.run()
    path = _media()[0].filepath
    at.button(key="bulk_unindex").click().run()
    assert not at.exception
    assert len(_media()) == 2
    assert os.path.exists(path), "remove from library must not delete the file"


def test_bulk_tag_and_place(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app()
    at.toggle(key="lib_select").set_value(True).run()
    for cb in at.checkbox:
        if str(cb.key).startswith("sel_"):
            cb.check()
    at.run()
    at.text_input(key="bulk_kw").set_value("family")
    at.text_input(key="bulk_place").set_value("Rome_IT")
    at.button(key="bulk_tag_go").click().run()
    assert not at.exception
    assert all("family" in (m.tags or "") and m.location_str == "Rome_IT" for m in _media())


# ── People, Places, Insights ──────────────────────────────────────────
def test_people_rename_and_view(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    s = database.SessionLocal()
    for m in s.query(database.Media):
        s.add(database.FaceLink(media_id=m.id, person_label="Person_1"))
    s.commit()
    s.close()
    at = _app("People")
    assert "Person_1" in _text(at)
    at.text_input(key="ppl_new").set_value("Mom")
    at.button(key="ppl_save").click().run()
    assert not at.exception
    assert "Mom" in _text(at) and "Person_1" not in _text(at)
    at.button(key="ppl_Mom").click().run()
    assert at.radio(key="nav").value == "Library" and "3 items" in _text(at)


def test_places_and_insights(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app("Places")
    assert not at.exception
    at.radio(key="nav").set_value("Insights").run()
    assert not at.exception
    assert any(mt.label == "Photos" and mt.value == "3" for mt in at.metric)


# ── Tools ─────────────────────────────────────────────────────────────
def test_tools_health_check_and_purge(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    os.remove(_media()[0].filepath)
    at = _app("Tools")
    at.segmented_control(key="tool_sel").set_value("Library health").run()
    next(b for b in at.button if b.label == "Run check").click().run()
    assert "1 items point to files that no longer exist" in _text(at)
    next(b for b in at.button if b.label == "Remove these from the library").click().run()
    assert len(_media()) == 2


def test_tools_duplicates_and_privacy_export(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app("Tools")
    next(b for b in at.button if b.label == "Find duplicates").click().run()
    assert not at.exception
    at.segmented_control(key="tool_sel").set_value("Share safely").run()
    at.segmented_control(key="priv_scope").set_value("All photos").run()
    out = tmp_path / "share"
    out.mkdir()
    at.text_input(key="priv_dest").set_value(str(out))
    next(b for b in at.button if b.label == "Export").click().run()
    assert not at.exception
    assert "Exported 3" in _text(at)
    from PIL import Image
    for root, _, files in os.walk(out):
        for f in files:
            with Image.open(os.path.join(root, f)) as im:
                assert not im.getexif().get_ifd(0x8825), "GPS must be stripped"


def test_tools_maintenance(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app("Tools")
    at.segmented_control(key="tool_sel").set_value("Maintenance").run()
    next(b for b in at.button if b.label == "Rebuild previews").click().run()
    assert "Rebuilt 3" in _text(at)
    next(b for b in at.button if b.label == "Clean up").click().run()
    assert "Nothing to clean" in _text(at)


# ── Settings ──────────────────────────────────────────────────────────
def test_settings_reset_requires_word(tmp_path, make_jpeg):
    _import(tmp_path, make_jpeg)
    at = _app("Settings")
    btn = next(b for b in at.button if b.label == "Reset library")
    assert btn.disabled
    at.text_input(key="confirm_reset_word").set_value("RESET").run()
    next(b for b in at.button if b.label == "Reset library").click().run()
    assert not at.exception
    assert _media() == []
    assert all(os.path.exists(p) for p in (tmp_path / "src").iterdir())


def test_settings_set_passphrase_then_locked():
    at = _app("Settings")
    next(b for b in at.button if b.label == "Set a passphrase").click().run()
    assert any("Set passphrase" in b.label for b in at.button), "should show the setup screen"


def test_tools_reconnect_moved_folder(tmp_path, make_jpeg):
    import shutil
    _, src = _import(tmp_path, make_jpeg)
    moved = tmp_path / "moved"
    shutil.move(str(src), str(moved))
    at = _app("Tools")
    at.segmented_control(key="tool_sel").set_value("Library health").run()
    next(b for b in at.button if b.label == "Run check").click().run()
    assert "3 items point to files" in _text(at)
    assert os.path.normcase(at.text_input(key="relink_old").value) == os.path.normcase(str(src))
    at.text_input(key="relink_new").set_value(str(moved))
    at.button(key="relink_preview").click().run()
    assert "Found 3 of 3" in _text(at)
    at.button(key="relink_apply").click().run()
    assert not at.exception
    assert all(os.path.exists(m.filepath) for m in _media())


def test_bulk_fix_date_and_rename(tmp_path, make_jpeg):
    _, src = _import(tmp_path, make_jpeg)
    at = _app()
    at.toggle(key="lib_select").set_value(True).run()
    for cb in at.checkbox:
        if str(cb.key).startswith("sel_"):
            cb.check()
    at.run()
    at.number_input(key="bulk_shift_hours").set_value(1)
    at.button(key="bulk_shift_go").click().run()
    assert not at.exception
    assert {m.filename: m.date_taken for m in _media()}["a.jpg"].hour == 13

    at.toggle(key="lib_select").set_value(True).run()
    for cb in at.checkbox:
        if str(cb.key).startswith("sel_"):
            cb.check()
    at.run()
    assert any("→" in c.value for c in at.caption), "rename preview should be shown"
    at.button(key="bulk_rename_go").click().run()
    assert not at.exception
    names = sorted(os.listdir(src))
    assert "2021-06-01_130000_a.jpg" in names, names
    assert all(os.path.exists(m.filepath) for m in _media())


def test_tools_library_folder_change_location(tmp_path, make_jpeg):
    import shutil
    import library_roots
    _, src = _import(tmp_path, make_jpeg)
    moved = tmp_path / "elsewhere"
    shutil.move(str(src), str(moved))
    rid = library_roots.summary()[0]["id"]
    at = _app("Tools")
    at.segmented_control(key="tool_sel").set_value("Library health").run()
    assert "Not found" in _text(at)
    at.text_input(key=f"root_new_{rid}").set_value(str(moved))
    at.button(key=f"root_check_{rid}").click().run()
    assert "3 of 3 files" in _text(at)
    at.button(key=f"root_apply_{rid}").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert all(os.path.exists(m.filepath) for m in _media())
    import catalog_backup
    assert any(b["reason"] == "before relocate" for b in catalog_backup.list_backups())


def test_settings_backup_and_restore(tmp_path, make_jpeg):
    import shutil
    import catalog_backup
    shutil.rmtree(catalog_backup.BACKUP_DIR, ignore_errors=True)
    _import(tmp_path, make_jpeg)
    at = _app("Settings")
    at.button(key="bk_now").click().run()
    assert "Backup saved" in _text(at)
    s = database.SessionLocal()
    s.query(database.Media).delete()
    s.commit()
    s.close()
    at.run()
    at.text_input(key="bk_confirm").set_value("RESTORE").run()
    at.button(key="bk_restore").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("Restored the library" in t.value for t in at.toast), "restore reports success"
    assert len(_media()) == 3
    shutil.rmtree(catalog_backup.BACKUP_DIR, ignore_errors=True)


def _many(tmp_path, make_jpeg, n):
    import scanner
    lib = tmp_path / "many"
    for i in range(n):
        make_jpeg(f"m{i:03d}.jpg", folder=lib, pattern=i % 7 + 1, color=(i * 3 % 255, 40, 90))
    scanner.scan_directory(str(lib), do_faces=False, process_semantic=False, deduplicate=False)
    return lib


def test_library_show_more_and_select_all_with_undo(tmp_path, make_jpeg):
    _many(tmp_path, make_jpeg, 34)
    n = len(_media())
    assert n > 30
    at = _app("Library")
    assert f"Show more · {n - 30} left" in [b.label for b in at.button]
    at.button(key="lib_more").click().run()
    assert not any(b.key == "lib_more" for b in at.button)

    at.toggle[0].set_value(True).run()
    at.button(key="sel_all_btn").click().run()
    assert f"{n} selected" in _text(at)
    at.select_slider(key="bulk_rating").set_value(4)
    at.button(key="bulk_rate_go").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert all(m.rating == 4 for m in _media())

    at.button(key="undo_last").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert all(not m.rating for m in _media()), "Undo puts every rating back"
    at.run()    # the app reruns itself after undo; the test harness needs a nudge
    assert not any(b.key == "undo_last" for b in at.button), "nothing left to undo"


def test_people_review_names_unknown_face(tmp_path, make_jpeg):
    import json
    _import(tmp_path, make_jpeg)
    ids = [m.id for m in _media()]
    s = database.SessionLocal()
    v = [1.0] + [0.0] * 511
    s.add(database.FaceLink(media_id=ids[0], person_label="Mum", embedding_json=json.dumps(v),
                            bbox=json.dumps([0.1, 0.1, 0.6, 0.6])))
    s.add(database.FaceLink(media_id=ids[1], person_label="Unknown", embedding_json=json.dumps(v),
                            bbox=json.dumps([0.1, 0.1, 0.6, 0.6])))
    s.query(database.Media).update({"faces_scanned": 1})
    s.commit()
    s.close()
    at = _app("People")
    at.segmented_control(key="ppl_view").set_value(at.segmented_control(key="ppl_view").options[1]).run()
    assert not at.exception, [e.value for e in at.exception]
    assert "Unrecognised faces" in _text(at)
    yes = [b for b in at.button if b.label == "Mum?"]
    assert yes, "the face is suggested as Mum"
    yes[0].click().run()
    assert not at.exception, [e.value for e in at.exception]
    s = database.SessionLocal()
    assert s.query(database.FaceLink).filter_by(person_label="Mum").count() == 2
    s.close()


def test_undo_keeps_library_filters(tmp_path, make_jpeg):
    _many(tmp_path, make_jpeg, 4)
    _import(tmp_path, make_jpeg)
    at = _app("Library")
    total = len(_media())
    at.text_input(key="f_text").set_value("m00").run()
    import re
    m = re.search(r"([\d,]+) items?<", _text(at))
    filtered = int(m.group(1).replace(",", "")) if m else None
    assert filtered and filtered < total
    at.toggle[0].set_value(True).run()
    at.button(key="sel_all_btn").click().run()
    at.select_slider(key="bulk_rating").set_value(2)
    at.button(key="bulk_rate_go").click().run()
    at.button(key="undo_last").click().run()
    assert not at.exception, [e.value for e in at.exception]
    m = re.search(r"([\d,]+) items?<", _text(at))
    assert m and int(m.group(1).replace(",", "")) == filtered, "the search filter survives Undo"


def test_people_review_stays_open_after_an_action(tmp_path, make_jpeg):
    import json
    _import(tmp_path, make_jpeg)
    ids = [m.id for m in _media()]
    s = database.SessionLocal()
    v = [1.0] + [0.0] * 511
    s.add(database.FaceLink(media_id=ids[0], person_label="Mum", embedding_json=json.dumps(v),
                            bbox=json.dumps([0.1, 0.1, 0.6, 0.6])))
    for mid in ids[1:3]:
        s.add(database.FaceLink(media_id=mid, person_label="Unknown", embedding_json=json.dumps(v),
                                bbox=json.dumps([0.1, 0.1, 0.6, 0.6])))
    s.query(database.Media).update({"faces_scanned": 1})
    s.commit()
    s.close()
    at = _app("People")
    at.segmented_control(key="ppl_view").set_value("Review").run()
    [b for b in at.button if b.label == "Mum?"][0].click().run()
    assert at.segmented_control(key="ppl_view").value == "Review"
    assert "Unrecognised faces" in _text(at), "still on Review after naming a face"


def test_reset_then_restore_picks_the_before_reset_backup(tmp_path, make_jpeg):
    import shutil
    import catalog_backup
    shutil.rmtree(catalog_backup.BACKUP_DIR, ignore_errors=True)
    _import(tmp_path, make_jpeg)
    at = _app("Settings")
    at.button(key="bk_now").click().run()
    at.button(key="bk_now").click().run()
    sb = at.selectbox(key="bk_choice")
    sb.set_value(sb.options[-1]).run()                  # the user looked at an older backup
    at.text_input(key="confirm_reset_word").set_value("RESET").run()
    [b for b in at.button if b.label == "Reset library"][0].click().run()
    assert len(_media()) == 0
    assert at.selectbox(key="bk_choice").value.endswith("before reset")
    at.text_input(key="bk_confirm").set_value("RESTORE").run()
    at.button(key="bk_restore").click().run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(_media()) == 3, "restoring the preselected backup undoes the reset"
    shutil.rmtree(catalog_backup.BACKUP_DIR, ignore_errors=True)
