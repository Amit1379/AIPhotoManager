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
    assert not at.tabs, "no library content may render before authentication"
    assert any("Unlock" in b.label for b in at.button) or at.get("form_submit_button")


def test_wrong_passphrase_stays_locked():
    security.set_passphrase("Correct-Horse-9")
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.text_input[0].input("nope-Nope-1")
    at.button[0].click().run()
    assert not at.tabs
    assert any("Incorrect" in e.value for e in at.error)


def test_correct_passphrase_unlocks():
    security.set_passphrase("Correct-Horse-9")
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.text_input[0].input("Correct-Horse-9")
    at.button[0].click().run()
    assert not at.exception
    assert len(at.tabs) == 8


def test_all_tabs_render_with_data(tmp_path, make_jpeg):
    _populate(tmp_path, make_jpeg)
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["auth_disabled"] = True
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 8
    md = " ".join(s.value for s in at.subheader)
    assert "2 items found" in md
