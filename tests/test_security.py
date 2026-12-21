import json
import os

import pytest

import security


@pytest.fixture(autouse=True)
def fresh_lock():
    security.reset()
    yield
    security.reset()


def test_set_and_verify():
    ok, _ = security.set_passphrase("Correct-Horse-9", "my hint")
    assert ok
    assert security.is_configured()
    assert security.verify("Correct-Horse-9")[0]
    assert not security.verify("wrong-Horse-9")[0]


def test_passphrase_never_stored_in_plaintext():
    security.set_passphrase("Correct-Horse-9")
    raw = open(security.credential_path(), encoding="utf-8").read()
    assert "Correct-Horse-9" not in raw
    data = json.loads(raw)
    assert data["iterations"] >= 600_000


def test_cannot_overwrite_existing_passphrase_without_old_one():
    security.set_passphrase("Correct-Horse-9")
    ok, msg = security.set_passphrase("Attacker-Pass-1")
    assert not ok
    assert security.verify("Correct-Horse-9")[0]


def test_change_requires_old_passphrase():
    security.set_passphrase("Correct-Horse-9")
    assert not security.change_passphrase("nope-Nope-1", "New-Passphrase-2")[0]
    assert security.change_passphrase("Correct-Horse-9", "New-Passphrase-2")[0]
    assert security.verify("New-Passphrase-2")[0]
    assert not security.verify("Correct-Horse-9")[0]


def test_lockout_after_repeated_failures():
    security.set_passphrase("Correct-Horse-9")
    for _ in range(5):
        security.verify("bad-Guess-0")
    assert security.remaining_lockout() > 0
    # Even the right passphrase is refused while locked out.
    ok, msg = security.verify("Correct-Horse-9")
    assert not ok and "Locked" in msg


def test_legacy_hash_is_upgraded_on_login():
    # Simulate a v1 record created with 240k iterations.
    salt = bytes(range(16))
    legacy = {
        "version": 1, "algo": "sha256", "iterations": 240_000, "salt": salt.hex(),
        "hash": security._hash("Legacy-Pass-1", salt, 240_000), "hint": "",
        "failed_attempts": 0, "locked_until": 0,
    }
    with open(security.credential_path(), "w", encoding="utf-8") as fh:
        json.dump(legacy, fh)
    assert security.verify("Legacy-Pass-1")[0]
    data = json.load(open(security.credential_path(), encoding="utf-8"))
    assert data["iterations"] == security._PBKDF2_ITERATIONS
    assert security.verify("Legacy-Pass-1")[0]


def test_disable_requires_passphrase():
    security.set_passphrase("Correct-Horse-9")
    assert not security.disable("wrong-Wrong-1")[0]
    assert security.is_configured()
    assert security.disable("Correct-Horse-9")[0]
    assert not security.is_configured()


def test_hint_cannot_contain_passphrase():
    ok, _ = security.set_passphrase("Correct-Horse-9", "it is Correct-Horse-9")
    assert not ok


@pytest.mark.parametrize("pw,ok", [
    ("short1A", False),
    ("aaaaaaaaaaaa", False),
    ("alllowercase", False),
    ("lower-and-symbols", True),
    ("correct horse battery staple", True),
    ("Mixed1234", True),
])
def test_strength_policy(pw, ok):
    assert security.validate_strength(pw)[0] is ok


def test_corrupt_file_does_not_authenticate():
    with open(security.credential_path(), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert not security.is_configured()
    assert not security.verify("anything-1A")[0]
    os.remove(security.credential_path())


def test_web_gate_has_no_unauthenticated_reset():
    src = open(os.path.join(os.path.dirname(security.__file__), "auth_gate.py"), encoding="utf-8").read()
    assert "security.reset(" not in src
    desk = open(os.path.join(os.path.dirname(security.__file__), "gui_desktop", "auth_dialog.py"),
                encoding="utf-8").read()
    assert "security.reset(" not in desk
    assert "returnPressed.connect(self.accept)" not in desk
