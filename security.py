"""
security.py — Local app-lock for AI Photo Manager.

Protects the photo library behind a passphrase so that anyone with access to
the machine (or the localhost port) cannot browse private photos without
authenticating.

Design:
  • Passphrase is never stored — only a PBKDF2-HMAC-SHA256 hash + random salt.
  • Constant-time comparison prevents timing attacks.
  • Brute-force protection: escalating lockout after repeated failures.
  • Stdlib-only (hashlib, hmac, secrets, json) — no extra dependencies.

The credential file (.security.json) lives next to the database and is created
on first setup. Deleting it resets the lock (the photos themselves are never
encrypted by this module — see notes in README for full-disk encryption).
"""

import os
import json
import hmac
import time
import hashlib
import secrets
from datetime import datetime

from app_logger import get_logger

log = get_logger(__name__)

_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
_SEC_PATH = os.path.join(_PROJECT_DIR, ".security.json")

# PBKDF2 parameters — high iteration count for resistance to offline attack.
_PBKDF2_ALGO = "sha256"
_PBKDF2_ITERATIONS = 240_000
_SALT_BYTES = 16

# Brute-force lockout policy
_MAX_ATTEMPTS_BEFORE_LOCK = 5
_LOCKOUT_SECONDS = 30          # base lockout, doubles each subsequent trip


# ── Persistence ───────────────────────────────────────────────────────

def _load() -> dict:
    if not os.path.exists(_SEC_PATH):
        return {}
    try:
        with open(_SEC_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        log.error("Failed to read security file: %s", exc)
        return {}


def _save(data: dict) -> None:
    try:
        # Write atomically so a crash can't corrupt the credential file.
        tmp = _SEC_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, _SEC_PATH)
        # Best-effort: restrict permissions to the current user (POSIX).
        try:
            os.chmod(_SEC_PATH, 0o600)
        except (OSError, NotImplementedError):
            pass
    except Exception as exc:
        log.error("Failed to write security file: %s", exc)
        raise


# ── Hashing ───────────────────────────────────────────────────────────

def _hash(passphrase: str, salt: bytes, iterations: int = _PBKDF2_ITERATIONS) -> str:
    dk = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, passphrase.encode("utf-8"), salt, iterations)
    return dk.hex()


# ── Public API ────────────────────────────────────────────────────────

def is_configured() -> bool:
    """True if a passphrase has been set up."""
    data = _load()
    return bool(data.get("hash") and data.get("salt"))


def set_passphrase(passphrase: str, hint: str = "") -> tuple[bool, str]:
    """
    Create or replace the app passphrase.
    Returns (ok, message).
    """
    ok, msg = validate_strength(passphrase)
    if not ok:
        return False, msg

    salt = secrets.token_bytes(_SALT_BYTES)
    data = {
        "version": 1,
        "algo": _PBKDF2_ALGO,
        "iterations": _PBKDF2_ITERATIONS,
        "salt": salt.hex(),
        "hash": _hash(passphrase, salt),
        "hint": hint.strip()[:120],
        "created_at": datetime.utcnow().isoformat(),
        "failed_attempts": 0,
        "locked_until": 0,
    }
    _save(data)
    log.info("App passphrase configured.")
    return True, "Passphrase set successfully."


def change_passphrase(old: str, new: str, hint: str = "") -> tuple[bool, str]:
    """Change the passphrase after verifying the old one."""
    if not is_configured():
        return False, "No passphrase is set yet."
    ok, _ = verify(old)
    if not ok:
        return False, "Current passphrase is incorrect."
    return set_passphrase(new, hint)


def verify(passphrase: str) -> tuple[bool, str]:
    """
    Check a passphrase against the stored hash.
    Honours brute-force lockout. Returns (ok, message).
    """
    data = _load()
    if not data.get("hash"):
        return False, "No passphrase configured."

    # Lockout check
    locked_until = float(data.get("locked_until", 0))
    now = time.time()
    if locked_until > now:
        remaining = int(locked_until - now)
        return False, f"Too many attempts. Locked for {remaining}s."

    salt = bytes.fromhex(data["salt"])
    iterations = int(data.get("iterations", _PBKDF2_ITERATIONS))
    candidate = _hash(passphrase, salt, iterations)

    if hmac.compare_digest(candidate, data["hash"]):
        # Success — reset failure counter
        if data.get("failed_attempts") or data.get("locked_until"):
            data["failed_attempts"] = 0
            data["locked_until"] = 0
            _save(data)
        return True, "Authenticated."

    # Failure — increment and possibly lock
    attempts = int(data.get("failed_attempts", 0)) + 1
    data["failed_attempts"] = attempts
    msg = "Incorrect passphrase."
    if attempts >= _MAX_ATTEMPTS_BEFORE_LOCK:
        # Escalating lockout: doubles each time the threshold is crossed
        trips = attempts // _MAX_ATTEMPTS_BEFORE_LOCK
        lock_for = _LOCKOUT_SECONDS * (2 ** (trips - 1))
        data["locked_until"] = now + lock_for
        msg = f"Too many failed attempts. Locked for {lock_for}s."
        log.warning("App lock engaged after %d failed attempts.", attempts)
    _save(data)
    return False, msg


def get_hint() -> str:
    return _load().get("hint", "")


def remaining_lockout() -> int:
    """Seconds remaining on an active lockout, else 0."""
    data = _load()
    remaining = float(data.get("locked_until", 0)) - time.time()
    return max(0, int(remaining))


def reset() -> None:
    """Remove the credential file entirely (factory reset of the lock)."""
    try:
        if os.path.exists(_SEC_PATH):
            os.remove(_SEC_PATH)
        log.info("App lock reset (credential file removed).")
    except Exception as exc:
        log.error("Failed to reset app lock: %s", exc)


def validate_strength(passphrase: str) -> tuple[bool, str]:
    """Minimum strength policy. Returns (ok, message)."""
    if passphrase is None or len(passphrase) < 8:
        return False, "Passphrase must be at least 8 characters."
    if len(passphrase) > 256:
        return False, "Passphrase is too long (max 256)."
    classes = sum([
        any(c.islower() for c in passphrase),
        any(c.isupper() for c in passphrase),
        any(c.isdigit() for c in passphrase),
        any(not c.isalnum() for c in passphrase),
    ])
    if classes < 2:
        return False, "Use at least two of: lowercase, uppercase, digits, symbols."
    return True, "OK"
