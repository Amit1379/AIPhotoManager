"""
security.py — Local app-lock for AI Photo Manager.

Protects the photo library behind a passphrase so that anyone with access to
the machine (or the localhost port) cannot browse private photos without
authenticating.

Design:
  • Passphrase is never stored — only a PBKDF2-HMAC-SHA256 hash + random salt.
  • Iteration count follows OWASP guidance (600k for PBKDF2-SHA256); hashes
    created with fewer iterations are transparently upgraded on next login.
  • Constant-time comparison prevents timing attacks.
  • Brute-force protection: escalating lockout after repeated failures.
  • The lock can only be reset by deleting the credential file on disk —
    deliberately NOT from the lock screen, which would make the lock useless.
  • Stdlib-only (hashlib, hmac, secrets, json) — no extra dependencies.
"""

import os
import json
import hmac
import time
import hashlib
import secrets
import threading
from datetime import datetime, timezone

from app_logger import get_logger
from config import DATA_DIR

log = get_logger(__name__)

_SEC_PATH = os.path.join(DATA_DIR, ".security.json")

# PBKDF2 parameters — OWASP 2023 recommendation for PBKDF2-HMAC-SHA256.
_PBKDF2_ALGO = "sha256"
_PBKDF2_ITERATIONS = 600_000
_SALT_BYTES = 16

# Brute-force lockout policy
_MAX_ATTEMPTS_BEFORE_LOCK = 5
_LOCKOUT_SECONDS = 30          # base lockout, doubles each subsequent trip
_MAX_LOCKOUT_SECONDS = 60 * 60  # cap so a typo-prone owner is never locked out for days

# Serialises read-modify-write of the credential file (Streamlit runs each
# browser session in its own thread).
_file_lock = threading.RLock()


def credential_path() -> str:
    return _SEC_PATH


# ── Persistence ───────────────────────────────────────────────────────

