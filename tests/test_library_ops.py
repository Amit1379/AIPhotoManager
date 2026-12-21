"""Reconnecting moved files, bulk date shifting and rename-by-template."""
import os
import shutil
from datetime import datetime, timedelta

import database
import scanner


def _scan(folder):
    return scanner.scan_directory(str(folder), do_faces=False, process_semantic=False)


def _media():
    s = database.SessionLocal()
    try:
        return {m.filename: m for m in s.query(database.Media)}
    finally:
        s.close()


def _library(tmp_path, make_jpeg):
    lib = tmp_path / "Pictures"
    make_jpeg("a.jpg", folder=lib / "2021", pattern=1, dt_original="2021:06:01 12:00:00")
    make_jpeg("b.jpg", folder=lib / "2022", pattern=2, color=(0, 90, 200), dt_original="2022:07:02 08:30:00")
    make_jpeg("c.jpg", folder=lib / "2022", pattern=3, color=(20, 160, 40))
    _scan(lib)
    return lib


# ── Reconnect moved files ─────────────────────────────────────────────
def test_relink_same_layout(tmp_path, make_jpeg):
    lib = _library(tmp_path, make_jpeg)
    moved = tmp_path / "Drive" / "Photos"
    shutil.move(str(lib), str(moved))
    missing = scanner.check_library_health()
    assert len(missing) == 3
    assert os.path.normcase(scanner.suggest_missing_root([m["filepath"] for m in missing])) == \
        os.path.normcase(str(lib))

    preview = scanner.relink_missing(str(lib), str(moved), apply=False)
    assert preview["matched"] == 3 and preview["by_path"] == 3
    assert scanner.check_library_health() != [], "preview must not change anything"

    done = scanner.relink_missing(str(lib), str(moved), apply=True)
    assert done["matched"] == 3
    assert scanner.check_library_health() == []
    assert _media()["b.jpg"].filepath == str(moved / "2022" / "b.jpg")


def test_relink_by_name_and_size_when_layout_changed(tmp_path, make_jpeg):
    lib = _library(tmp_path, make_jpeg)
    flat = tmp_path / "Flat"
    flat.mkdir()
    for root, _, files in os.walk(lib):
        for f in files:
            shutil.move(os.path.join(root, f), flat / f)
    res = scanner.relink_missing("", str(flat), apply=True)
    assert res["matched"] == 3 and res["by_search"] == 3
    assert scanner.check_library_health() == []


def test_relink_skips_ambiguous_and_wrong_size(tmp_path, make_jpeg):
    lib = _library(tmp_path, make_jpeg)
    shutil.rmtree(lib)
    other = tmp_path / "Other"
    make_jpeg("a.jpg", folder=other, size=(10, 10))          # same name, different size
    res = scanner.relink_missing(str(lib), str(other), apply=True)
    assert res["matched"] == 0 and res["still_missing"] == 3


def test_relink_never_reuses_a_linked_file(tmp_path, make_jpeg):
    lib = _library(tmp_path, make_jpeg)
    # Remove one record's file; the folder still holds the other two (already linked).
    os.remove(lib / "2021" / "a.jpg")
    res = scanner.relink_missing(str(lib), str(lib), apply=True)
    assert res["matched"] == 0


def test_relink_rejects_missing_folder(tmp_path):
    assert "error" in scanner.relink_missing("", str(tmp_path / "nope"))


# ── Date shift ────────────────────────────────────────────────────────
def test_shift_dates(tmp_path, make_jpeg):
    _library(tmp_path, make_jpeg)
    m = _media()
    ids = [x.id for x in m.values()]
    n = scanner.shift_dates(ids, timedelta(hours=-2))
    assert n == 2, "undated items are left alone"
    after = _media()
    assert after["a.jpg"].date_taken == datetime(2021, 6, 1, 10, 0, 0)
    assert after["c.jpg"].date_taken is None or after["c.jpg"].date_taken == m["c.jpg"].date_taken


# ── Rename by template ────────────────────────────────────────────────
def test_rename_preview_and_apply(tmp_path, make_jpeg):
    lib = _library(tmp_path, make_jpeg)
    m = _media()
    a = m["a.jpg"]
    scanner.write_xmp_sidecar(a.filepath, tags_list=["x"])
    ids = [x.id for x in m.values()]

    plan = scanner.rename_by_template(ids, "{date}_{name}", apply=False)
    assert ("a.jpg", "2021-06-01_a.jpg") in plan["plan"]
    assert os.path.exists(lib / "2021" / "a.jpg"), "preview must not rename"

    res = scanner.rename_by_template(ids, "{date}_{name}", apply=True)
    assert res["renamed"] == len(plan["plan"]) and res["failed"] == 0
    new = lib / "2021" / "2021-06-01_a.jpg"
    assert new.exists() and not (lib / "2021" / "a.jpg").exists()
    assert any(p.suffix.lower() == ".xmp" and "2021-06-01_a" in p.name for p in (lib / "2021").iterdir())
    s = database.SessionLocal()
    try:
        assert s.get(database.Media, a.id).filepath == str(new)
    finally:
        s.close()
    assert scanner.check_library_health() == []


def test_rename_never_overwrites(tmp_path, make_jpeg):
    lib = _library(tmp_path, make_jpeg)
    m = _media()
    ids = [m["b.jpg"].id, m["c.jpg"].id]
    res = scanner.rename_by_template(ids, "same", apply=True)   # both in 2022/
    names = sorted(os.listdir(lib / "2022"))
    assert names == ["same.jpg", "same_2.jpg"], names
    assert res["renamed"] == 2


def test_rename_strips_unsafe_characters(tmp_path, make_jpeg):
    _library(tmp_path, make_jpeg)
    m = _media()
    plan = scanner.rename_by_template([m["a.jpg"].id], '..\\evil/<name>:{name}', apply=False)
    new = plan["plan"][0][1]
    assert "/" not in new and "\\" not in new and ":" not in new and "<" not in new
