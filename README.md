# AI Photo Manager 🖼️

**AI-powered photo library organiser** — sort, search, and manage thousands of photos and videos with face recognition, semantic search, duplicate detection, GPS mapping, and smart albums. Runs entirely on your local machine; no cloud, no subscriptions.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)](https://python.org)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)](#installation)
[![Release](https://img.shields.io/github/v/release/Amit1379/AIPhotoManager?include_prereleases)](https://github.com/Amit1379/AIPhotoManager/releases/latest)

---

## ✨ Features

| Feature | Description |
|---------|-------------|
| 📅 **Date sorting** | Organise by year/month from EXIF or filename; each date shows where it came from, approximate ones are marked |
| 🔍 **Semantic search** | Find photos by description ("sunset on beach") via CLIP |
| 👤 **Face recognition** | Detect and group people with FaceNet; review faces, name groups, accept "same person?" suggestions and correct mistakes |
| 📍 **GPS map** | Interactive map of all geotagged photos |
| 🔁 **Duplicate detection** | Exact duplicates blocked on import (SHA-256); near-duplicates grouped by pHash for side-by-side review with a suggested keeper |
| 🏷️ **Keywords & bulk edit** | Keywords, people, rating, location and album membership — one photo or a whole page at once |
| 🔎 **Viewer** | Full-size view with camera, lens, dimensions, GPS and date details |
| 📂 **Albums** | Your own albums plus auto-generated event and person albums; export any album as a ZIP |
| 👀 **Folder watcher** | Auto-import new photos as they arrive |
| 🩺 **Library health** | Find missing files, orphaned records, broken thumbnails |
| 🎬 **Video support** | Thumbnails, date, and face extraction from video files |
| 🗺️ **XMP sidecars** | Lightroom/digiKam-compatible rating, keywords, people, date and location; sidecars travel with moved files |
| 🗑️ **Safe by design** | Never overwrites originals, verifies moves by hash, deletes go to the Recycle Bin |
| ↩️ **Undo & backups** | Undo any change (Ctrl+Z), automatic catalog backups with restore, library folders that can be relocated in one step |
| ⭐ **Favorites & ratings** | Star your best shots (0–5) and filter to favorites only |
| 🕒 **Timeline** | Browse your library by year/month with activity charts |
| 🛡️ **Privacy export** | Export copies with all EXIF/GPS metadata stripped before sharing |
| 🔒 **App lock** | Passphrase lock for the app, with brute-force lockout and idle auto-lock (it does not encrypt files — see below) |

> All AI runs **100% locally** — CLIP, FaceNet, and face clustering never send data anywhere.

## 🔒 Security & Privacy

- **Passphrase app-lock** — PBKDF2-hashed (600k iterations), constant-time verify, escalating brute-force lockout, 15-minute idle auto-lock, no reset from the lock screen.
- **Loopback-only** — the server binds to `localhost`, so it is not reachable from your network.
  Other accounts and programs on the same computer can reach that port — that is what the lock is for.
- **What the lock does not do** — photo files, `library.db`, previews and catalog backups are stored
  unencrypted. Anyone who can read your Windows account's files can read them; use BitLocker
  (or FileVault / LUKS) and a separate OS account for real protection at rest.
- **No telemetry, no cloud** — usage stats are off; AI models load from the local cache after a one-time download.

How it compares with Lightroom, digiKam, Immich and PhotoPrism: [docs/COMPARISON.md](docs/COMPARISON.md).

See [SECURITY.md](SECURITY.md) for the full security model and the
reset-passphrase procedure.

---

## 🚀 Quick Start (Windows — recommended)

1. **Download** [AIPhotoManager-1.5.1-win-x64.zip](https://github.com/Amit1379/AIPhotoManager/releases/download/v1.5.1/AIPhotoManager-1.5.1-win-x64.zip) (816 MB) from the [v1.5.1 release](https://github.com/Amit1379/AIPhotoManager/releases/tag/v1.5.1)
2. **Unzip** it anywhere and run `AIPhotoManager\AIPhotoManager.exe` — keep the whole folder together
3. Your browser opens automatically at `http://localhost:8501`; closing the small control window stops the app

No Python and no downloads needed — the AI models are bundled, so it works offline from the first launch.
Windows 10 (2004) or later, x64.

---

## 💻 Installation

### Windows

| Download | |
|---|---|
| [AIPhotoManager-1.5.1-win-x64.zip](https://github.com/Amit1379/AIPhotoManager/releases/download/v1.5.1/AIPhotoManager-1.5.1-win-x64.zip) | Portable — unzip and run `AIPhotoManager.exe` |
| [AIPhotoManager-1.5.1.0.msix](https://github.com/Amit1379/AIPhotoManager/releases/download/v1.5.1/AIPhotoManager-1.5.1.0.msix) | Installer with a Start-menu entry and clean uninstall |
| [AIPhotoManager-test.cer](https://github.com/Amit1379/AIPhotoManager/releases/download/v1.5.1/AIPhotoManager-test.cer) | Certificate the MSIX is signed with |
| [SHA256SUMS.txt](https://github.com/Amit1379/AIPhotoManager/releases/download/v1.5.1/SHA256SUMS.txt) | Checksums |

The MSIX is signed with a **self-signed test certificate**, so Windows only installs it after you trust
that certificate (use the zip if you'd rather not). In an administrator PowerShell:

```powershell
Import-Certificate -FilePath .\AIPhotoManager-test.cer -CertStoreLocation Cert:\LocalMachine\TrustedPeople
Add-AppxPackage .\AIPhotoManager-1.5.1.0.msix
```

Uninstall from Settings → Apps. Your library is kept.

### macOS
```bash
git clone https://github.com/Amit1379/AIPhotoManager.git
cd AIPhotoManager
chmod +x build/install_macos.sh
./build/install_macos.sh
```
Opens as `/Applications/AiPhotoManager.app`.

### Linux
```bash
git clone https://github.com/Amit1379/AIPhotoManager.git
cd AIPhotoManager
chmod +x build/install_linux.sh
./build/install_linux.sh
```
Adds to your app launcher as **AI Photo Manager**. Also available on PATH as `AiPhotoManager`.

### Developer / manual setup
```bash
git clone https://github.com/Amit1379/AIPhotoManager.git
cd AIPhotoManager
python -m venv venv

# Windows
venv\Scripts\pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
venv\Scripts\streamlit run app.py

# macOS / Linux
venv/bin/pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
venv/bin/streamlit run app.py
```

---

## 🖥️ System Requirements

| | Minimum | Recommended |
|---|---|---|
| OS | Windows 10, macOS 11, Ubuntu 20.04 | Windows 11, macOS 13, Ubuntu 22.04 |
| Python | 3.10 | 3.12 – 3.14 |
| RAM | 4 GB | 8 GB+ |
| Disk | 3 GB free (models + deps) | 10 GB+ |
| CPU | Any x64 | Modern multi-core |
| GPU | Not required | CUDA GPU speeds face/CLIP inference |

---

## 📖 User Guide

### Importing photos
1. Open the **Import & Sort** tab
2. Enter the folder path containing your photos/videos
3. Click **Scan & Import** — progress is shown in real time
4. Photos are indexed into the library (originals are never moved unless you choose to sort them)

### Sorting into folders
- In **Import & Sort**, pick a **destination root folder**
- Choose sort structure: `Year/Month`, `Year`, or flat
- Click **Sort Selected** — files are copied (not moved) by default
- Existing files are never overwritten; a different file with the same name
  gets a `_2` suffix. Moves are verified by checksum before the source is removed.

### Searching
- Use the **search bar** at the top of the Photos tab
- Supports natural language: *"birthday party"*, *"dog in garden"*, *"sunset"*
- Powered by CLIP — no internet required

### Face recognition
- Faces are detected automatically on import
- Go to **Albums → People** to see auto-grouped face clusters
- Click a cluster to name the person — all their photos are collected

### Duplicate review
- Byte-identical files are skipped automatically on import
- **Maintenance → Duplicate Review** groups visually similar photos; the best
  candidate (rating, resolution, size) is marked as the suggested keeper
- **Remove** forgets an item; with the Recycle Bin toggle on, the file is moved
  to the Recycle Bin (never permanently deleted)

### Smart albums
- **Albums → Generate Smart Albums** creates albums automatically:
  - **Events** — photos taken within 3 days of each other in the same location
  - **People** — one album per recognised face cluster
  - **Custom** — define your own rules by tag, date range, or location

### GPS map
- Any photo with GPS EXIF data appears on the **Map** tab
- Click a pin to open the photo
- Filter by date range or person

### Folder watcher
- In **Import & Sort → Auto-Import**, enter a folder path and click **Start Watching**
- New files dropped into that folder are imported automatically within ~10 seconds

### Running the tests
```bash
venv\Scripts\pip install -r requirements-dev.txt
venv\Scripts\python -m pytest
```
Tests use a temporary data folder (`AIPM_DATA_DIR`) and never touch your library.

### Data location
The Windows exe and MSIX keep the library (`library.db`), thumbnails (`.cache/`), backups,
the lock file and logs in `%LOCALAPPDATA%\AIPhotoManager`; it survives uninstall and upgrades.
When run from source they live in the program folder. Set `AIPM_DATA_DIR` to keep them elsewhere.

---

## 🏗️ Architecture

```
AIPhotoManager/
├── app.py            # Streamlit UI (7 tabs)
├── scanner.py        # Import, sort, dedup, smart albums, health checks
├── extractors.py     # EXIF, GPS, face embeddings (FaceNet), magic-byte detection
├── semantic.py       # CLIP embeddings for semantic search
├── database.py       # SQLAlchemy models + SQLite (WAL mode)
├── backfill.py       # Background CLIP embedding thread
├── watcher.py        # Watchdog folder monitor with debounce
├── config.py         # Central configuration (all magic numbers)
├── app_logger.py     # Rotating file + console logger
├── launcher.py       # Stdlib-only GUI launcher (compiled by PyInstaller)
├── requirements.txt  # Exact pinned deps for Python 3.10+
└── build/
    ├── build_windows.bat   # Full Windows build pipeline
    ├── setup.iss           # Inno Setup 6 installer script
    ├── install_macos.sh    # macOS .app bundle creator
    └── install_linux.sh    # Linux .desktop installer
```

**Key libraries:** Streamlit · PyTorch (CPU) · facenet-pytorch · Transformers/CLIP · OpenCV · SQLAlchemy · imagehash · exifread · watchdog · pydeck · Altair

---

## 🔨 Building from Source (Windows exe and MSIX)

From the project folder, with the dev venv set up and the app run once from source (so the
CLIP and FaceNet models are in your local cache):

```powershell
.\build\build_desktop.ps1                                   # -> dist\AIPhotoManager\AIPhotoManager.exe
.\build\build_msix.ps1 -Publisher "CN=..." -CertThumbprint <thumbprint>   # -> dist\AIPhotoManager-<version>.msix
```

`-Publisher` must match the signing certificate's subject. Requires PyInstaller and the Windows 10/11 SDK.

### Legacy Python-launcher installer

Requirements on the build machine:
- Python 3.10+ on PATH with all deps installed (see Developer setup above)
- [Inno Setup 6](https://jrsoftware.org/isdl.php) installed
- PyInstaller: `venv\Scripts\pip install pyinstaller pillow`

```bat
cd build
build_windows.bat
```

Output: `build\AiPhotoManager_Setup.exe` — single file, distribute freely.

---

## 🤝 Contributing

Contributions are welcome! Please:

1. Fork the repo and create a feature branch: `git checkout -b feature/my-feature`
2. Make your changes with clear commit messages
3. Open a Pull Request describing what you changed and why
4. Ensure the app runs cleanly with `streamlit run app.py` before submitting

### Ideas for contributions
- [ ] Google Photos / iCloud import connector
- [ ] Bundle `pillow-heif` / `rawpy` for HEIC and RAW previews out of the box
- [ ] Hierarchical keywords and saved searches
- [ ] Face-crop review grid for correcting recognitions
- [ ] Dark/light theme toggle

---

## 🐛 Troubleshooting

**"Windows protected your PC" when starting `AIPhotoManager.exe`**  
The exe in the zip isn't code-signed, so SmartScreen may warn about it. Click **More info → Run anyway**.
You can check the download against `SHA256SUMS.txt` with `Get-FileHash .\AIPhotoManager-1.5.1-win-x64.zip`.

**The MSIX won't install ("publisher certificate could not be verified", 0x800B0109)**  
Trust `AIPhotoManager-test.cer` first: see [Windows installation](#windows). Or use the zip, which needs no certificate.

**Nothing happens when I start it a second time**  
Only one copy runs at a time. Starting it again opens the running copy in your browser. To stop it, close the small
AI Photo Manager window.

**The browser didn't open**  
The control window shows the address once the app is ready: click **Open in browser**. The app uses port 8501, or
the next free port if 8501 is busy.

**Forgot the passphrase**  
It can't be recovered. Close the app, delete `.security.json` from the data folder (see below), and start the app
again to choose a new one. Your photos and library are not affected. See [SECURITY.md](SECURITY.md).

**App opens but photos don't import**  
Check the path contains photos with `.jpg`, `.png`, `.heic`, `.mp4` etc. See supported formats in `config.py → PHOTO_EXTENSIONS`.

**Face recognition finds no faces**  
Run **Find faces** from the People tab. Detection needs a clear, front-facing face at a reasonable resolution.
(When running from source, the FaceNet model downloads on first use, ~90 MB.)

**Logs and data folder**  
For the exe and MSIX, everything is in `%LOCALAPPDATA%\AIPhotoManager` (paste that into Explorer's address bar):
- `aiphotomgr.log`: app runtime log
- `server.log`: app server output
- `launcher.log`: only written if the control window itself crashes

When running from source, the same files are in the project folder (or `AIPM_DATA_DIR`).

---

## 📄 License

[MIT](LICENSE) — free to use, modify, and distribute. Attribution appreciated.

---

## 🙏 Acknowledgements

- [Streamlit](https://streamlit.io) — UI framework
- [facenet-pytorch](https://github.com/timesler/facenet-pytorch) — face detection & recognition
- [OpenAI CLIP](https://github.com/openai/CLIP) via HuggingFace Transformers — semantic search
- [PyTorch](https://pytorch.org) — ML runtime
- [SQLAlchemy](https://sqlalchemy.org) — database ORM
- [Inno Setup](https://jrsoftware.org/isinfo.php) — Windows installer