def _load() -> dict:
    if not os.path.exists(_SEC_PATH):
        return {}
    try:
        with open(_SEC_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        log.error("Failed to read security file: %s", exc)
        return {}


def _save(data: dict) -> None:
    tmp = _SEC_PATH + ".tmp"
    try:
        # Create the temp file with owner-only permissions from the start
        # (no window where it is world-readable on POSIX).
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        # Write atomically so a crash can't corrupt the credential file.
        os.replace(tmp, _SEC_PATH)
        try:
            os.chmod(_SEC_PATH, 0o600)
        except (OSError, NotImplementedError):
            pass
    except Exception as exc:
        log.error("Failed to write security file: %s", exc)
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ── Hashing ───────────────────────────────────────────────────────────

def _hash(passphrase: str, salt: bytes, iterations: int = _PBKDF2_ITERATIONS) -> str:
    dk = hashlib.pbkdf2_hmac(_PBKDF2_ALGO, passphrase.encode("utf-8"), salt, iterations)
    return dk.hex()


def _new_record(passphrase: str, hint: str, created_at: str | None = None) -> dict:
    salt = secrets.token_bytes(_SALT_BYTES)
    return {
        "version": 2,
        "algo": _PBKDF2_ALGO,
        "iterations": _PBKDF2_ITERATIONS,
        "salt": salt.hex(),
        "hash": _hash(passphrase, salt),
        "hint": (hint or "").strip()[:120],
        "created_at": created_at or datetime.now(timezone.utc).isoformat(),
        "failed_attempts": 0,
        "locked_until": 0,
    }


# ── Public API ────────────────────────────────────────────────────────

def is_configured() -> bool:
    """True if a passphrase has been set up."""
    data = _load()
    return bool(data.get("hash") and data.get("salt"))


def set_passphrase(passphrase: str, hint: str = "") -> tuple[bool, str]:
    """
    Create the app passphrase. Refuses to overwrite an existing one —
    use change_passphrase() (which verifies the old passphrase) for that.
    Returns (ok, message).
    """
    ok, msg = validate_strength(passphrase)
    if not ok:
        return False, msg
    if hint and passphrase.lower() in hint.lower():
        return False, "The hint must not contain the passphrase."
    with _file_lock:
        if is_configured():
            return False, "A passphrase is already set. Use 'change passphrase' instead."
        _save(_new_record(passphrase, hint))
    log.info("App passphrase configured.")
    return True, "Passphrase set successfully."


def change_passphrase(old: str, new: str, hint: str = "") -> tuple[bool, str]:
    """Change the passphrase after verifying the old one."""
    if not is_configured():
        return False, "No passphrase is set yet."
    ok, msg = validate_strength(new)
    if not ok:
        return False, msg
    if hint and new.lower() in hint.lower():
        return False, "The hint must not contain the passphrase."
    with _file_lock:
        ok, msg = verify(old)
        if not ok:
            return False, msg if "Locked" in msg or "attempts" in msg else "Current passphrase is incorrect."
        _save(_new_record(new, hint))
    log.info("App passphrase changed.")
    return True, "Passphrase updated."


def verify(passphrase: str) -> tuple[bool, str]:
    """
    Check a passphrase against the stored hash.
    Honours brute-force lockout. Returns (ok, message).
    """
    if not isinstance(passphrase, str) or len(passphrase) > 1024:
        return False, "Incorrect passphrase."

    with _file_lock:
        data = _load()
        if not data.get("hash"):
            return False, "No passphrase configured."

        # Lockout check
        locked_until = float(data.get("locked_until", 0) or 0)
        now = time.time()
        if locked_until > now:
            remaining = int(locked_until - now) + 1
            return False, f"Too many attempts. Locked for {remaining}s."

        try:
            salt = bytes.fromhex(data["salt"])
            iterations = int(data.get("iterations", _PBKDF2_ITERATIONS))
        except (ValueError, TypeError):
            log.error("Credential file is malformed.")
            return False, "Credential file is corrupt — see SECURITY.md to reset."
        candidate = _hash(passphrase, salt, iterations)

        if hmac.compare_digest(candidate, str(data["hash"])):
            if iterations < _PBKDF2_ITERATIONS:
                # Transparent upgrade of legacy (weaker) hashes.
                upgraded = _new_record(passphrase, data.get("hint", ""), data.get("created_at"))
                _save(upgraded)
                log.info("Upgraded passphrase hash to %d iterations.", _PBKDF2_ITERATIONS)
            elif data.get("failed_attempts") or data.get("locked_until"):
                data["failed_attempts"] = 0
                data["locked_until"] = 0
                _save(data)
            return True, "Authenticated."

        # Failure — increment and possibly lock
        attempts = int(data.get("failed_attempts", 0) or 0) + 1
        data["failed_attempts"] = attempts
        msg = "Incorrect passphrase."
        if attempts >= _MAX_ATTEMPTS_BEFORE_LOCK:
            # Escalating lockout: doubles each time the threshold is crossed
            trips = attempts // _MAX_ATTEMPTS_BEFORE_LOCK
            lock_for = min(_LOCKOUT_SECONDS * (2 ** (trips - 1)), _MAX_LOCKOUT_SECONDS)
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
    remaining = float(data.get("locked_until", 0) or 0) - time.time()
    return max(0, int(remaining + 0.999))


def reset() -> None:
    """
    Remove the credential file entirely (factory reset of the lock).

    Never call this from an unauthenticated code path — doing so turns the
    lock into a speed bump. The supported recovery path for a forgotten
    passphrase is deleting the file by hand (requires filesystem access).
    """
    with _file_lock:
        try:
            if os.path.exists(_SEC_PATH):
                os.remove(_SEC_PATH)
            log.info("App lock reset (credential file removed).")
        except Exception as exc:
            log.error("Failed to reset app lock: %s", exc)


def disable(passphrase: str) -> tuple[bool, str]:
    """Turn the lock off after verifying the current passphrase."""
    ok, msg = verify(passphrase)
    if not ok:
        return False, msg
    reset()
    return True, "App lock disabled."


def validate_strength(passphrase: str) -> tuple[bool, str]:
    """Minimum strength policy. Returns (ok, message)."""
    if passphrase is None or len(passphrase) < 8:
        return False, "Passphrase must be at least 8 characters."
    if len(passphrase) > 256:
        return False, "Passphrase is too long (max 256)."
    if len(set(passphrase)) < 4:
        return False, "Passphrase is too repetitive."
    classes = sum([
        any(c.islower() for c in passphrase),
        any(c.isupper() for c in passphrase),
        any(c.isdigit() for c in passphrase),
        any(not c.isalnum() for c in passphrase),
    ])
    # Long passphrases (4+ words) are strong without character-class rules.
    if classes < 2 and len(passphrase) < 16:
        return False, "Use at least two of: lowercase, uppercase, digits, symbols (or 16+ characters)."
    return True, "OK"
