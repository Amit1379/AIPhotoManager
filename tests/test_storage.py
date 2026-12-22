"""Library folders (relative paths, relocation, migration) and catalog backups."""
import os
import shutil
from datetime import datetime

import pytest

import catalog_backup
import database
import library_roots
import scanner
from database import Media, LibraryRoot, SessionLocal


@pytest.fixture(autouse=True)
def clean_backups():
    shutil.rmtree(catalog_backup.BACKUP_DIR, ignore_errors=True)
    yield
    shutil.rmtree(catalog_backup.BACKUP_DIR, ignore_errors=True)


def _scan(folder, **kw):
    return scanner.scan_directory(str(folder), do_faces=False, process_semantic=False, **kw)


def _lib(tmp_path, make_jpeg, name="Pictures"):
    lib = tmp_path / name
    make_jpeg("a.jpg", folder=lib / "2021", pattern=1, dt_original="2021:06:01 12:00:00")
    make_jpeg("b.jpg", folder=lib / "2022", pattern=2, color=(0, 90, 200))
    make_jpeg("c.jpg", folder=lib, pattern=3, color=(20, 160, 40))
    return lib


def _rows():
    s = SessionLocal()
    try:
        return {m.filename: (m.filepath, m.root_id, m.rel_path) for m in s.query(Media)}
    finally:
        s.close()


def _roots():
    s = SessionLocal()
    try:
        return [r.path for r in s.query(LibraryRoot)]
    finally:
        s.close()


