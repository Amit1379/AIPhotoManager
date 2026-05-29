# How to Publish AI Photo Manager to GitHub

Step-by-step guide — run these commands once, then every future release
is a single `git tag + push`.

---

## Part 1 — One-time setup (do this once)

### Step 1 — Create the GitHub repository

1. Go to https://github.com/new
2. Fill in:
   - **Repository name:** `ai-photo-manager`
   - **Description:** `AI-powered local photo library — face recognition, semantic search, duplicate detection, GPS map`
   - **Visibility:** Public
   - ❌ Do NOT tick "Add a README" (we already have one)
   - ❌ Do NOT add .gitignore or licence (we already have both)
3. Click **Create repository**
4. Copy the URL shown — it will be:
   `https://github.com/YOUR-USERNAME/ai-photo-manager.git`

### Step 2 — Initialise git and push

Open a terminal in `C:\AllUserData\Amit\PhotoSorting\` and run:

```bat
git init
git add .
git commit -m "Initial release: AI Photo Manager v1.0.0"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/ai-photo-manager.git
git push -u origin main
```

> Replace `YOUR-USERNAME` with your GitHub username (e.g. `amit1379singh`).

### Step 3 — Tag and release v1.0.0

```bat
git tag v1.0.0
git push origin v1.0.0
```

This push triggers the GitHub Actions workflow in `.github/workflows/release.yml`.
Within ~10 minutes it will:
- Build `launcher.exe` with PyInstaller
- Build `AiPhotoManager_Setup_v1.0.0.exe` with Inno Setup
- Create a GitHub Release with the installer attached for download

Check progress at:
`https://github.com/YOUR-USERNAME/ai-photo-manager/actions`

---

## Part 2 — Every future release

1. Make your code changes and commit them:
   ```bat
   git add .
   git commit -m "Add feature X / Fix bug Y"
   git push
   ```

2. Update `CHANGELOG.md` with what changed.

3. Tag the new version and push:
   ```bat
   git tag v1.1.0
   git push origin v1.1.0
   ```

GitHub Actions builds and publishes the new installer automatically.
The release appears at:
`https://github.com/YOUR-USERNAME/ai-photo-manager/releases`

---

## Part 3 — Update README badges

After pushing, update the two badge URLs in `README.md` to use your actual username:

```markdown
[![Release](https://img.shields.io/github/v/release/YOUR-USERNAME/ai-photo-manager...
```

Replace `amit1379singh` with your GitHub username.

---

## What the GitHub Actions workflow does

File: `.github/workflows/release.yml`

Triggered by: `git push --tags` (any tag matching `v*.*.*`)

Steps:
1. Spins up a `windows-latest` runner
2. Installs Python 3.12, Inno Setup 6, all pip dependencies
3. Runs PyInstaller → `dist\launcher\launcher.exe`
4. Runs Inno Setup → `AiPhotoManager_Setup_v1.x.x.exe`
5. Creates a GitHub Release with the `.exe` attached
6. Users can download directly from the Releases page

Cost: **free** for public repos on GitHub.

---

## Repository structure after push

```
ai-photo-manager/
├── .github/
│   └── workflows/
│       └── release.yml          ← auto-build on tag push
├── .streamlit/
│   └── config.toml
├── build/
│   ├── build_windows.bat        ← local build script
│   ├── setup.iss                ← Inno Setup script
│   ├── install_macos.sh
│   ├── install_linux.sh
│   └── make_icon.py
├── assets/
│   ├── icon.ico
│   ├── wizard_banner.bmp
│   └── wizard_icon.bmp
├── app.py
├── scanner.py
├── extractors.py
├── semantic.py
├── database.py
├── config.py
├── app_logger.py
├── backfill.py
├── watcher.py
├── launcher.py
├── requirements.txt
├── run.bat
├── LICENSE                      ← MIT
├── CHANGELOG.md
└── README.md                    ← shown on GitHub homepage
```

---

## Making it easy to find (optional but recommended)

After pushing, on the GitHub repo page:
1. Click the ⚙️ gear next to **About** (top right of repo)
2. Add **Topics**: `photo-organiser`, `ai`, `face-recognition`, `streamlit`, `python`, `open-source`
3. Add **Website**: link to your Releases page
4. Tick **Releases** in the sidebar so the latest version shows prominently
