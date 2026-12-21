# AI Photo Manager 🖼️

**AI-powered photo library organiser** — sort, search, and manage thousands of photos and videos with face recognition, semantic search, duplicate detection, GPS mapping, and smart albums. Runs entirely on your local machine; no cloud, no subscriptions.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)](https://python.org)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)](#installation)
[![Release](https://img.shields.io/github/v/release/amit1379singh/ai-photo-manager?include_prereleases)](https://github.com/amit1379singh/ai-photo-manager/releases/latest)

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

1. **Download** `AiPhotoManager_Setup.exe` from the [latest release](https://github.com/amit1379singh/ai-photo-manager/releases/latest)
2. **Run** the installer — no admin rights required
3. **Launch** from the Start Menu or Desktop shortcut
4. On **first launch** the app downloads ML models (~1.5 GB) — this takes a few minutes once, then never again
5. Your browser opens automatically at `http://localhost:8501`

> **Requires Python 3.10+** installed on your machine.  
> Download from [python.org](https://python.org/downloads) if not already installed.

---

## 💻 Installation

### Windows (installer)
Download `AiPhotoManager_Setup.exe` from [Releases](https://github.com/amit1379singh/ai-photo-manager/releases/latest) and run it.

### macOS
```bash
git clone https://github.com/amit1379singh/ai-photo-manager.git
cd ai-photo-manager
chmod +x build/install_macos.sh
./build/install_macos.sh
```
Opens as `/Applications/AiPhotoManager.app`.

### Linux
```bash
git clone https://github.com/amit1379singh/ai-photo-manager.git
cd ai-photo-manager
chmod +x build/install_linux.sh
./build/install_linux.sh
```
Adds to your app launcher as **AI Photo Manager**. Also available on PATH as `AiPhotoManager`.

### Developer / manual setup
```bash
git clone https://github.com/amit1379singh/ai-photo-manager.git
cd ai-photo-manager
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
By default the library (`library.db`), thumbnails (`.cache/`), the lock file
and logs live in the program folder. Set `AIPM_DATA_DIR` to keep them elsewhere.

---

## 🏗️ Architecture

```
ai-photo-manager/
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

## 🔨 Building from Source (Windows installer)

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

**"Python 3.10+ not found"**  
Install Python from [python.org](https://python.org/downloads). On Windows tick *"Add Python to PATH"* during install.

**First launch is very slow**  
Normal — downloading ~1.5 GB of ML model weights. Happens once only. Check `pip_install.log` next to `launcher.exe` for progress.

**"Port 8501 is already in use"**  
Another Streamlit app is running. Close it, or change the port in `.streamlit/config.toml`.

**App opens but photos don't import**  
Check the path contains photos with `.jpg`, `.png`, `.heic`, `.mp4` etc. See supported formats in `config.py → PHOTO_EXTENSIONS`.

**Face recognition finds no faces**  
FaceNet model downloads on first use (~90 MB). Requires a clear, front-facing face at reasonable resolution.

**Full logs**  
- `pip_install.log` — dependency install output  
- `streamlit.log` — app server output  
- `aiphotomgr.log` — app runtime log  
All files sit next to `launcher.exe` in the install folder.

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