# ── Relative paths ────────────────────────────────────────────────────
def test_import_registers_folder_and_relative_paths(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    assert [os.path.normcase(p) for p in _roots()] == [os.path.normcase(os.path.realpath(lib))]
    rows = _rows()
    assert rows["a.jpg"][2] == os.path.join("2021", "a.jpg")
    assert rows["c.jpg"][2] == "c.jpg"
    assert len({r[1] for r in rows.values()}) == 1


def test_organised_import_roots_at_destination(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    dest = tmp_path / "Sorted"
    _scan(lib, dest_dir=str(dest), do_date=True)
    assert [os.path.normcase(p) for p in _roots()] == [os.path.normcase(os.path.realpath(dest))]
    for fp, rid, rel in _rows().values():
        assert rid and os.path.join(str(dest), rel) == fp and os.path.exists(fp)


def test_nested_imports_share_one_folder(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib / "2021")                       # child first
    _scan(lib)                                # then its parent → merged
    assert len(_roots()) == 1
    rows = _rows()
    assert rows["a.jpg"][2] == os.path.join("2021", "a.jpg")
    _scan(lib / "2022")                       # child of an existing folder → reused
    assert len(_roots()) == 1


# ── Relocation ────────────────────────────────────────────────────────
def test_relocate_moved_folder(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    moved = tmp_path / "NewDrive" / "Photos"
    shutil.move(str(lib), str(moved))
    root_id = library_roots.summary()[0]["id"]
    assert library_roots.summary()[0]["online"] is False

    pre = library_roots.relocate(root_id, str(moved))
    assert pre["found"] == 3 and pre["total"] == 3 and not pre["applied"]
    assert scanner.check_library_health(), "preview changes nothing"

    done = library_roots.relocate(root_id, str(moved), apply=True)
    assert done["applied"]
    assert scanner.check_library_health() == []
    assert library_roots.summary()[0]["online"] is True
    assert _rows()["a.jpg"][0] == os.path.join(os.path.realpath(moved), "2021", "a.jpg")


def test_relocate_rejects_bad_targets(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    other = tmp_path / "Other"
    make_jpeg("z.jpg", folder=other)
    _scan(other)
    rid = next(f["id"] for f in library_roots.summary()
               if os.path.normcase(f["path"]) == os.path.normcase(os.path.realpath(lib)))
    assert "error" in library_roots.relocate(rid, str(tmp_path / "missing"))
    assert "overlaps" in library_roots.relocate(rid, str(other)).get("error", "")


def test_relocate_refuses_when_files_are_still_in_place(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    partial = tmp_path / "Partial"
    (partial / "2021").mkdir(parents=True)
    shutil.copy(lib / "2021" / "a.jpg", partial / "2021" / "a.jpg")
    rid = library_roots.summary()[0]["id"]
    res = library_roots.relocate(rid, str(partial), apply=True)
    assert "still at the current location" in res.get("error", "") and not res["applied"]
    assert scanner.check_library_health() == [], "nothing may be broken"


def test_rename_and_reconnect_keep_relative_paths(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    s = SessionLocal()
    ids = [m.id for m in s.query(Media)]
    s.close()
    scanner.rename_by_template(ids, "x_{name}", apply=True)
    for fp, rid, rel in _rows().values():
        assert rid and fp.endswith(rel) and os.path.basename(rel).startswith("x_")

    flat = tmp_path / "Flat"
    flat.mkdir()
    for root, _, files in os.walk(lib):
        for f in files:
            shutil.move(os.path.join(root, f), flat / f)
    scanner.relink_missing("", str(flat), apply=True)
    assert any(os.path.normcase(p) == os.path.normcase(os.path.realpath(flat)) for p in _roots())
    for fp, rid, rel in _rows().values():
        assert rid and os.path.exists(fp) and rel == os.path.basename(fp)


# ── Migration of old libraries ────────────────────────────────────────
def test_migration_assigns_folders_to_old_rows():
    s = SessionLocal()
    base = os.path.join(os.path.splitdrive(os.getcwd())[0] + os.sep, "Users", "Someone", "Downloads", "Sorted")
    for i, sub in enumerate(["2019", os.path.join("2020", "Paris"), "2021"]):
        s.add(Media(filepath=os.path.join(base, sub, f"{i}.jpg"), filename=f"{i}.jpg", media_type="photo"))
    s.add(Media(filepath=os.path.join("relative", "x.jpg"), filename="x.jpg", media_type="photo"))
    s.commit()
    # Simulate a pre-1.3 library: no folders, no relative paths.
    s.query(Media).update({"root_id": None, "rel_path": None})
    s.query(LibraryRoot).delete()
    s.commit()
    s.close()

    library_roots.assign_unrooted()
    assert [os.path.normcase(p) for p in _roots()] == [os.path.normcase(base)]
    rows = _rows()
    assert rows["1.jpg"][2] == os.path.join("2020", "Paris", "1.jpg")
    assert rows["x.jpg"][1] is None, "relative junk paths are left alone"
    assert library_roots.assign_unrooted() == 0, "idempotent"


# ── Catalog backups ───────────────────────────────────────────────────
def test_backup_and_restore_roundtrip(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    path = catalog_backup.create_backup("before-test")
    assert path and os.path.exists(path)
    assert catalog_backup.list_backups()[0]["reason"] == "before test"

    s = SessionLocal()
    s.query(Media).delete()
    s.commit()
    s.close()
    assert _rows() == {}

    ok, msg = catalog_backup.restore_backup(path)
    assert ok, msg
    assert len(_rows()) == 3
    assert any(b["reason"] == "before restore" for b in catalog_backup.list_backups()), \
        "restoring must back up the current state first"
    assert os.path.exists(lib / "c.jpg")


def test_restore_rejects_foreign_or_damaged_files(tmp_path):
    database.init_db()
    bogus = tmp_path / "library-20200101-000000-manual.db"
    bogus.write_bytes(b"not a database")
    ok, _ = catalog_backup.restore_backup(str(bogus))
    assert not ok, "only files inside the backup folder may be restored"

    os.makedirs(catalog_backup.BACKUP_DIR, exist_ok=True)
    damaged = os.path.join(catalog_backup.BACKUP_DIR, "library-20200101-000000-manual.db")
    with open(damaged, "wb") as fh:
        fh.write(b"not a database at all, just bytes" * 10)
    ok, msg = catalog_backup.restore_backup(damaged)
    assert not ok and msg


def test_backups_are_pruned_and_daily_runs_once(monkeypatch):
    database.init_db()
    monkeypatch.setattr(catalog_backup, "KEEP", 3)
    for _ in range(5):
        catalog_backup.create_backup("manual")
    assert len(catalog_backup.list_backups()) == 3
    assert catalog_backup.daily_backup() is None, "a backup already exists today"
    shutil.rmtree(catalog_backup.BACKUP_DIR)
    assert catalog_backup.daily_backup() is not None
    assert catalog_backup.list_backups()[0]["when"].date() == datetime.now().date()


def test_reset_keeps_previews_with_its_backup(tmp_path, make_jpeg):
    lib = _lib(tmp_path, make_jpeg)
    _scan(lib)
    cache = os.path.join(catalog_backup.DATA_DIR, ".cache")
    thumbs = sorted(n for n in os.listdir(cache) if n.startswith("thumb_"))
    assert thumbs
    for p in lib.rglob("*.jpg"):            # originals go offline: previews are now the only copy
        p.unlink()
    path = catalog_backup.create_backup("before-reset")
    catalog_backup.stash_previews(path, cache)
    database.reset_database()
    shutil.rmtree(cache)

    ok, msg = catalog_backup.restore_backup(path)
    assert ok, msg
    assert len(_rows()) == 3
    assert sorted(n for n in os.listdir(cache) if n.startswith("thumb_")) == thumbs


def test_packaged_build_keeps_the_library_in_local_app_data(tmp_path):
    import subprocess
    import sys
    code = ("import sys; sys.frozen = True; import config; "
            "print(config.DATA_DIR); print(config.BUNDLED_CLIP_DIR)")
    env = {k: v for k, v in os.environ.items() if k != "AIPM_DATA_DIR"}
    env["LOCALAPPDATA"] = str(tmp_path)
    out = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(__file__)),
                         env=env, capture_output=True, text=True, check=True).stdout.split("\n")
    assert out[0] == os.path.join(str(tmp_path), "AIPhotoManager")
    assert out[1].endswith(os.path.join("models", "clip"))
