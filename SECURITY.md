# Security Policy

AI Photo Manager is a **local-first** application. Your photos, videos, the
search index, and all AI inference stay on your machine. Nothing is uploaded
to any server.

## Security features

| Protection | How it works |
|------------|--------------|
| **Passphrase app-lock** | All content is gated behind a passphrase. The passphrase is never stored — only a PBKDF2-HMAC-SHA256 hash with a random 16-byte salt and 600,000 iterations (OWASP 2023). Older, weaker hashes are upgraded automatically on the next login (`security.py`). |
| **Constant-time verification** | Hash comparison uses `hmac.compare_digest` to prevent timing attacks. |
| **Brute-force lockout** | After 5 failed attempts the app locks; the lockout duration doubles on each subsequent trip (capped at 1 hour). |
| **No in-app reset** | The lock cannot be reset or disabled from the lock screen. Disabling it from inside the app requires the current passphrase. |
| **Idle auto-lock** | The session locks automatically after 15 minutes of inactivity (`auth_gate.IDLE_LOCK_SECONDS`). |
| **Loopback-only binding** | The web server binds to `localhost` (`127.0.0.1`) only — it is never exposed to your LAN or the internet. |
| **CSRF protection** | XSRF protection and an origin-restricted cookie are enabled on every request. |
| **Restricted credential file** | `.security.json` is written atomically (fsync + rename), created owner-only (`0600`) on POSIX, and serialised across sessions. |
| **Safe file handling** | Originals are never overwritten; moves are verified by SHA-256 before the source is removed; deletes go to the Recycle Bin. |
| **Privacy export** | Never falls back to copying an original. Videos (whose GPS cannot be stripped) are skipped. |
| **No error leakage** | Stack traces are not shown in the UI (`client.showErrorDetails = false`). |
| **Local AI** | CLIP, FaceNet, and clustering run offline. Models load from the local cache; the network is used only for the one-time model download. No telemetry — `gatherUsageStats = false`. |

## What is *not* protected

- **The photo files themselves are not encrypted at rest.** The app-lock
  protects the UI, not the files on disk. For at-rest encryption use full-disk
  encryption (BitLocker on Windows, FileVault on macOS, LUKS on Linux).
- The SQLite index (`library.db`) is not encrypted. It contains file paths,
  detected metadata, tags, and face/CLIP embeddings — but not the images.
- Catalog backups in `<data dir>/backups/` are copies of `library.db` (minus
  search vectors) and are equally unencrypted. A downloaded backup should be
  stored somewhere you trust. They are excluded from git by `.gitignore`.

## Resetting a lost passphrase

The passphrase cannot be recovered (it is never stored), and — by design —
the lock cannot be reset from the lock screen, because anyone sitting at the
computer could otherwise remove it.

To reset: close the app, delete `.security.json` from the data folder (the
install directory, or `AIPM_DATA_DIR` if you set it), and start the app again.
The lock screen's **Forgot passphrase?** section shows the exact path. Your
library and photos are not affected — you simply set a new passphrase.

## Reporting a vulnerability

Please open a **private security advisory** on the GitHub repository, or email
the maintainer listed in the repo's profile. Do not file public issues for
security problems. We aim to acknowledge reports within 7 days.

## Supported versions

The latest released version receives security fixes. Older versions are not
maintained — always update to the newest release.
