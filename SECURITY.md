# Security Policy

AI Photo Manager is a **local-first** application. Your photos, videos, the
search index, and all AI inference stay on your machine. Nothing is uploaded
to any server.

## Security features

| Protection | How it works |
|------------|--------------|
| **Passphrase app-lock** | All content is gated behind a passphrase. The passphrase is never stored — only a PBKDF2-HMAC-SHA256 hash with a random 16-byte salt and 240,000 iterations (`security.py`). |
| **Constant-time verification** | Hash comparison uses `hmac.compare_digest` to prevent timing attacks. |
| **Brute-force lockout** | After 5 failed attempts the app locks; the lockout duration doubles on each subsequent trip. |
| **Idle auto-lock** | The session locks automatically after 15 minutes of inactivity (`auth_gate.IDLE_LOCK_SECONDS`). |
| **Loopback-only binding** | The web server binds to `localhost` (`127.0.0.1`) only — it is never exposed to your LAN or the internet. |
| **CSRF protection** | XSRF protection and an origin-restricted cookie are enabled on every request. |
| **Restricted credential file** | `.security.json` is written atomically and `chmod 600` on POSIX systems. |
| **Local AI** | CLIP, FaceNet, and clustering run offline. No telemetry — `gatherUsageStats = false`. |

## What is *not* protected

- **The photo files themselves are not encrypted at rest.** The app-lock
  protects the UI, not the files on disk. For at-rest encryption use full-disk
  encryption (BitLocker on Windows, FileVault on macOS, LUKS on Linux).
- The SQLite index (`library.db`) is not encrypted. It contains file paths,
  detected metadata, tags, and face/CLIP embeddings — but not the images.

## Resetting a lost passphrase

The passphrase cannot be recovered (it is never stored). On the lock screen use
**"Forgot passphrase? → Reset lock"**, or delete `.security.json` from the
install directory. Your library and photos are not affected — you simply set a
new passphrase.

## Reporting a vulnerability

Please open a **private security advisory** on the GitHub repository, or email
the maintainer listed in the repo's profile. Do not file public issues for
security problems. We aim to acknowledge reports within 7 days.

## Supported versions

The latest released version receives security fixes. Older versions are not
maintained — always update to the newest release.
