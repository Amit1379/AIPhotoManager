"""Headless render of the whole Streamlit app (every tab) via AppTest."""
import os

import pytest

pytest.importorskip("streamlit.testing.v1")
from streamlit.testing.v1 import AppTest  # noqa: E402

import config  # noqa: E402
import security  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py")


@pytest.fixture(autouse=True)
def no_backfill(monkeypatch):
    monkeypatch.setattr(config, "BACKFILL_ON_STARTUP", False)
    import backfill
    monkeypatch.setattr(backfill, "BACKFILL_ON_STARTUP", False)
    security.reset()
    yield
    security.reset()


def _populate(tmp_path, make_jpeg):
    import scanner
    src = tmp_path / "src"
    make_jpeg("a.jpg", folder=src, pattern=1, dt_original="2021:06:01 12:00:00", model="Z6")
    make_jpeg("b.jpg", folder=src, pattern=2, color=(0, 90, 200), dt_original="2021:06:02 12:00:00")
    scanner.scan_directory(str(src), do_faces=False, process_semantic=False)


def test_lock_screen_blocks_content():
    security.set_passphrase("Correct-Horse-9")
    at = AppTest.from_file(APP, default_timeout=120).run()
    assert not at.exception
    assert not at.radio, "no library navigation may render before authentication"
    assert any("Unlock" in b.label for b in at.button)


def test_wrong_passphrase_stays_locked():
    security.set_passphrase("Correct-Horse-9")
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.text_input[0].input("nope-Nope-1")
    at.button[0].click().run()
    assert not at.radio
    assert any("Incorrect" in e.value for e in at.error)


def test_correct_passphrase_unlocks():
    security.set_passphrase("Correct-Horse-9")
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.text_input[0].input("Correct-Horse-9")
    at.button[0].click().run()
    assert not at.exception
    assert at.radio(key="nav").value == "Library"


PAGES = ["Library", "People", "Albums", "Places", "Import", "Insights", "Tools", "Settings"]


def test_every_page_renders_with_data(tmp_path, make_jpeg):
    _populate(tmp_path, make_jpeg)
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["auth_disabled"] = True
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert "2 items" in " ".join(m.value for m in at.markdown)
    for page in PAGES:
        at.radio(key="nav").set_value(page).run()
        assert not at.exception, (page, [e.value for e in at.exception])


def test_every_page_renders_when_empty():
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["auth_disabled"] = True
    at.run()
    assert "Your library is empty" in " ".join(m.value for m in at.markdown)
    for page in PAGES:
        at.radio(key="nav").set_value(page).run()
        assert not at.exception, (page, [e.value for e in at.exception])


def test_filters_and_select_mode(tmp_path, make_jpeg):
    _populate(tmp_path, make_jpeg)
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["auth_disabled"] = True
    at.run()
    at.selectbox(key="f_camera").set_value("Z6").run()
    assert not at.exception
    assert "1 item" in " ".join(m.value for m in at.markdown)
    at.toggle(key="lib_select").set_value(True).run()
    assert not at.exception
    assert any(k.startswith("sel_") for k in at.session_state.filtered_state)


def test_clear_filters_and_bulk_rating(tmp_path, make_jpeg):
    _populate(tmp_path, make_jpeg)
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["auth_disabled"] = True
    at.run()
    at.selectbox(key="f_camera").set_value("Z6").run()
    assert "1 item" in " ".join(m.value for m in at.markdown)
    at.button(key="lib_clear_chips").click().run()
    assert at.selectbox(key="f_camera").value is None
    assert "2 items" in " ".join(m.value for m in at.markdown)

    at.toggle(key="lib_select").set_value(True).run()
    for cb in at.checkbox:
        if str(cb.key).startswith("sel_0_"):
            cb.check()
    at.run()
    assert "2 selected" in " ".join(m.value for m in at.markdown)
    at.select_slider(key="bulk_rating").set_value(4)
    at.button(key="bulk_rate_go").click().run()
    assert not at.exception

    import database
    s = database.SessionLocal()
    try:
        assert {m.rating for m in s.query(database.Media)} == {4}
    finally:
        s.close()
    assert "0 selected" not in " ".join(m.value for m in at.markdown)
    assert not any(cb.value for cb in at.checkbox if str(cb.key).startswith("sel_"))
